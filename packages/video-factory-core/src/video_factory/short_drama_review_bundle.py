"""Feishu-safe self-contained short-drama review bundle and visual audit builder.

Produces:
1. Deterministic cut-boundary OUT[n] | IN[n+1] frame plans for 1-frame blooper audits.
2. Self-contained single-file review.html (all images Base64-inlined, strictly under
   Feishu's 12 MB direct-preview cap via an 8 MB default budget, zero external
   relative asset links, and zero embedded MP4/WAV blobs).
3. Structured review_bundle_receipt.json recording SHA-256 hashes, byte budget,
   plain-Chinese 6-gate progress, and native Feishu audio/video attachment manifests.

Pure Python standard library for all core planning, HTML compilation, and CLI paths.
Optional Pillow/ffmpeg helpers are imported lazily only when rendering sheets from
local video files on an execution host.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import html
import json
from pathlib import Path
from typing import Any, Mapping, Sequence


DEFAULT_MAX_HTML_BYTES = 8 * 1024 * 1024  # 8 MB (< Feishu 12 MB direct preview cap)

SHORT_DRAMA_STAGES: tuple[tuple[str, str], ...] = (
    ("stage_1_script", "第 1 关：定剧本"),
    ("stage_2_casting", "第 2 关：定演员与声音"),
    ("stage_3_scale", "第 3 关：定比例合照"),
    ("stage_4_storyboard", "第 4 关：审故事板"),
    ("stage_5_video", "第 5 关：先试拍、再全拍"),
    ("stage_6_final", "第 6 关：看体检图 & 签收成片"),
)

VALID_STAGE_IDS = frozenset(stage_id for stage_id, _ in SHORT_DRAMA_STAGES)

_ALLOWED_IMAGE_MIMES: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}

_NATIVE_MEDIA_EXTENSIONS = frozenset({".mp4", ".mov", ".m4v", ".webm", ".wav", ".mp3", ".m4a", ".aac"})


class ReviewBundleError(ValueError):
    """Raised when a review bundle violates Feishu preview safety or manifest rules."""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message or code
        super().__init__(f"{code}: {self.message}" if message else code)


@dataclass(frozen=True)
class CutBoundaryPlan:
    cut_index: int
    prev_shot: str
    next_shot: str
    out_frame: int
    in_frame: int
    out_sec: float
    in_sec: float


@dataclass(frozen=True)
class VisualAuditImage:
    section: str  # "casting" | "scale_lineup" | "storyboard" | "audit_cuts" | "audit_grade" | "audit_sku"
    title: str
    path: Path
    caption: str = ""


@dataclass(frozen=True)
class NativeMediaAttachment:
    kind: str  # "voice_card" | "animatic" | "raw_block" | "deliverable"
    label: str
    filename: str
    duration_sec: float | None = None
    file_size_mb: float | None = None
    sha256: str = ""
    note: str = ""


@dataclass(frozen=True)
class ReviewBundleSpec:
    task_id: str
    title: str
    current_stage: str
    script_summary: str = ""
    budget_spent_cny: float = 0.0
    budget_cap_cny: float = 300.0
    images: tuple[VisualAuditImage, ...] = ()
    native_attachments: tuple[NativeMediaAttachment, ...] = ()
    notes: tuple[str, ...] = ()


def _detect_image_mime(path: Path, raw: bytes) -> str:
    ext = path.suffix.lower()
    if ext in _NATIVE_MEDIA_EXTENSIONS:
        raise ReviewBundleError(
            "REVIEW_MEDIA_EMBED_BLOCKED",
            f"Do not inline audio/video ({path.name}) into HTML; attach natively in Feishu instead",
        )
    if ext not in _ALLOWED_IMAGE_MIMES:
        raise ReviewBundleError(
            "REVIEW_UNSUPPORTED_IMAGE_FORMAT",
            f"Unsupported visual asset format for inline HTML: {path.name}",
        )
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        return "image/webp"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    raise ReviewBundleError(
        "REVIEW_INVALID_IMAGE_HEADER",
        f"File {path.name} does not contain a valid image header",
    )


def plan_cut_boundary_frames(
    sequence: Sequence[Mapping[str, Any]],
    *,
    fps: int = 24,
) -> list[CutBoundaryPlan]:
    """Compute exact OUT[n] | IN[n+1] frame indices for every adjacent cut."""
    if fps <= 0:
        raise ReviewBundleError("REVIEW_INVALID_FPS", f"fps must be positive, got {fps}")
    if len(sequence) < 2:
        return []

    cuts: list[CutBoundaryPlan] = []
    for idx in range(len(sequence) - 1):
        cur = sequence[idx]
        nxt = sequence[idx + 1]
        cur_start = int(cur["master_start_frame"])
        cur_frames = int(cur["frames"])
        nxt_start = int(nxt["master_start_frame"])
        if cur_frames <= 0:
            raise ReviewBundleError(
                "REVIEW_INVALID_SHOT_LENGTH",
                f"Shot {cur.get('shot', idx)} has non-positive frames={cur_frames}",
            )
        out_frame = cur_start + cur_frames - 1
        in_frame = nxt_start
        cuts.append(
            CutBoundaryPlan(
                cut_index=idx + 1,
                prev_shot=str(cur.get("shot", f"shot_{idx + 1}")),
                next_shot=str(nxt.get("shot", f"shot_{idx + 2}")),
                out_frame=out_frame,
                in_frame=in_frame,
                out_sec=round(out_frame / float(fps), 3),
                in_sec=round(in_frame / float(fps), 3),
            )
        )
    return cuts


def build_feishu_review_html(
    spec: ReviewBundleSpec,
    *,
    max_html_bytes: int = DEFAULT_MAX_HTML_BYTES,
) -> tuple[str, dict[str, Any]]:
    """Build a self-contained single-file HTML review page safe for Feishu direct preview."""
    if spec.current_stage not in VALID_STAGE_IDS:
        raise ReviewBundleError(
            "REVIEW_INVALID_STAGE",
            f"Unknown stage '{spec.current_stage}'; expected one of {sorted(VALID_STAGE_IDS)}",
        )

    stage_order = [sid for sid, _ in SHORT_DRAMA_STAGES]
    current_idx = stage_order.index(spec.current_stage)

    stage_pills: list[str] = []
    for idx, (sid, label) in enumerate(SHORT_DRAMA_STAGES):
        cls = "done" if idx < current_idx else ("active" if idx == current_idx else "todo")
        stage_pills.append(f'<span class="pill {cls}">{html.escape(label)}</span>')

    embedded_records: list[dict[str, Any]] = []
    section_cards: dict[str, list[str]] = {}
    section_labels = {
        "casting": "第 2 关 · 定妆与色标对照",
        "scale_lineup": "第 3 关 · 定版选角与道具比例合照",
        "storyboard": "第 4 关 · 连续故事板总览",
        "audit_cuts": "体检图 ① · 切点前后帧对照 (OUT | IN)",
        "audit_grade": "体检图 ② · 同场景统一调色对比",
        "audit_sku": "体检图 ③ · 全片 SKU 与落版盒照色标对比",
    }

    for img in spec.images:
        img_path = Path(img.path)
        if img_path.is_symlink() or not img_path.is_file():
            raise ReviewBundleError(
                "REVIEW_IMAGE_NOT_REGULAR_FILE",
                f"Visual asset must be an existing regular file: {img_path}",
            )
        raw = img_path.read_bytes()
        mime = _detect_image_mime(img_path, raw)
        b64 = base64.b64encode(raw).decode("ascii")
        sha = hashlib.sha256(raw).hexdigest()
        embedded_records.append(
            {
                "section": img.section,
                "title": img.title,
                "filename": img_path.name,
                "mime": mime,
                "raw_bytes": len(raw),
                "sha256": sha,
            }
        )
        caption_html = f'<p class="cap">{html.escape(img.caption)}</p>' if img.caption else ""
        card = (
            '<div class="card">'
            f"<h3>{html.escape(img.title)}</h3>"
            f'<img alt="{html.escape(img.title)}" src="data:{mime};base64,{b64}" />'
            f"{caption_html}"
            "</div>"
        )
        section_cards.setdefault(img.section, []).append(card)

    sections_html: list[str] = []
    for key in ("casting", "scale_lineup", "storyboard", "audit_cuts", "audit_grade", "audit_sku"):
        cards = section_cards.get(key)
        if not cards:
            continue
        sections_html.append(
            f'<section><h2>{html.escape(section_labels[key])}</h2>'
            f'<div class="grid">{"".join(cards)}</div></section>'
        )
    for key, cards in section_cards.items():
        if key not in section_labels:
            sections_html.append(
                f'<section><h2>{html.escape(key)}</h2>'
                f'<div class="grid">{"".join(cards)}</div></section>'
            )

    media_rows: list[str] = []
    for att in spec.native_attachments:
        dur = f"{att.duration_sec:.2f}s" if att.duration_sec is not None else "—"
        sz = f"{att.file_size_mb:.2f} MB" if att.file_size_mb is not None else "—"
        short_sha = att.sha256[:12] if att.sha256 else "—"
        media_rows.append(
            "<tr>"
            f"<td>{html.escape(att.kind)}</td>"
            f"<td>{html.escape(att.label)}</td>"
            f"<td><code>{html.escape(att.filename)}</code></td>"
            f"<td>{html.escape(dur)}</td>"
            f"<td>{html.escape(sz)}</td>"
            f"<td><code>{html.escape(short_sha)}</code></td>"
            f"<td>{html.escape(att.note)}</td>"
            "</tr>"
        )

    media_section = ""
    if media_rows:
        media_section = (
            "<section><h2>飞书原生音视频附件清单（请直接在飞书任务行点播，不内嵌 HTML）</h2>"
            "<table><thead><tr>"
            "<th>类型</th><th>名称</th><th>文件名</th><th>时长</th><th>体积</th><th>SHA-256</th><th>备注</th>"
            "</tr></thead><tbody>"
            f'{"".join(media_rows)}'
            "</tbody></table></section>"
        )

    script_block = ""
    if spec.script_summary:
        script_block = (
            "<section><h2>第 1 关 · 剧本摘要</h2>"
            f'<pre class="script">{html.escape(spec.script_summary)}</pre></section>'
        )

    notes_block = ""
    if spec.notes:
        items = "".join(f"<li>{html.escape(n)}</li>" for n in spec.notes)
        notes_block = f"<section><h2>审核备注</h2><ul>{items}</ul></section>"

    html_doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{html.escape(spec.title)} · 短剧审片档案</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif; margin: 0; background: #101218; color: #eef1f7; line-height: 1.55; }}
  .wrap {{ max-width: 1120px; margin: 0 auto; padding: 24px 18px 48px; }}
  header {{ border-bottom: 1px solid #252a36; padding-bottom: 16px; margin-bottom: 20px; }}
  h1 {{ font-size: 22px; margin: 0 0 8px; }}
  .meta {{ color: #9aa4b8; font-size: 13px; }}
  .stages {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; }}
  .pill {{ padding: 4px 10px; border-radius: 999px; font-size: 12px; border: 1px solid #2e3545; }}
  .pill.done {{ background: #153526; border-color: #2c7a52; color: #9af0c0; }}
  .pill.active {{ background: #26345c; border-color: #5b8cff; color: #dce8ff; font-weight: 600; }}
  .pill.todo {{ background: #191d27; color: #7e889c; }}
  section {{ margin: 22px 0; }}
  h2 {{ font-size: 16px; margin: 0 0 12px; color: #d8e2ff; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 14px; }}
  .card {{ background: #171b24; border: 1px solid #262c3a; border-radius: 10px; padding: 12px; }}
  .card h3 {{ font-size: 14px; margin: 0 0 8px; }}
  .card img {{ width: 100%; height: auto; border-radius: 6px; display: block; }}
  .cap {{ font-size: 12px; color: #9aa4b8; margin: 8px 0 0; }}
  .script {{ white-space: pre-wrap; background: #171b24; border: 1px solid #262c3a; border-radius: 8px; padding: 12px; font-size: 13px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; background: #171b24; border-radius: 8px; overflow: hidden; }}
  th, td {{ padding: 8px 10px; border-bottom: 1px solid #262c3a; text-align: left; }}
  th {{ color: #9aa4b8; font-weight: 600; }}
  code {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>{html.escape(spec.title)}</h1>
    <div class="meta">任务编号：<code>{html.escape(spec.task_id)}</code> · 累计折算费用：¥{spec.budget_spent_cny:.2f} / 上限 ¥{spec.budget_cap_cny:.2f}</div>
    <div class="stages">{"".join(stage_pills)}</div>
  </header>
  {script_block}
  {"".join(sections_html)}
  {media_section}
  {notes_block}
</div>
</body>
</html>
"""

    encoded = html_doc.encode("utf-8")
    if len(encoded) > max_html_bytes:
        raise ReviewBundleError(
            "REVIEW_HTML_EXCEEDS_FEISHU_LIMIT",
            f"Compiled review.html is {len(encoded)} bytes > max {max_html_bytes} bytes "
            "(compress preview images so single-file HTML stays safe for Feishu direct preview)",
        )

    receipt = {
        "schema": 1,
        "task_id": spec.task_id,
        "title": spec.title,
        "current_stage": spec.current_stage,
        "html_bytes": len(encoded),
        "max_html_bytes": max_html_bytes,
        "feishu_direct_preview_safe": len(encoded) <= max_html_bytes,
        "self_contained_no_relative_refs": True,
        "embedded_images": embedded_records,
        "native_media_attachments": [
            {
                "kind": att.kind,
                "label": att.label,
                "filename": att.filename,
                "duration_sec": att.duration_sec,
                "file_size_mb": att.file_size_mb,
                "sha256": att.sha256,
            }
            for att in spec.native_attachments
        ],
        "paid_model_calls": 0,
    }
    return html_doc, receipt


def load_spec_from_manifest(manifest_path: Path) -> ReviewBundleSpec:
    """Parse a JSON review bundle manifest (resolving relative image paths from manifest dir)."""
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise ReviewBundleError("REVIEW_MANIFEST_NOT_FOUND", str(manifest_path))
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    base_dir = manifest_path.parent

    images: list[VisualAuditImage] = []
    for item in data.get("images", ()):
        raw_path = Path(str(item["path"]))
        resolved = raw_path if raw_path.is_absolute() else (base_dir / raw_path)
        images.append(
            VisualAuditImage(
                section=str(item["section"]),
                title=str(item["title"]),
                path=resolved,
                caption=str(item.get("caption", "")),
            )
        )

    attachments: list[NativeMediaAttachment] = []
    for item in data.get("native_attachments", ()):
        attachments.append(
            NativeMediaAttachment(
                kind=str(item["kind"]),
                label=str(item["label"]),
                filename=str(item["filename"]),
                duration_sec=float(item["duration_sec"]) if item.get("duration_sec") is not None else None,
                file_size_mb=float(item["file_size_mb"]) if item.get("file_size_mb") is not None else None,
                sha256=str(item.get("sha256", "")),
                note=str(item.get("note", "")),
            )
        )

    return ReviewBundleSpec(
        task_id=str(data["task_id"]),
        title=str(data["title"]),
        current_stage=str(data["current_stage"]),
        script_summary=str(data.get("script_summary", "")),
        budget_spent_cny=float(data.get("budget_spent_cny", 0.0)),
        budget_cap_cny=float(data.get("budget_cap_cny", 300.0)),
        images=tuple(images),
        native_attachments=tuple(attachments),
        notes=tuple(str(n) for n in data.get("notes", ())),
    )


def write_review_bundle(
    manifest_path: Path,
    out_dir: Path,
    *,
    max_html_bytes: int = DEFAULT_MAX_HTML_BYTES,
) -> dict[str, Any]:
    """Compile review.html and review_bundle_receipt.json into out_dir."""
    spec = load_spec_from_manifest(manifest_path)
    html_doc, receipt = build_feishu_review_html(spec, max_html_bytes=max_html_bytes)
    out_dir.mkdir(parents=True, exist_ok=True)
    html_path = out_dir / "review.html"
    receipt_path = out_dir / "review_bundle_receipt.json"
    html_bytes = html_doc.encode("utf-8")
    html_path.write_bytes(html_bytes)
    receipt["html_path"] = str(html_path)
    receipt["html_sha256"] = hashlib.sha256(html_bytes).hexdigest()
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    receipt["receipt_path"] = str(receipt_path)
    return receipt


def register(subparsers: Any) -> None:
    """Register `vfctl short-drama-review` subcommands."""
    parser = subparsers.add_parser(
        "short-drama-review",
        help="build Feishu-safe single-file short-drama review bundles and cut-boundary plans (no paid calls)",
    )
    sub = parser.add_subparsers(dest="review_action", required=True)

    b = sub.add_parser("build", help="compile self-contained review.html (<=8 MB) and receipt from manifest")
    b.add_argument("--manifest", type=Path, required=True)
    b.add_argument("--out-dir", type=Path, required=True)
    b.add_argument("--max-mb", type=float, default=8.0)

    p = sub.add_parser("plan-cuts", help="compute deterministic OUT[n] | IN[n+1] cut-boundary frames")
    p.add_argument("--sequence", type=Path, required=True)
    p.add_argument("--fps", type=int, default=24)


def cli(args: Any) -> int:
    """Execute `vfctl short-drama-review`."""
    try:
        if args.review_action == "build":
            max_bytes = int(max(0.1, float(args.max_mb)) * 1024 * 1024)
            receipt = write_review_bundle(args.manifest, args.out_dir, max_html_bytes=max_bytes)
            print(json.dumps(receipt, ensure_ascii=False, sort_keys=True))
            return 0
        if args.review_action == "plan-cuts":
            raw = json.loads(args.sequence.read_text(encoding="utf-8"))
            seq = raw["sequence"] if isinstance(raw, dict) and "sequence" in raw else raw
            cuts = plan_cut_boundary_frames(seq, fps=int(args.fps))
            out = {
                "fps": int(args.fps),
                "cut_count": len(cuts),
                "cuts": [
                    {
                        "cut_index": c.cut_index,
                        "prev_shot": c.prev_shot,
                        "next_shot": c.next_shot,
                        "out_frame": c.out_frame,
                        "in_frame": c.in_frame,
                        "out_sec": c.out_sec,
                        "in_sec": c.in_sec,
                    }
                    for c in cuts
                ],
                "paid_model_calls": 0,
            }
            print(json.dumps(out, ensure_ascii=False, sort_keys=True))
            return 0
        raise ReviewBundleError("REVIEW_UNKNOWN_ACTION", str(args.review_action))
    except (ReviewBundleError, OSError, KeyError, ValueError, json.JSONDecodeError) as err:
        code = err.code if isinstance(err, ReviewBundleError) else "REVIEW_CLI_ERROR"
        print(json.dumps({"error": code, "detail": str(err)}, ensure_ascii=False, sort_keys=True))
        return 2
