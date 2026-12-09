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
import re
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
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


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
class MusicArcPhase:
    time_range: str
    label: str
    detail: str


@dataclass(frozen=True)
class StoryboardShot:
    """Fixed 8-field canonical director shot card for Gate 4 review."""

    shot_id: str
    timecode: str
    duration_sec: float
    block_id: str
    keyframe_path: Path
    camera: str
    action: str
    scale_anchor: str
    dialogue: str
    voice_card: str
    audio_beat: str
    cut_and_redline: str
    tags: tuple[str, ...] = ()
    is_pilot: bool = False


@dataclass(frozen=True)
class StoryboardScene:
    scene_id: str
    title: str
    environment: str = ""
    shots: tuple[StoryboardShot, ...] = ()


@dataclass(frozen=True)
class DirectorStoryboard:
    """Structured commercial short-drama director storyboard contract."""

    aspect_ratio: str = "9:16"
    resolution: str = "720x1280"
    fps: int = 24
    hook_sec: float = 3.0
    sku_first_appear_sec: float = 0.0
    sku_swatch_label: str = ""
    sku_swatch_hex: tuple[str, ...] = ()
    cast_scale_summary: str = ""
    pilot_cost_cny: float = 0.0
    full_cost_cny: float = 0.0
    music_arc: tuple[MusicArcPhase, ...] = ()
    scenes: tuple[StoryboardScene, ...] = ()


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
    storyboard: DirectorStoryboard | None = None


def validate_director_storyboard(sb: DirectorStoryboard) -> dict[str, Any]:
    """Validate fixed 8-field shot completeness, unique IDs, swatch hex safety, and timing."""
    if not sb.scenes:
        raise ReviewBundleError("REVIEW_STORYBOARD_EMPTY_SCENES", "DirectorStoryboard requires at least one scene")
    for hex_code in sb.sku_swatch_hex:
        if not _HEX_COLOR_RE.match(hex_code):
            raise ReviewBundleError(
                "REVIEW_STORYBOARD_INVALID_SWATCH_HEX",
                f"Swatch color must match #RRGGBB, got '{hex_code}'",
            )

    seen_ids: set[str] = set()
    pilot_shot_ids: list[str] = []
    total_duration = 0.0
    shot_count = 0

    for scene in sb.scenes:
        if not scene.shots:
            raise ReviewBundleError(
                "REVIEW_STORYBOARD_EMPTY_SHOTS",
                f"Scene '{scene.scene_id or scene.title}' must contain at least one shot",
            )
        for shot in scene.shots:
            required_text = (
                ("shot_id", shot.shot_id),
                ("timecode", shot.timecode),
                ("block_id", shot.block_id),
                ("camera", shot.camera),
                ("action", shot.action),
                ("scale_anchor", shot.scale_anchor),
                ("dialogue", shot.dialogue),
                ("voice_card", shot.voice_card),
                ("audio_beat", shot.audio_beat),
                ("cut_and_redline", shot.cut_and_redline),
            )
            for fname, val in required_text:
                if not str(val).strip():
                    raise ReviewBundleError(
                        "REVIEW_STORYBOARD_MISSING_REQUIRED_FIELD",
                        f"Shot '{shot.shot_id or '?'}' is missing required storyboard field '{fname}'",
                    )
            if shot.shot_id in seen_ids:
                raise ReviewBundleError(
                    "REVIEW_STORYBOARD_DUPLICATE_SHOT_ID",
                    f"Duplicate shot_id '{shot.shot_id}' in DirectorStoryboard",
                )
            if shot.duration_sec <= 0:
                raise ReviewBundleError(
                    "REVIEW_STORYBOARD_INVALID_DURATION",
                    f"Shot '{shot.shot_id}' must have positive duration_sec, got {shot.duration_sec}",
                )
            seen_ids.add(shot.shot_id)
            total_duration += float(shot.duration_sec)
            shot_count += 1
            if shot.is_pilot:
                pilot_shot_ids.append(shot.shot_id)

    return {
        "scene_count": len(sb.scenes),
        "shot_count": shot_count,
        "total_duration_sec": round(total_duration, 2),
        "pilot_shot_ids": pilot_shot_ids,
        "pilot_cost_cny": round(float(sb.pilot_cost_cny), 2),
        "full_cost_cny": round(float(sb.full_cost_cny), 2),
    }


def _storyboard_tag_class(tag: str) -> str:
    if "试拍" in tag or "pilot" in tag.lower():
        return "tag-pilot"
    if "SKU" in tag or "色标" in tag or "口播" in tag:
        return "tag-sku"
    if "后期" in tag or "复用" in tag or "¥0" in tag:
        return "tag-zero"
    return "tag-std"


def _render_director_storyboard_html(
    sb: DirectorStoryboard,
    embedded_records: list[dict[str, Any]],
) -> tuple[str, dict[str, Any]]:
    """Render the standardized 3-layer, 8-field-per-shot Director Storyboard HTML section."""
    summary = validate_director_storyboard(sb)

    swatch_dots = "".join(
        f'<span class="swatch-dot" style="background:{hex_code}"></span>' for hex_code in sb.sku_swatch_hex
    )
    swatch_html = (
        f'<div class="swatch-bar">{swatch_dots}'
        f'<span class="sum-note">{html.escape(sb.sku_swatch_label)}</span></div>'
        if (swatch_dots or sb.sku_swatch_label)
        else '<div class="sum-note">未配置色标基准</div>'
    )

    arc_html = ""
    if sb.music_arc:
        segs = []
        for i, phase in enumerate(sb.music_arc):
            tone_cls = f"arc-{(i % 4) + 1}"
            segs.append(
                f'<div class="arc-seg {tone_cls}">'
                f"<strong>{html.escape(phase.time_range)} · {html.escape(phase.label)}</strong>"
                f"<small>{html.escape(phase.detail)}</small></div>"
            )
        arc_html = (
            '<div class="arc-box">'
            '<div class="arc-title">全片配乐情绪弧线（纯音乐无人声冲突 · 对白自动闪避）</div>'
            f'<div class="arc-track">{"".join(segs)}</div></div>'
        )

    scene_blocks: list[str] = []
    for scene in sb.scenes:
        shot_cards: list[str] = []
        for shot in scene.shots:
            img_path = Path(shot.keyframe_path)
            if img_path.is_symlink() or not img_path.is_file():
                raise ReviewBundleError(
                    "REVIEW_IMAGE_NOT_REGULAR_FILE",
                    f"Storyboard keyframe must be an existing regular file: {img_path}",
                )
            raw = img_path.read_bytes()
            mime = _detect_image_mime(img_path, raw)
            b64 = base64.b64encode(raw).decode("ascii")
            sha = hashlib.sha256(raw).hexdigest()
            embedded_records.append(
                {
                    "section": "storyboard_shot",
                    "shot_id": shot.shot_id,
                    "title": f"{shot.shot_id} ({shot.block_id})",
                    "filename": img_path.name,
                    "mime": mime,
                    "raw_bytes": len(raw),
                    "sha256": sha,
                }
            )
            tags = list(shot.tags)
            if shot.is_pilot and not any("试拍" in t or "pilot" in t.lower() for t in tags):
                tags.insert(0, "试拍锚点")
            tags_html = "".join(
                f'<span class="tag {_storyboard_tag_class(t)}">{html.escape(t)}</span>' for t in tags
            )
            shot_cards.append(
                '<article class="shot-card">'
                '<div class="shot-media">'
                '<div class="shot-head-bar">'
                f'<span class="shot-id">{html.escape(shot.shot_id)}</span>'
                f'<span class="shot-tc">{html.escape(shot.timecode)} · {shot.duration_sec:.1f}s</span>'
                "</div>"
                f'<img alt="{html.escape(shot.shot_id)}" src="data:{mime};base64,{b64}" />'
                f'<div class="shot-block-bar">{html.escape(shot.block_id)}</div>'
                "</div>"
                '<div class="shot-body">'
                f'<div class="tag-row">{tags_html}</div>'
                '<div class="field-grid">'
                f'<div class="field"><div class="flabel">③ 景别与运镜</div><div class="fval">{html.escape(shot.camera)}</div></div>'
                f'<div class="field"><div class="flabel">④ 画面动作与表演</div><div class="fval">{html.escape(shot.action)}</div></div>'
                f'<div class="field"><div class="flabel">⑤ 人物与产品比例锚点</div><div class="fval">{html.escape(shot.scale_anchor)}</div></div>'
                f'<div class="field"><div class="flabel">⑥ 台词 / 旁白与声卡</div><div class="fval"><strong>{html.escape(shot.dialogue)}</strong><br/><span class="muted">{html.escape(shot.voice_card)}</span></div></div>'
                f'<div class="field"><div class="flabel">⑦ 音效与 BGM 节拍</div><div class="fval">{html.escape(shot.audio_beat)}</div></div>'
                f'<div class="field field-warn"><div class="flabel">⑧ 接镜方式与防穿帮红线</div><div class="fval">{html.escape(shot.cut_and_redline)}</div></div>'
                "</div></div></article>"
            )
        env_html = f'<div class="scene-env">{html.escape(scene.environment)}</div>' if scene.environment else ""
        scene_blocks.append(
            '<div class="scene-sec">'
            f'<div class="scene-hdr"><h3>{html.escape(scene.title)}</h3>{env_html}</div>'
            f'<div class="shot-list">{"".join(shot_cards)}</div></div>'
        )

    pilot_summary = ", ".join(summary["pilot_shot_ids"]) if summary["pilot_shot_ids"] else "按 Block 风险顺序选 2-3 镜"
    section_html = (
        "<section>"
        "<h2>第 4 关 · 标准导演故事板（固定 8 栏逐镜格式）</h2>"
        '<div class="sb-summary-grid">'
        '<div class="sum-card"><div class="sum-k">画幅与节奏透视</div>'
        f'<div class="sum-v">{html.escape(sb.aspect_ratio)} ({html.escape(sb.resolution)}) · {sb.fps}fps · {summary["shot_count"]} 镜 / {summary["total_duration_sec"]:.1f}s</div>'
        f'<div class="sum-note">前 {sb.hook_sec:.1f}s 钩子起势 · SKU 首现 {sb.sku_first_appear_sec:.1f}s</div></div>'
        f'<div class="sum-card"><div class="sum-k">上游锁定 SKU 色标</div>{swatch_html}</div>'
        '<div class="sum-card"><div class="sum-k">上游锁定人物与比例基准</div>'
        f'<div class="sum-v">{html.escape(sb.cast_scale_summary or "已绑定第 3 关全员比例合照")}</div>'
        '<div class="sum-note">全片严格沿用 1 跳真源脸图与比例基准</div></div>'
        '<div class="sum-card"><div class="sum-k">第 5 关试拍与预算预估</div>'
        f'<div class="sum-v">先试拍 ¥{summary["pilot_cost_cny"]:.2f} → 全拍 ¥{summary["full_cost_cny"]:.2f}</div>'
        f'<div class="sum-note">试拍锚点：{html.escape(pilot_summary)}</div></div>'
        "</div>"
        f"{arc_html}"
        f'{"".join(scene_blocks)}'
        '<div class="sb-guide"><strong>第 4 关审片人操作指南：</strong>'
        "若局部镜头需调整，请直接在飞书任务表「审核意见」栏报<strong>镜号</strong>（如 <code>S04 景别拉近；S09 换角度</code>）再选「退回修改」；确认无误后选「通过」解锁第 5 关先试拍。</div>"
        "</section>"
    )
    return section_html, summary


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

    storyboard_section = ""
    storyboard_summary: dict[str, Any] | None = None
    if spec.storyboard is not None:
        storyboard_section, storyboard_summary = _render_director_storyboard_html(spec.storyboard, embedded_records)

    sections_html: list[str] = []
    for key in ("casting", "scale_lineup", "storyboard", "audit_cuts", "audit_grade", "audit_sku"):
        if key == "storyboard" and storyboard_section:
            sections_html.append(storyboard_section)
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
  .sb-summary-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin-bottom: 14px; }}
  .sum-card {{ background: #141924; border: 1px solid #262e40; border-radius: 10px; padding: 12px; }}
  .sum-k {{ font-size: 11px; color: #8c99b2; margin-bottom: 5px; }}
  .sum-v {{ font-size: 14px; font-weight: 600; color: #f3f6fd; }}
  .sum-note {{ font-size: 12px; color: #9aa7bf; margin-top: 4px; }}
  .swatch-bar {{ display: inline-flex; align-items: center; gap: 6px; margin-top: 4px; flex-wrap: wrap; }}
  .swatch-dot {{ width: 15px; height: 15px; border-radius: 4px; border: 1px solid rgba(255,255,255,.3); display: inline-block; }}
  .arc-box {{ background: #141924; border: 1px solid #262e40; border-radius: 10px; padding: 12px 14px; margin-bottom: 18px; }}
  .arc-title {{ font-size: 13px; font-weight: 600; color: #d6e2ff; margin-bottom: 8px; }}
  .arc-track {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 6px; }}
  .arc-seg {{ border-radius: 8px; padding: 8px 10px; font-size: 12px; }}
  .arc-1 {{ background: #1d2638; border: 1px solid #334263; }}
  .arc-2 {{ background: #2d2240; border: 1px solid #594185; }}
  .arc-3 {{ background: #421d2b; border: 1px solid #963856; }}
  .arc-4 {{ background: #163329; border: 1px solid #2f7a60; }}
  .arc-seg small {{ display: block; color: #b7c2d6; font-size: 11px; margin-top: 2px; }}
  .scene-sec {{ margin: 18px 0; }}
  .scene-hdr {{ border-left: 4px solid #5b8cff; padding-left: 10px; margin-bottom: 10px; }}
  .scene-hdr h3 {{ font-size: 15px; margin: 0 0 2px; color: #eaf0ff; }}
  .scene-env {{ font-size: 12px; color: #96a4bd; }}
  .shot-list {{ display: flex; flex-direction: column; gap: 12px; }}
  .shot-card {{ display: grid; grid-template-columns: 195px 1fr; gap: 14px; background: #141924; border: 1px solid #262e40; border-radius: 10px; padding: 12px; }}
  .shot-media {{ display: flex; flex-direction: column; gap: 6px; }}
  .shot-head-bar {{ display: flex; justify-content: space-between; align-items: center; gap: 6px; }}
  .shot-id {{ font-weight: 700; font-size: 13px; color: #fff; background: #2c4380; padding: 2px 8px; border-radius: 6px; }}
  .shot-tc {{ font-size: 11px; color: #a7b4cc; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }}
  .shot-media img {{ width: 100%; height: auto; border-radius: 7px; border: 1px solid #2e374c; display: block; }}
  .shot-block-bar {{ text-align: center; font-size: 11px; color: #9db0d4; background: #1a2130; border-radius: 6px; padding: 3px 6px; }}
  .shot-body {{ display: flex; flex-direction: column; gap: 8px; }}
  .tag-row {{ display: flex; flex-wrap: wrap; gap: 6px; }}
  .tag {{ font-size: 11px; padding: 2px 8px; border-radius: 999px; font-weight: 500; }}
  .tag-pilot {{ background: #3f2d14; border: 1px solid #d4942a; color: #ffd992; }}
  .tag-sku {{ background: #451828; border: 1px solid #d94c70; color: #ffb8ca; }}
  .tag-zero {{ background: #143628; border: 1px solid #2f996c; color: #a3f5cf; }}
  .tag-std {{ background: #1f2738; border: 1px solid #3a4663; color: #c7d4ee; }}
  .field-grid {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }}
  .field {{ background: #191f2d; border: 1px solid #252e42; border-radius: 8px; padding: 8px 10px; }}
  .field-warn {{ background: #221b22; border-color: #593541; }}
  .flabel {{ font-size: 11px; color: #8c9cb8; margin-bottom: 3px; font-weight: 600; }}
  .field-warn .flabel {{ color: #f2a0b5; }}
  .fval {{ font-size: 13px; color: #eef2fa; }}
  .muted {{ color: #98a6bf; font-size: 12px; }}
  .sb-guide {{ margin-top: 14px; background: #141924; border: 1px dashed #3d4d70; border-radius: 10px; padding: 12px; font-size: 13px; color: #cbd6eb; }}
  @media (max-width: 780px) {{
    .shot-card {{ grid-template-columns: 1fr; }}
    .shot-media img {{ max-width: 240px; margin: 0 auto; }}
    .field-grid {{ grid-template-columns: 1fr; }}
  }}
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
        "storyboard_summary": storyboard_summary,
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

    storyboard: DirectorStoryboard | None = None
    sb_raw = data.get("storyboard")
    if isinstance(sb_raw, Mapping):
        arc_phases = tuple(
            MusicArcPhase(
                time_range=str(p["time_range"]),
                label=str(p["label"]),
                detail=str(p.get("detail", "")),
            )
            for p in sb_raw.get("music_arc", ())
        )
        scenes_parsed: list[StoryboardScene] = []
        for sc in sb_raw.get("scenes", ()):
            shots_parsed: list[StoryboardShot] = []
            for sh in sc.get("shots", ()):
                kf_raw = Path(str(sh["keyframe_path"]))
                kf_resolved = kf_raw if kf_raw.is_absolute() else (base_dir / kf_raw)
                shots_parsed.append(
                    StoryboardShot(
                        shot_id=str(sh["shot_id"]),
                        timecode=str(sh["timecode"]),
                        duration_sec=float(sh["duration_sec"]),
                        block_id=str(sh["block_id"]),
                        keyframe_path=kf_resolved,
                        camera=str(sh["camera"]),
                        action=str(sh["action"]),
                        scale_anchor=str(sh["scale_anchor"]),
                        dialogue=str(sh["dialogue"]),
                        voice_card=str(sh["voice_card"]),
                        audio_beat=str(sh["audio_beat"]),
                        cut_and_redline=str(sh["cut_and_redline"]),
                        tags=tuple(str(t) for t in sh.get("tags", ())),
                        is_pilot=bool(sh.get("is_pilot", False)),
                    )
                )
            scenes_parsed.append(
                StoryboardScene(
                    scene_id=str(sc.get("scene_id", "")),
                    title=str(sc["title"]),
                    environment=str(sc.get("environment", "")),
                    shots=tuple(shots_parsed),
                )
            )
        storyboard = DirectorStoryboard(
            aspect_ratio=str(sb_raw.get("aspect_ratio", "9:16")),
            resolution=str(sb_raw.get("resolution", "720x1280")),
            fps=int(sb_raw.get("fps", 24)),
            hook_sec=float(sb_raw.get("hook_sec", 3.0)),
            sku_first_appear_sec=float(sb_raw.get("sku_first_appear_sec", 0.0)),
            sku_swatch_label=str(sb_raw.get("sku_swatch_label", "")),
            sku_swatch_hex=tuple(str(h) for h in sb_raw.get("sku_swatch_hex", ())),
            cast_scale_summary=str(sb_raw.get("cast_scale_summary", "")),
            pilot_cost_cny=float(sb_raw.get("pilot_cost_cny", 0.0)),
            full_cost_cny=float(sb_raw.get("full_cost_cny", 0.0)),
            music_arc=arc_phases,
            scenes=tuple(scenes_parsed),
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
        storyboard=storyboard,
    )


def write_review_bundle(
    manifest_path: Path,
    out_dir: Path,
    *,
    max_html_bytes: int = DEFAULT_MAX_HTML_BYTES,
    spec: ReviewBundleSpec | None = None,
) -> dict[str, Any]:
    """Compile review.html and review_bundle_receipt.json into out_dir."""
    spec = spec or load_spec_from_manifest(manifest_path)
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

    sheets = sub.add_parser("audit-master", help="extract three audit sheets and compile the review HTML")
    for arg in ("manifest", "sequence", "master", "out-dir"):
        sheets.add_argument("--"+arg, type=Path, required=True)
    sheets.add_argument("--before-grade", type=Path, help="optional frame-aligned pre-grade master")
    sheets.add_argument("--fps", type=int, default=24)

    p = sub.add_parser("plan-cuts", help="compute deterministic OUT[n] | IN[n+1] cut-boundary frames")
    p.add_argument("--sequence", type=Path, required=True)
    p.add_argument("--fps", type=int, default=24)


def cli(args: Any) -> int:
    """Execute `vfctl short-drama-review`."""
    try:
        if args.review_action == "audit-master":
            from .short_drama_sheets import render_sheets
            print(json.dumps(render_sheets(args.manifest, args.sequence, args.master, args.before_grade,
                                           args.out_dir, fps=args.fps), ensure_ascii=False))
            return 0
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
