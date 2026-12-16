"""Batch 20/day short-drama orchestration policies: fast-lane gating, budget/allowlist fuses,
smart Gate 5/6 revision intent routing, and Feishu interactive review notification cards.

Pure standard library; zero live network calls or customer data.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .runtime_store import RuntimeFault

REVISION_ROUTE_ZERO_COST_REMUX = "zero_video_cost_remux"
REVISION_ROUTE_TARGETED_RESHOOT = "targeted_block_reshoot"
REVISION_ROUTE_STORYBOARD_UPDATE = "storyboard_update"

_ZERO_COST_AUDIO_EDIT_RE = re.compile(
    r"(配音|口播|读音|错字|多音字|声调|跑调|音画|同步|口型|重音|重合|配乐|bgm|背景音|音量|字幕|跳切|闪帧|切点|删掉.*秒|节奏)",
    re.IGNORECASE,
)
_VISUAL_RESHOOT_RE = re.compile(
    r"(重拍|左手|右手|两只手|双手|手背|拉链|拉锁|皮带|扣子|肚子|身材|胖|瘦|瓶子|倒出|药片|胶囊|穿帮|走路|表情|水壶|气泡|衣服|换人|画面不对)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class BatchPolicy:
    """Operator-configured safety & throughput policy for table-driven cloud production."""

    authorized_billing_open_ids: tuple[str, ...] = ()
    daily_budget_cap_cny: float = 600.0
    per_task_budget_cap_cny: float = 80.0
    max_concurrent_tasks: int = 4
    allow_fast_lane_skip_cast_scale: bool = True
    allow_auto_paid_pilot: bool = True
    allow_auto_paid_full_shoot: bool = True
    notify_chat_id: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> BatchPolicy:
        d = data or {}
        ids = tuple(str(x).strip() for x in (d.get("authorized_billing_open_ids") or ()) if str(x).strip())
        return cls(
            authorized_billing_open_ids=ids,
            daily_budget_cap_cny=float(d.get("daily_budget_cap_cny", 600.0)),
            per_task_budget_cap_cny=float(d.get("per_task_budget_cap_cny", 80.0)),
            max_concurrent_tasks=max(1, min(12, int(d.get("max_concurrent_tasks", 4)))),
            allow_fast_lane_skip_cast_scale=bool(d.get("allow_fast_lane_skip_cast_scale", True)),
            allow_auto_paid_pilot=bool(d.get("allow_auto_paid_pilot", True)),
            allow_auto_paid_full_shoot=bool(d.get("allow_auto_paid_full_shoot", True)),
            notify_chat_id=str(d.get("notify_chat_id", "")).strip(),
        )


def evaluate_fast_lane_next_stage(
    current_stage: str,
    *,
    cast_preset_locked: bool,
    scale_photo_locked: bool,
    policy: BatchPolicy,
) -> dict[str, Any]:
    """Skip redundant Gate 2 (casting) and Gate 3 (scale lineup) when locked assets are reused."""
    if (
        current_stage == "stage_1_script"
        and policy.allow_fast_lane_skip_cast_scale
        and cast_preset_locked
        and scale_photo_locked
    ):
        return {
            "fast_lane": True,
            "next_stage": "stage_4_storyboard",
            "skipped_stages": ["stage_2_casting", "stage_3_scale"],
            "reason": "locked_cast_and_scale_preset_reused",
        }
    standard_next = {
        "stage_1_script": "stage_2_casting",
        "stage_2_casting": "stage_3_scale",
        "stage_3_scale": "stage_4_storyboard",
        "stage_4_storyboard": "stage_5_video",
        "stage_5_video": "stage_6_final",
        "stage_6_final": "completed",
    }.get(current_stage, current_stage)
    return {
        "fast_lane": False,
        "next_stage": standard_next,
        "skipped_stages": [],
        "reason": "standard_gate_progression",
    }


def authorize_paid_dispatch(
    *,
    stage: str,
    reviewer_open_id: str,
    estimated_cost_cny: float,
    task_spent_cny: float,
    task_cap_cny: float,
    daily_spent_cny: float,
    policy: BatchPolicy,
) -> dict[str, Any]:
    """Enforce reviewer allowlist + per-task cap + daily global budget fuse before paid video spend."""
    if stage not in ("stage_5_video", "stage_6_final"):
        return {"allowed": True, "reason": "non_paid_stage", "estimated_cost_cny": 0.0}

    if stage == "stage_5_video" and not policy.allow_auto_paid_pilot:
        return {"allowed": False, "reason": "AUTO_PAID_PILOT_DISABLED"}
    if stage == "stage_6_final" and not policy.allow_auto_paid_full_shoot:
        return {"allowed": False, "reason": "AUTO_PAID_FULL_SHOOT_DISABLED"}

    clean_reviewer = str(reviewer_open_id or "").strip()
    if not policy.authorized_billing_open_ids:
        return {"allowed": False, "reason": "BILLING_ALLOWLIST_EMPTY"}
    if clean_reviewer not in policy.authorized_billing_open_ids:
        return {"allowed": False, "reason": f"REVIEWER_NOT_IN_BILLING_ALLOWLIST:{clean_reviewer or 'missing'}"}

    est = max(0.0, float(estimated_cost_cny))
    eff_task_cap = min(float(task_cap_cny or policy.per_task_budget_cap_cny), policy.per_task_budget_cap_cny)
    if task_spent_cny + est > eff_task_cap + 1e-6:
        return {
            "allowed": False,
            "reason": f"TASK_BUDGET_CAP_EXCEEDED:{task_spent_cny + est:.2f}>{eff_task_cap:.2f}",
        }
    if daily_spent_cny + est > policy.daily_budget_cap_cny + 1e-6:
        return {
            "allowed": False,
            "reason": f"DAILY_BUDGET_FUSE_TRIPPED:{daily_spent_cny + est:.2f}>{policy.daily_budget_cap_cny:.2f}",
        }
    return {
        "allowed": True,
        "reason": "authorized",
        "reviewer_open_id": clean_reviewer,
        "estimated_cost_cny": round(est, 2),
        "projected_task_spent_cny": round(task_spent_cny + est, 2),
        "projected_daily_spent_cny": round(daily_spent_cny + est, 2),
    }


def extract_latest_user_feedback(full_feedback: str) -> str:
    """Strip previous system summary prefixes and return only newly appended reviewer feedback."""
    text = str(full_feedback or "").strip()
    if not text:
        return ""
    markers = ("请复审签收！", "请复审签收!", "请复审！", "请复审!", "请逐镜审阅。", "即可正式签收！", "即可正式签收!")
    tail = text
    for m in markers:
        if m in tail:
            tail = tail.rsplit(m, 1)[-1].strip()
    return tail or text


def classify_revision_intent(stage: str, raw_feedback: str) -> dict[str, Any]:
    """Route Gate 5/6 rejections into ¥0 audio/edit remux vs. targeted single-block reshoot."""
    tail = extract_latest_user_feedback(raw_feedback)
    if stage in ("stage_1_script", "stage_3_scale", "stage_4_storyboard"):
        return {
            "route": REVISION_ROUTE_STORYBOARD_UPDATE,
            "estimated_video_cost_cny": 0.0,
            "feedback_tail": tail,
            "needs_visual_reshoot": False,
            "needs_audio_or_cut_polish": False,
        }
    has_visual = bool(_VISUAL_RESHOOT_RE.search(tail))
    has_audio_edit = bool(_ZERO_COST_AUDIO_EDIT_RE.search(tail))
    if has_audio_edit and not has_visual:
        return {
            "route": REVISION_ROUTE_ZERO_COST_REMUX,
            "estimated_video_cost_cny": 0.0,
            "feedback_tail": tail,
            "needs_visual_reshoot": False,
            "needs_audio_or_cut_polish": True,
        }
    return {
        "route": REVISION_ROUTE_TARGETED_RESHOOT,
        "estimated_video_cost_cny": 4.0,
        "feedback_tail": tail,
        "needs_visual_reshoot": True,
        "needs_audio_or_cut_polish": has_audio_edit,
    }


def build_feishu_review_card(
    *,
    task_id: str,
    stage_label: str,
    status_kind: str,
    summary: str,
    table_url: str,
    spent_cny: float,
    daily_spent_cny: float | None = None,
    qa_summary: str = "",
    mention_open_id: str = "",
) -> dict[str, Any]:
    """Build a concise Feishu Interactive Card (schema 2.0 compatible) for push notifications."""
    if not task_id or not stage_label:
        raise RuntimeFault("CARD_TASK_AND_STAGE_REQUIRED")
    templates = {"ready": "green", "alert": "red", "info": "blue"}
    header_color = templates.get(status_kind, "blue")
    titles = {
        "ready": f"✅ {task_id} 已就绪 · {stage_label}",
        "alert": f"⚠️ {task_id} 需要介入 · {stage_label}",
        "info": f"🎬 {task_id} 进度更新 · {stage_label}",
    }
    mention = f"<at id={mention_open_id}></at> " if mention_open_id else ""
    cost_line = f"本条累计折算：**¥{spent_cny:.1f}**"
    if daily_spent_cny is not None:
        cost_line += f" ｜ 今日总消耗：**¥{daily_spent_cny:.1f}**"
    body_lines = [f"{mention}{summary}", cost_line]
    if qa_summary:
        body_lines.append(f"机器预检：{qa_summary}")

    elements: list[dict[str, Any]] = [
        {"tag": "markdown", "content": "\n".join(body_lines)},
    ]
    if table_url:
        elements.append(
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "直达飞书审片工作台"},
                        "type": "primary",
                        "url": table_url,
                    }
                ],
            }
        )
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": header_color,
            "title": {"tag": "plain_text", "content": titles.get(status_kind, titles["info"])},
        },
        "elements": elements,
    }
