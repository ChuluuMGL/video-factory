"""Pluggable short-drama video provider registry (MiniMax-H3, Wan-2.6, Seedance-2.0) and Cinema SOP guards.

Design principles:
- Provider-agnostic planning (`plan_video_generation`) with zero paid model calls until explicitly submitted.
- Strictly bounded max-1 POST idempotency (`submit.intent.json`), zero automatic retry on uncertain responses,
  and raw API key redaction.
- Enforces battle-tested Cinema Production SOP rules derived from live commercial production:
  1. Native acting audio first (do not blindly overwrite real actor video audio with synthetic TTS Seed-VC).
  2. Ban extreme mechanical zipper-teeth macro prompts that fail diffusion physics.
  3. Ban commercial film-stock brand names (e.g., Kodak/Fujifilm) that leak onto mall storefront signs.
  4. Require dry stem video output (zero background music, zero burned-in subtitles).
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from urllib.error import HTTPError
from urllib.request import Request, build_opener

from .h3_provider import NoRedirect
from .runtime_store import RuntimeFault, fingerprint, private_directory
from .short_drama_feishu import (
    VIDEO_MODEL_LABELS,
    VIDEO_MODEL_MINIMAX_H3,
    VIDEO_MODEL_SEEDANCE_20,
    VIDEO_MODEL_WAN_26,
)

AUDIO_POLICY_NATIVE_FIRST = "native_acting_first"
AUDIO_POLICY_LOCAL_REPAIR_ONLY = "native_with_local_voice_repair"
FORBIDDEN_AUDIO_POLICY_FULL_TTS_VC = "full_tts_seedvc_overwrite"

_PROVIDER_ALIASES: dict[str, str] = {
    "minimax": VIDEO_MODEL_MINIMAX_H3,
    "minimax-h3": VIDEO_MODEL_MINIMAX_H3,
    "minimax_h3": VIDEO_MODEL_MINIMAX_H3,
    "h3": VIDEO_MODEL_MINIMAX_H3,
    "wan": VIDEO_MODEL_WAN_26,
    "wan-2.6": VIDEO_MODEL_WAN_26,
    "wan2.6": VIDEO_MODEL_WAN_26,
    "wan_26": VIDEO_MODEL_WAN_26,
    "dashscope": VIDEO_MODEL_WAN_26,
    "seedance": VIDEO_MODEL_SEEDANCE_20,
    "seedance-2.0": VIDEO_MODEL_SEEDANCE_20,
    "seedance2.0": VIDEO_MODEL_SEEDANCE_20,
    "seedance_20": VIDEO_MODEL_SEEDANCE_20,
}

DEFAULT_VIDEO_MODELS: dict[str, str] = {
    VIDEO_MODEL_MINIMAX_H3: "MiniMax-H3",
    VIDEO_MODEL_WAN_26: "wan2.6-i2v",
    VIDEO_MODEL_SEEDANCE_20: "doubao-seedance-2-0",
}

PROVIDER_ENV_KEYS: dict[str, str] = {
    VIDEO_MODEL_MINIMAX_H3: "MINIMAX_VIDEO_API_KEY",
    VIDEO_MODEL_WAN_26: "BAILIAN_API_KEY",
    VIDEO_MODEL_SEEDANCE_20: "ARK_API_KEY",
}

_FORBIDDEN_FILM_BRAND_RE = re.compile(r"\b(kodak|fujifilm|ilford|cinestill)\b", re.IGNORECASE)
_MECHANICAL_ZIPPER_MACRO_RE = re.compile(
    r"(zipper\s+teeth|macro.*zipper|extreme\s+close[- ]?up.*zipper|拉链齿.*微距|拉锁.*微距)",
    re.IGNORECASE,
)


def normalize_video_provider(raw: Any) -> str:
    key = str(raw or VIDEO_MODEL_MINIMAX_H3).strip().lower()
    provider = _PROVIDER_ALIASES.get(key)
    if not provider:
        raise RuntimeFault(
            f"VIDEO_PROVIDER_UNSUPPORTED:{raw!r}"
        )
    return provider


def validate_cinema_prompt_sop(
    prompt: str,
    *,
    audio_policy: str = AUDIO_POLICY_NATIVE_FIRST,
) -> dict[str, Any]:
    """Validate a scene-block video prompt and audio policy against Cinema Production SOP."""
    text = str(prompt or "").strip()
    if not text:
        raise RuntimeFault("VIDEO_PROMPT_REQUIRED")
    if audio_policy == FORBIDDEN_AUDIO_POLICY_FULL_TTS_VC:
        raise RuntimeFault("VIDEO_SOP_FULL_TTS_OVERWRITE_FORBIDDEN")
    if audio_policy not in (AUDIO_POLICY_NATIVE_FIRST, AUDIO_POLICY_LOCAL_REPAIR_ONLY):
        raise RuntimeFault("VIDEO_SOP_AUDIO_POLICY_INVALID")

    violations: list[str] = []
    if _FORBIDDEN_FILM_BRAND_RE.search(text):
        violations.append("SOP_FILM_BRAND_IN_PROMPT: replace film stock brand names with neutral '35mm film grain'")
    if _MECHANICAL_ZIPPER_MACRO_RE.search(text):
        violations.append("SOP_MECHANICAL_ZIPPER_MACRO: replace zipper-teeth macro with medium body-language action")

    lower = text.lower()
    has_dry_audio_guard = ("no background music" in lower or "zero background music" in lower or "无背景乐" in text)
    has_no_sub_guard = ("no subtitles" in lower or "zero subtitles" in lower or "无字幕" in text)
    if not has_dry_audio_guard:
        violations.append("SOP_DRY_AUDIO_GUARD_MISSING: prompt must explicitly forbid background music")
    if not has_no_sub_guard:
        violations.append("SOP_NO_SUBTITLE_GUARD_MISSING: prompt must explicitly forbid burned-in subtitles")

    return {
        "passed": len(violations) == 0,
        "audio_policy": audio_policy,
        "violations": violations,
    }


def plan_video_generation(request: Mapping[str, Any]) -> dict[str, Any]:
    """Build a deterministic, zero-billing execution plan for a single scene block."""
    task_id = str(request.get("task_id", "")).strip()
    block_id = str(request.get("block_id", "")).strip()
    if not task_id or not block_id:
        raise RuntimeFault("VIDEO_TASK_AND_BLOCK_REQUIRED")

    provider = normalize_video_provider(request.get("provider", VIDEO_MODEL_MINIMAX_H3))
    model = str(request.get("model") or DEFAULT_VIDEO_MODELS[provider]).strip()
    duration = int(request.get("duration_sec", 5))
    if not 3 <= duration <= 15:
        raise RuntimeFault("VIDEO_DURATION_OUT_OF_RANGE")

    prompt = str(request.get("prompt", "")).strip()
    audio_policy = str(request.get("audio_policy") or AUDIO_POLICY_NATIVE_FIRST).strip()
    sop = validate_cinema_prompt_sop(prompt, audio_policy=audio_policy)
    if not sop["passed"]:
        raise RuntimeFault("VIDEO_SOP_VIOLATION:" + "; ".join(sop["violations"]))

    refs = list(request.get("references") or [])
    if not 1 <= len(refs) <= 9:
        raise RuntimeFault("VIDEO_REFERENCES_COUNT_INVALID")

    ratio = str(request.get("ratio") or "9:16").strip()
    resolution = str(request.get("resolution") or "768P").strip()

    return {
        "schema": 1,
        "task_id": task_id,
        "block_id": block_id,
        "provider": provider,
        "provider_label": VIDEO_MODEL_LABELS[provider],
        "model": model,
        "env_key": PROVIDER_ENV_KEYS[provider],
        "duration_sec": duration,
        "ratio": ratio,
        "resolution": resolution,
        "audio_policy": audio_policy,
        "references": refs,
        "prompt": prompt,
        "paid_model_calls": 0,
    }


def _encode_data_uri(path: Path) -> str:
    raw = path.read_bytes()
    mime = "image/jpeg" if raw[:3] == b"\xff\xd8\xff" else "image/png"
    return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")


def _http_post_json(url: str, key: str, body: dict[str, Any], *, extra_headers: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    if extra_headers:
        headers.update(extra_headers)
    req = Request(url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"), headers=headers, method="POST")
    try:
        resp = build_opener(NoRedirect()).open(req, timeout=90)
    except HTTPError as err:
        resp = err
    with resp:
        status = resp.status
        raw = resp.read(2 * 1024 * 1024).decode("utf-8", "replace").replace(key, "[redacted]")
    try:
        data = json.loads(raw)
    except ValueError:
        data = {"raw": raw[:400]}
    return status, data


def submit_minimax_h3(plan: Mapping[str, Any], base_dir: Path, key: str) -> dict[str, Any]:
    content: list[dict[str, Any]] = [{"type": "text", "text": plan["prompt"]}]
    for rel in plan["references"]:
        content.append({
            "type": "image_url",
            "role": "reference_image",
            "image_url": {"url": _encode_data_uri(base_dir / rel)},
        })
    body = {
        "model": plan["model"],
        "duration": plan["duration_sec"],
        "resolution": plan["resolution"],
        "ratio": plan["ratio"],
        "content": content,
    }
    status, data = _http_post_json("https://api.minimax.cn/v2/video_generation", key, body)
    if status != 200 or not data.get("task_id"):
        raise RuntimeFault("VIDEO_PROVIDER_SUBMIT_FAILED")
    return {"provider": VIDEO_MODEL_MINIMAX_H3, "task_id": str(data["task_id"]), "http_status": status}


def submit_wan_26(plan: Mapping[str, Any], base_dir: Path, key: str) -> dict[str, Any]:
    """Alibaba DashScope (百炼) Wan-2.6 image-to-video async submission."""
    first_ref = _encode_data_uri(base_dir / plan["references"][0])
    body = {
        "model": plan["model"],
        "input": {
            "prompt": plan["prompt"],
            "img_url": first_ref,
        },
        "parameters": {
            "resolution": "720P",
            "duration": plan["duration_sec"],
            "prompt_extend": False,
        },
    }
    status, data = _http_post_json(
        "https://dashscope.aliyuncs.com/api/v1/services/aigc/video-generation/video-synthesis",
        key,
        body,
        extra_headers={"X-DashScope-Async": "enable"},
    )
    tid = (data.get("output") or {}).get("task_id")
    if status != 200 or not tid:
        raise RuntimeFault("VIDEO_PROVIDER_SUBMIT_FAILED")
    return {"provider": VIDEO_MODEL_WAN_26, "task_id": str(tid), "http_status": status}


def submit_seedance_20(plan: Mapping[str, Any], base_dir: Path, key: str) -> dict[str, Any]:
    """Volcano Ark Seedance-2.0 content-generation async submission."""
    content: list[dict[str, Any]] = [
        {"type": "text", "text": f"{plan['prompt']} --ratio {plan['ratio']} --dur {plan['duration_sec']}"},
        {"type": "image_url", "image_url": {"url": _encode_data_uri(base_dir / plan["references"][0])}},
    ]
    body = {"model": plan["model"], "content": content}
    status, data = _http_post_json(
        "https://ark.cn-beijing.volces.com/api/v3/contents/generations/tasks",
        key,
        body,
    )
    tid = data.get("id")
    if status not in (200, 201) or not tid:
        raise RuntimeFault("VIDEO_PROVIDER_SUBMIT_FAILED")
    return {"provider": VIDEO_MODEL_SEEDANCE_20, "task_id": str(tid), "http_status": status}


def submit_video_block(
    request: Mapping[str, Any],
    base_dir: Path,
    out_dir: Path,
    approval_sha: str,
    get_key: Callable[[str], str],
    *,
    providers: Mapping[str, Callable[[Mapping[str, Any], Path, str], dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Idempotently submit one approved video block with strictly max 1 POST."""
    plan = plan_video_generation(request)
    digest = fingerprint(plan)
    if approval_sha != digest:
        raise RuntimeFault("VIDEO_PLAN_APPROVAL_MISMATCH")

    out_dir = private_directory(out_dir)
    intent_path = out_dir / "submit.intent.json"
    receipt_path = out_dir / "submit.receipt.json"
    if intent_path.exists():
        if receipt_path.exists():
            return json.loads(receipt_path.read_text(encoding="utf-8"))
        raise RuntimeFault("VIDEO_DUPLICATE_SUBMISSION_BLOCKED")

    registry = providers if providers is not None else {
        VIDEO_MODEL_MINIMAX_H3: submit_minimax_h3,
        VIDEO_MODEL_WAN_26: submit_wan_26,
        VIDEO_MODEL_SEEDANCE_20: submit_seedance_20,
    }
    fn = registry.get(plan["provider"])
    if fn is None:
        raise RuntimeFault("VIDEO_PROVIDER_UNSUPPORTED")
    key = get_key(plan["env_key"])
    if not key or not key.strip():
        raise RuntimeFault(f"VIDEO_PROVIDER_KEY_REQUIRED:{plan['env_key']}")

    intent_path.write_text(
        json.dumps(
            {
                "at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "plan_sha256": digest,
                "provider": plan["provider"],
                "model": plan["model"],
                "block_id": plan["block_id"],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    submission = fn(plan, base_dir, key.strip())
    receipt = {
        "plan_sha256": digest,
        "task_id": plan["task_id"],
        "block_id": plan["block_id"],
        "provider": plan["provider"],
        "model": plan["model"],
        "provider_task_id": submission["task_id"],
        "audio_policy": plan["audio_policy"],
        "paid_model_calls": 1,
    }
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    return receipt
