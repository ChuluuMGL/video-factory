"""Feishu Base 3-table short-drama schema, plain-Chinese 6-gate state machine, and BGM contract.

Productizes the employee-facing Feishu Base workbench for short-drama commercial
production without introducing a heavy standalone WebUI:

1. Three-table Feishu Bitable schema:
   - 品牌与SKU资产表 (brand_sku_assets)
   - 演员与声卡库表 (cast_voice_library)
   - 短剧生产任务表 (short_drama_tasks)
2. Plain-Chinese 6-gate approval state machine with strict separation of
   installation, Feishu reviewer identity (open_id), paid model billing
   authorization, pilot-before-batch verification, cascade invalidation on
   upstream edits, and human acceptance.
3. Provider-agnostic rights-cleared instrumental BGM adapter contract with an
   explicit zero-billing `user_override_bgm` human-upload slot.

Pure Python standard library; zero paid model calls or live network writes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
from .runtime_store import RuntimeFault, fingerprint
from pathlib import Path
from typing import Any, Mapping, Sequence

from .short_drama_review_bundle import SHORT_DRAMA_STAGES


STAGE_IDS: tuple[str, ...] = tuple(sid for sid, _ in SHORT_DRAMA_STAGES)
STAGE_LABELS: dict[str, str] = dict(SHORT_DRAMA_STAGES)
COMPLETED_STAGE_ID = "completed"
COMPLETED_STAGE_LABEL = "已签收成片"

DECISION_PENDING = "待审核"
DECISION_GENERATING = "生成中"
DECISION_APPROVED = "通过"
DECISION_REJECTED = "退回修改"
DECISION_STALE = "失效待重审"

DECISION_OPTIONS: tuple[str, ...] = (
    DECISION_PENDING,
    DECISION_GENERATING,
    DECISION_APPROVED,
    DECISION_REJECTED,
    DECISION_STALE,
)

BGM_MODE_API = "official_api"
BGM_MODE_OVERRIDE = "user_override_bgm"
BGM_MODE_LABELS: dict[str, str] = {
    BGM_MODE_API: "自动商用纯音乐API",
    BGM_MODE_OVERRIDE: "人工上传BGM覆盖",
}

SCRIPT_MODEL_DEEPSEEK = "deepseek"
SCRIPT_MODEL_GEMINI = "gemini"
SCRIPT_MODEL_LABELS: dict[str, str] = {
    SCRIPT_MODEL_DEEPSEEK: "DeepSeek",
    SCRIPT_MODEL_GEMINI: "Gemini",
}

VIDEO_MODEL_MINIMAX_H3 = "minimax_h3"
VIDEO_MODEL_WAN_26 = "wan_26"
VIDEO_MODEL_SEEDANCE_20 = "seedance_20"
VIDEO_MODEL_LABELS: dict[str, str] = {
    VIDEO_MODEL_MINIMAX_H3: "MiniMax-H3",
    VIDEO_MODEL_WAN_26: "Wan-2.6",
    VIDEO_MODEL_SEEDANCE_20: "Seedance-2.0",
}

EMPLOYEE_VIEW_NAME = "员工审片工作台"
SYSTEM_VIEW_NAME = "配置与系统台账"
EMPLOYEE_VISIBLE_FIELDS: tuple[str, ...] = (
    "任务编号",
    "创意Brief",
    "SKU编号",
    "审核阶段",
    "审核结论",
    "审核意见",
    "剧本与镜头摘要",
    "选用演员",
    "比例合照",
    "审片档案HTML",
    "待审视频",
)
SYSTEM_ONLY_FIELDS: tuple[str, ...] = (
    "无字幕干净母带",
    "脚本模型",
    "视频模型",
    "累计折算费用(元)",
    "费用上限(元)",
    "配乐模式",
    "人工覆盖BGM",
    "当前审核版本",
    "复审指纹",
    "自动编号",
)

_ALLOWED_AUDIO_EXTENSIONS = frozenset({".wav", ".mp3", ".m4a", ".flac"})
_FORBIDDEN_BGM_PROFILES = frozenset({"browser_scrape", "web_captcha", "unofficial_web"})

# Feishu Bitable OpenAPI field type codes:
# 1=Text, 2=Number, 3=SingleSelect, 17=Attachment, 18=SingleLink, 20=Formula, 21=DuplexLink, 1005=AutoNumber
_FEISHU_TEXT = 1
_FEISHU_NUMBER = 2
_FEISHU_SINGLE_SELECT = 3
_FEISHU_ATTACHMENT = 17
_FEISHU_LINK = 18
_FEISHU_FORMULA = 20
_FEISHU_DUPLEX_LINK = 21
_FEISHU_AUTO_NUMBER = 1005


class ShortDramaFeishuError(ValueError):
    """Raised when a short-drama Feishu gate transition or BGM contract check fails."""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message or code
        super().__init__(f"{code}: {self.message}" if message else code)


def _single_select_field(name: str, options: Sequence[str]) -> dict[str, Any]:
    return {
        "field_name": name,
        "type": _FEISHU_SINGLE_SELECT,
        "property": {"options": [{"name": opt} for opt in options]},
    }


def _auto_number_field(name: str, prefix: str) -> dict[str, Any]:
    clean = prefix.strip()
    if not clean or len(clean) > 16 or not all(c.isalnum() for c in clean):
        raise ShortDramaFeishuError(
            "SHORT_DRAMA_INVALID_PROJECT_PREFIX",
            f"project_prefix must be 1-16 ASCII alphanumeric characters, got {prefix!r}",
        )
    return {
        "field_name": name,
        "type": _FEISHU_AUTO_NUMBER,
        "property": {
            "auto_serial": {
                "type": "custom",
                "options": [
                    {"type": "fixed_text", "value": f"{clean}-"},
                    {"type": "created_time", "value": "yyyyMMdd"},
                    {"type": "fixed_text", "value": "-"},
                    {"type": "system_number", "value": "3"},
                ],
            }
        },
    }


def export_feishu_bitable_schema(
    *,
    project_prefix: str = "SD",
    task_table_name: str = "短剧生产任务表",
    sku_table_id: str | None = None,
    cast_table_id: str | None = None,
    use_auto_number: bool = True,
) -> dict[str, Any]:
    """Return the official 3-table Feishu Base schema specification for short-drama production.

    Employee-first layout: the 11 review/input fields appear first on the left in
    chronological gate order (1=Script, 2=Actors, 3=Scale Photo, 4/6=Review HTML,
    5/6=Single Active Video), while model configuration, clean textless delivery,
    and machine ledger fields sit on the right and are hidden in the default
    ``员工审片工作台`` view.
    """
    clean_table_name = task_table_name.strip()
    if not clean_table_name or len(clean_table_name) > 80:
        raise ShortDramaFeishuError(
            "SHORT_DRAMA_INVALID_TASK_TABLE_NAME",
            "task_table_name must be a non-empty string up to 80 characters",
        )
    stage_select_options = [label for _, label in SHORT_DRAMA_STAGES] + [COMPLETED_STAGE_LABEL]
    # Feishu Bitable forbids Auto Number (1005) as Column 1, but accepts Formula (20)
    # referencing a hidden Auto Number field (`[自动编号]`) as Column 1 so every row's
    # primary title is a clean, immutable auto-numbered task ID (`QY-20261213-001`).
    task_id_primary_field: dict[str, Any] = (
        {
            "field_name": "任务编号",
            "type": _FEISHU_FORMULA,
            "property": {"formula_expression": "[自动编号]"},
        }
        if use_auto_number
        else {"field_name": "任务编号", "type": _FEISHU_TEXT}
    )
    auto_serial_field: list[dict[str, Any]] = (
        [_auto_number_field("自动编号", project_prefix)] if use_auto_number else []
    )
    sku_field: dict[str, Any] = (
        {
            "field_name": "SKU编号",
            "type": _FEISHU_LINK,
            "property": {"table_id": sku_table_id, "multiple": False},
        }
        if sku_table_id
        else {"field_name": "SKU编号", "type": _FEISHU_TEXT}
    )
    actors_field: dict[str, Any] = (
        {
            "field_name": "选用演员",
            "type": _FEISHU_LINK,
            "property": {"table_id": cast_table_id, "multiple": True},
        }
        if cast_table_id
        else {"field_name": "选用演员", "type": _FEISHU_TEXT}
    )

    core_review_fields: list[dict[str, Any]] = [
        {"field_name": "创意Brief", "type": _FEISHU_TEXT},
        sku_field,
        _single_select_field("审核阶段", stage_select_options),
        _single_select_field("审核结论", DECISION_OPTIONS),
        {"field_name": "审核意见", "type": _FEISHU_TEXT},
        {"field_name": "剧本与镜头摘要", "type": _FEISHU_TEXT},
        actors_field,
        {"field_name": "比例合照", "type": _FEISHU_ATTACHMENT},
        {"field_name": "审片档案HTML", "type": _FEISHU_ATTACHMENT},
        {"field_name": "待审视频", "type": _FEISHU_ATTACHMENT},
    ]
    system_and_config_fields: list[dict[str, Any]] = [
        {"field_name": "无字幕干净母带", "type": _FEISHU_ATTACHMENT},
        _single_select_field("脚本模型", tuple(SCRIPT_MODEL_LABELS.values())),
        _single_select_field("视频模型", tuple(VIDEO_MODEL_LABELS.values())),
        {"field_name": "累计折算费用(元)", "type": _FEISHU_NUMBER},
        {"field_name": "费用上限(元)", "type": _FEISHU_NUMBER},
        _single_select_field("配乐模式", tuple(BGM_MODE_LABELS.values())),
        {"field_name": "人工覆盖BGM", "type": _FEISHU_ATTACHMENT},
        {"field_name": "当前审核版本", "type": _FEISHU_TEXT},
        {"field_name": "复审指纹", "type": _FEISHU_TEXT},
        *auto_serial_field,
    ]

    tables = [
        {
            "table_key": "brand_sku_assets",
            "table_name": "品牌与SKU资产表",
            "primary_key": "SKU编号",
            "fields": [
                {"field_name": "SKU编号", "type": _FEISHU_TEXT},
                {"field_name": "品牌名称", "type": _FEISHU_TEXT},
                {"field_name": "产品类别与尺寸基准", "type": _FEISHU_TEXT},
                {"field_name": "主推卖点与禁用词", "type": _FEISHU_TEXT},
                {"field_name": "SKU色标基准", "type": _FEISHU_TEXT},
                {"field_name": "主品基准图", "type": _FEISHU_ATTACHMENT},
                _single_select_field("资产状态", ("草稿", "已锁定", "已停用")),
            ],
        },
        {
            "table_key": "cast_voice_library",
            "table_name": "演员与声卡库表",
            "primary_key": "演员代号",
            "fields": [
                {"field_name": "演员代号", "type": _FEISHU_TEXT},
                {"field_name": "角色定位", "type": _FEISHU_TEXT},
                {"field_name": "身高基准(cm)", "type": _FEISHU_NUMBER},
                {"field_name": "基础人设图", "type": _FEISHU_ATTACHMENT},
                {"field_name": "定妆三视图", "type": _FEISHU_ATTACHMENT},
                {"field_name": "绑定音色ID", "type": _FEISHU_TEXT},
                {"field_name": "声卡试听样例", "type": _FEISHU_ATTACHMENT},
                _single_select_field("锁定状态", ("待试妆", "已锁定", "已停用")),
            ],
        },
        {
            "table_key": "short_drama_tasks",
            "table_name": clean_table_name,
            "primary_key": "任务编号",
            "fields": [
                task_id_primary_field,
                *core_review_fields,
                *system_and_config_fields,
            ],
            "views": [
                {
                    "view_name": EMPLOYEE_VIEW_NAME,
                    "view_type": "grid",
                    "visible_fields": list(EMPLOYEE_VISIBLE_FIELDS),
                    "hidden_fields": [f["field_name"] for f in system_and_config_fields],
                },
                {
                    "view_name": SYSTEM_VIEW_NAME,
                    "view_type": "grid",
                    "visible_fields": list(EMPLOYEE_VISIBLE_FIELDS) + [f["field_name"] for f in system_and_config_fields],
                    "hidden_fields": [],
                },
            ],
        },
    ]

    return {
        "schema": 1,
        "workflow": "short_drama_commercial_v02",
        "project_prefix": project_prefix.strip(),
        "table_count": len(tables),
        "tables": tables,
        "stage_order": [{"id": sid, "label": label} for sid, label in SHORT_DRAMA_STAGES],
        "completed_stage": {"id": COMPLETED_STAGE_ID, "label": COMPLETED_STAGE_LABEL},
        "decision_options": list(DECISION_OPTIONS),
        "script_models": list(SCRIPT_MODEL_LABELS.values()),
        "video_models": list(VIDEO_MODEL_LABELS.values()),
        "paid_model_calls": 0,
    }


@dataclass(frozen=True)
class ShortDramaTaskState:
    task_id: str
    sku_id: str
    current_stage: str = "stage_1_script"
    decision: str = DECISION_PENDING
    revision: int = 1
    stage_statuses: Mapping[str, str] = field(default_factory=dict)
    scale_lineup_locked: bool = False
    billing_authorized: bool = False
    pilot_approved: bool = False
    audit_sheets_verified: bool = False
    bundle_sha256: str = ""
    budget_spent_cny: float = 0.0
    budget_cap_cny: float = 300.0
    last_feedback: str = ""
    last_reviewer_open_id: str = ""

    def normalized_statuses(self) -> dict[str, str]:
        return {sid: str(self.stage_statuses.get(sid, "pending")) for sid in STAGE_IDS}

    def to_dict(self) -> dict[str, Any]:
        stage_label = (
            COMPLETED_STAGE_LABEL
            if self.current_stage == COMPLETED_STAGE_ID
            else STAGE_LABELS.get(self.current_stage, self.current_stage)
        )
        return {
            "task_id": self.task_id,
            "sku_id": self.sku_id,
            "current_stage": self.current_stage,
            "current_stage_label": stage_label,
            "decision": self.decision,
            "revision": self.revision,
            "stage_statuses": self.normalized_statuses(),
            "scale_lineup_locked": self.scale_lineup_locked,
            "billing_authorized": self.billing_authorized,
            "pilot_approved": self.pilot_approved,
            "audit_sheets_verified": self.audit_sheets_verified,
            "bundle_sha256": self.bundle_sha256,
            "budget_spent_cny": round(float(self.budget_spent_cny), 2),
            "budget_cap_cny": round(float(self.budget_cap_cny), 2),
            "last_feedback": self.last_feedback,
            "last_reviewer_open_id": self.last_reviewer_open_id,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ShortDramaTaskState:
        return cls(
            task_id=str(data["task_id"]),
            sku_id=str(data["sku_id"]),
            current_stage=str(data.get("current_stage", "stage_1_script")),
            decision=str(data.get("decision", DECISION_PENDING)),
            revision=int(data.get("revision", 1)),
            stage_statuses=dict(data.get("stage_statuses", {})),
            scale_lineup_locked=bool(data.get("scale_lineup_locked", False)),
            billing_authorized=bool(data.get("billing_authorized", False)),
            pilot_approved=bool(data.get("pilot_approved", False)),
            audit_sheets_verified=bool(data.get("audit_sheets_verified", False)),
            bundle_sha256=str(data.get("bundle_sha256", "")),
            budget_spent_cny=float(data.get("budget_spent_cny", 0.0)),
            budget_cap_cny=float(data.get("budget_cap_cny", 300.0)),
            last_feedback=str(data.get("last_feedback", "")),
            last_reviewer_open_id=str(data.get("last_reviewer_open_id", "")),
        )


@dataclass(frozen=True)
class GateReviewEvent:
    action: str  # "approve" | "reject" | "authorize_billing" | "approve_pilot" | "upstream_revision"
    stage: str
    reviewer_open_id: str
    authorized_open_ids: tuple[str, ...]
    target_revision: int
    feedback: str = ""
    bundle_sha256: str = ""
    scale_lineup_locked: bool | None = None
    audit_sheets_verified: bool | None = None
    actors_locked: bool | None = None
    storyboard_ready: bool | None = None
    projected_cost_cny: float | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> GateReviewEvent:
        return cls(
            action=str(data["action"]),
            stage=str(data["stage"]),
            reviewer_open_id=str(data.get("reviewer_open_id", "")),
            authorized_open_ids=tuple(str(x) for x in data.get("authorized_open_ids", ())),
            target_revision=int(data["target_revision"]),
            feedback=str(data.get("feedback", "")),
            bundle_sha256=str(data.get("bundle_sha256", "")),
            scale_lineup_locked=(
                bool(data["scale_lineup_locked"]) if data.get("scale_lineup_locked") is not None else None
            ),
            audit_sheets_verified=(
                bool(data["audit_sheets_verified"]) if data.get("audit_sheets_verified") is not None else None
            ),
            actors_locked=(
                bool(data["actors_locked"]) if data.get("actors_locked") is not None else None
            ),
            storyboard_ready=(
                bool(data["storyboard_ready"]) if data.get("storyboard_ready") is not None else None
            ),
            projected_cost_cny=(
                float(data["projected_cost_cny"]) if data.get("projected_cost_cny") is not None else None
            ),
        )


def build_feishu_writeback_patch(
    state: ShortDramaTaskState,
    *,
    include_feedback: bool = True,
) -> dict[str, Any]:
    """Build an idempotent Feishu Base record field patch for `短剧生产任务表`."""
    stage_label = (
        COMPLETED_STAGE_LABEL
        if state.current_stage == COMPLETED_STAGE_ID
        else STAGE_LABELS[state.current_stage]
    )
    digest_material = f"{state.task_id}:{state.sku_id}:r{state.revision}:{state.current_stage}:{state.bundle_sha256}"
    review_fingerprint = hashlib.sha256(digest_material.encode("utf-8")).hexdigest()[:16]
    patch: dict[str, Any] = {
        "审核阶段": stage_label,
        "审核结论": state.decision,
        "当前审核版本": f"r{state.revision}",
        "累计折算费用(元)": round(float(state.budget_spent_cny), 2),
        "费用上限(元)": round(float(state.budget_cap_cny), 2),
        "复审指纹": review_fingerprint,
    }
    if include_feedback and state.last_feedback:
        patch["审核意见"] = state.last_feedback
    return patch


def evaluate_gate_transition(
    state: ShortDramaTaskState,
    event: GateReviewEvent,
) -> tuple[ShortDramaTaskState, dict[str, Any]]:
    """Validate and apply a plain-Chinese 6-gate Feishu review event."""
    if not event.reviewer_open_id.strip() or event.reviewer_open_id not in event.authorized_open_ids:
        raise ShortDramaFeishuError(
            "SHORT_DRAMA_UNAUTHORIZED_REVIEWER",
            f"Reviewer open_id '{event.reviewer_open_id}' is not authorized for this gate",
        )
    if event.target_revision != state.revision:
        raise ShortDramaFeishuError(
            "SHORT_DRAMA_STALE_REVISION",
            f"Event targets revision r{event.target_revision}, current revision is r{state.revision}",
        )
    if event.stage not in STAGE_LABELS:
        raise ShortDramaFeishuError(
            "SHORT_DRAMA_INVALID_STAGE",
            f"Unknown stage '{event.stage}'; expected one of {STAGE_IDS}",
        )

    statuses = state.normalized_statuses()
    next_bundle_sha = event.bundle_sha256.strip() or state.bundle_sha256

    if event.action == "upstream_revision":
        rev_idx = STAGE_IDS.index(event.stage)
        statuses[event.stage] = "pending"
        for downstream in STAGE_IDS[rev_idx + 1 :]:
            statuses[downstream] = "stale"
        next_state = ShortDramaTaskState(
            task_id=state.task_id,
            sku_id=state.sku_id,
            current_stage=event.stage,
            decision=DECISION_STALE,
            revision=state.revision + 1,
            stage_statuses=statuses,
            scale_lineup_locked=state.scale_lineup_locked if rev_idx > STAGE_IDS.index("stage_3_scale") else False,
            billing_authorized=False,
            pilot_approved=False,
            audit_sheets_verified=False,
            bundle_sha256=next_bundle_sha,
            budget_spent_cny=state.budget_spent_cny,
            budget_cap_cny=state.budget_cap_cny,
            last_feedback=event.feedback.strip() or f"上游修订触发 {STAGE_LABELS[event.stage]} 及后续关卡重审",
            last_reviewer_open_id=event.reviewer_open_id,
        )
        return next_state, build_feishu_writeback_patch(next_state, include_feedback=True)

    if state.current_stage == COMPLETED_STAGE_ID:
        raise ShortDramaFeishuError(
            "SHORT_DRAMA_ALREADY_COMPLETED",
            f"Task {state.task_id} is already signed off; trigger upstream_revision to reopen",
        )
    if event.stage != state.current_stage:
        raise ShortDramaFeishuError(
            "SHORT_DRAMA_STAGE_SKIP_BLOCKED",
            f"Cannot apply '{event.action}' on '{event.stage}' while active gate is '{state.current_stage}'",
        )

    if event.action == "reject":
        if not event.feedback.strip():
            raise ShortDramaFeishuError(
                "SHORT_DRAMA_REJECTION_NEEDS_FEEDBACK",
                "Rejecting a gate requires non-empty 审核意见 before changing status to 退回修改",
            )
        statuses[event.stage] = "rejected"
        next_state = ShortDramaTaskState(
            task_id=state.task_id,
            sku_id=state.sku_id,
            current_stage=state.current_stage,
            decision=DECISION_REJECTED,
            revision=state.revision + 1,
            stage_statuses=statuses,
            scale_lineup_locked=state.scale_lineup_locked,
            billing_authorized=False if event.stage == "stage_5_video" else state.billing_authorized,
            pilot_approved=False if event.stage == "stage_5_video" else state.pilot_approved,
            audit_sheets_verified=False if event.stage == "stage_6_final" else state.audit_sheets_verified,
            bundle_sha256=next_bundle_sha,
            budget_spent_cny=state.budget_spent_cny,
            budget_cap_cny=state.budget_cap_cny,
            last_feedback=event.feedback.strip(),
            last_reviewer_open_id=event.reviewer_open_id,
        )
        return next_state, build_feishu_writeback_patch(next_state, include_feedback=True)

    if event.action == "authorize_billing":
        if event.stage != "stage_5_video":
            raise ShortDramaFeishuError(
                "SHORT_DRAMA_BILLING_STAGE_INVALID",
                "Paid video billing authorization only applies at stage_5_video",
            )
        projected = float(event.projected_cost_cny) if event.projected_cost_cny is not None else 0.0
        if projected < 0 or state.budget_spent_cny + projected > state.budget_cap_cny:
            raise ShortDramaFeishuError(
                "SHORT_DRAMA_BUDGET_EXCEEDED",
                f"Projected total {state.budget_spent_cny + projected:.2f} exceeds cap {state.budget_cap_cny:.2f}",
            )
        next_state = ShortDramaTaskState(
            task_id=state.task_id,
            sku_id=state.sku_id,
            current_stage=state.current_stage,
            decision=DECISION_PENDING,
            revision=state.revision,
            stage_statuses=statuses,
            scale_lineup_locked=state.scale_lineup_locked,
            billing_authorized=True,
            pilot_approved=state.pilot_approved,
            audit_sheets_verified=state.audit_sheets_verified,
            bundle_sha256=next_bundle_sha,
            budget_spent_cny=state.budget_spent_cny,
            budget_cap_cny=state.budget_cap_cny,
            last_feedback=event.feedback.strip() or state.last_feedback,
            last_reviewer_open_id=event.reviewer_open_id,
        )
        return next_state, build_feishu_writeback_patch(next_state, include_feedback=False)

    if event.action == "approve_pilot":
        if event.stage != "stage_5_video":
            raise ShortDramaFeishuError(
                "SHORT_DRAMA_PILOT_STAGE_INVALID",
                "Pilot approval only applies at stage_5_video (先试拍、再全拍)",
            )
        if not state.billing_authorized:
            raise ShortDramaFeishuError(
                "SHORT_DRAMA_BILLING_NOT_AUTHORIZED",
                "Authorize paid billing before approving pilot shots",
            )
        next_state = ShortDramaTaskState(
            task_id=state.task_id,
            sku_id=state.sku_id,
            current_stage=state.current_stage,
            decision=DECISION_PENDING,
            revision=state.revision,
            stage_statuses=statuses,
            scale_lineup_locked=state.scale_lineup_locked,
            billing_authorized=True,
            pilot_approved=True,
            audit_sheets_verified=state.audit_sheets_verified,
            bundle_sha256=next_bundle_sha,
            budget_spent_cny=state.budget_spent_cny,
            budget_cap_cny=state.budget_cap_cny,
            last_feedback=event.feedback.strip() or state.last_feedback,
            last_reviewer_open_id=event.reviewer_open_id,
        )
        return next_state, build_feishu_writeback_patch(next_state, include_feedback=False)

    if event.action != "approve":
        raise ShortDramaFeishuError("SHORT_DRAMA_UNKNOWN_ACTION", f"Unsupported action '{event.action}'")

    scale_locked = (
        event.scale_lineup_locked if event.scale_lineup_locked is not None else state.scale_lineup_locked
    )
    audit_verified = (
        event.audit_sheets_verified if event.audit_sheets_verified is not None else state.audit_sheets_verified
    )

    if event.stage == "stage_2_casting" and event.actors_locked is False:
        raise ShortDramaFeishuError(
            "SHORT_DRAMA_ACTORS_REQUIRED",
            "Link and lock cast actors (选用演员) before approving stage_2_casting",
        )
    if event.stage == "stage_3_scale" and not scale_locked:
        raise ShortDramaFeishuError(
            "SHORT_DRAMA_SCALE_LINEUP_REQUIRED",
            "Lock the ensemble height + product scale lineup sheet before unlocking stage_4_storyboard",
        )
    if event.stage == "stage_4_storyboard" and event.storyboard_ready is False:
        raise ShortDramaFeishuError(
            "SHORT_DRAMA_STORYBOARD_REQUIRED",
            "Attach the 8-field director storyboard HTML (审片档案HTML) before approving stage_4_storyboard",
        )
    if event.stage == "stage_5_video":
        if not state.billing_authorized:
            raise ShortDramaFeishuError(
                "SHORT_DRAMA_BILLING_NOT_AUTHORIZED",
                "Explicit billing authorization is required before approving stage_5_video",
            )
        if not state.pilot_approved:
            raise ShortDramaFeishuError(
                "SHORT_DRAMA_PILOT_NOT_APPROVED",
                "Approve 2-3 pilot shots (approve_pilot) before closing full-batch stage_5_video",
            )
    if event.stage == "stage_6_final":
        if not audit_verified or not next_bundle_sha:
            raise ShortDramaFeishuError(
                "SHORT_DRAMA_AUDIT_SHEETS_REQUIRED",
                "Final sign-off requires verified audit sheets and a review_bundle_receipt bundle_sha256",
            )

    statuses[event.stage] = "approved"
    cur_idx = STAGE_IDS.index(event.stage)
    if cur_idx + 1 < len(STAGE_IDS):
        next_stage = STAGE_IDS[cur_idx + 1]
        next_decision = DECISION_PENDING
    else:
        next_stage = COMPLETED_STAGE_ID
        next_decision = DECISION_APPROVED

    next_state = ShortDramaTaskState(
        task_id=state.task_id,
        sku_id=state.sku_id,
        current_stage=next_stage,
        decision=next_decision,
        revision=state.revision,
        stage_statuses=statuses,
        scale_lineup_locked=scale_locked,
        billing_authorized=state.billing_authorized,
        pilot_approved=state.pilot_approved,
        audit_sheets_verified=audit_verified,
        bundle_sha256=next_bundle_sha,
        budget_spent_cny=state.budget_spent_cny,
        budget_cap_cny=state.budget_cap_cny,
        last_feedback=event.feedback.strip() or state.last_feedback,
        last_reviewer_open_id=event.reviewer_open_id,
    )
    return next_state, build_feishu_writeback_patch(next_state, include_feedback=False)


def plan_bgm_track(request: Mapping[str, Any], *, base_dir: Path | None = None) -> dict[str, Any]:
    """Validate an unattended rights-cleared BGM API plan or a zero-billing human override track."""
    mode = str(request.get("mode", BGM_MODE_API)).strip()
    task_id = str(request.get("task_id", "")).strip()
    if not task_id:
        raise ShortDramaFeishuError("BGM_MISSING_TASK_ID", "BGM plan requires a non-empty task_id")

    if mode == BGM_MODE_OVERRIDE:
        raw_path = str(request.get("override_audio_path", "")).strip()
        if not raw_path:
            raise ShortDramaFeishuError(
                "BGM_OVERRIDE_PATH_REQUIRED",
                "user_override_bgm mode requires override_audio_path",
            )
        audio_path = Path(raw_path)
        if not audio_path.is_absolute() and base_dir is not None:
            audio_path = base_dir / audio_path
        if audio_path.is_symlink() or not audio_path.is_file():
            raise ShortDramaFeishuError(
                "BGM_OVERRIDE_NOT_REGULAR_FILE",
                f"Override BGM audio must be an existing regular file: {audio_path}",
            )
        if audio_path.suffix.lower() not in _ALLOWED_AUDIO_EXTENSIONS:
            raise ShortDramaFeishuError(
                "BGM_UNSUPPORTED_AUDIO_FORMAT",
                f"Unsupported BGM extension '{audio_path.suffix}'; allowed: {sorted(_ALLOWED_AUDIO_EXTENSIONS)}",
            )
        raw_bytes = audio_path.read_bytes()
        if not raw_bytes:
            raise ShortDramaFeishuError("BGM_EMPTY_AUDIO_FILE", f"Override BGM file is empty: {audio_path.name}")
        return {
            "schema": 1,
            "task_id": task_id,
            "mode": BGM_MODE_OVERRIDE,
            "mode_label": BGM_MODE_LABELS[BGM_MODE_OVERRIDE],
            "filename": audio_path.name,
            "bytes": len(raw_bytes),
            "sha256": hashlib.sha256(raw_bytes).hexdigest(),
            "commercial_rights_cleared": bool(request.get("commercial_rights_cleared", True)),
            "requires_billing_approval": False,
            "paid_model_calls": 0,
        }

    if mode != BGM_MODE_API:
        raise ShortDramaFeishuError(
            "BGM_INVALID_MODE",
            f"Unsupported BGM mode '{mode}'; expected '{BGM_MODE_API}' or '{BGM_MODE_OVERRIDE}'",
        )

    provider_profile = str(request.get("provider_profile", "")).strip().lower()
    if not provider_profile or provider_profile in _FORBIDDEN_BGM_PROFILES:
        raise ShortDramaFeishuError(
            "BGM_UNATTENDED_API_REQUIRED",
            "Automated BGM requires an official unattended API profile (no web scraping or CAPTCHA flows)",
        )
    if request.get("commercial_rights_cleared") is not True:
        raise ShortDramaFeishuError(
            "BGM_RIGHTS_NOT_CLEARED",
            "Official BGM API profile must declare commercial_rights_cleared=true",
        )
    if request.get("force_instrumental") is not True:
        raise ShortDramaFeishuError(
            "BGM_VOCALS_NOT_ALLOWED_UNDER_DIALOGUE",
            "Short-drama commercial BGM must enforce force_instrumental=true so vocals do not collide with dialogue",
        )

    duration_ms = int(request.get("target_duration_ms", 0))
    if duration_ms < 5000 or duration_ms > 300000:
        raise ShortDramaFeishuError(
            "BGM_INVALID_DURATION_MS",
            f"target_duration_ms must be between 5000 and 300000, got {duration_ms}",
        )

    arc = request.get("emotional_arc", ())
    if not isinstance(arc, Sequence) or isinstance(arc, (str, bytes)) or len(arc) == 0:
        raise ShortDramaFeishuError(
            "BGM_EMOTIONAL_ARC_REQUIRED",
            "Official BGM plan requires at least one emotional_arc beat segment",
        )
    normalized_arc: list[dict[str, Any]] = []
    prev_end = 0
    for seg in arc:
        start_ms = int(seg["start_ms"])
        end_ms = int(seg["end_ms"])
        mood = str(seg.get("mood", "")).strip()
        if start_ms < prev_end or end_ms <= start_ms or end_ms > duration_ms or not mood:
            raise ShortDramaFeishuError(
                "BGM_INVALID_ARC_SEGMENT",
                f"Invalid emotional_arc segment {seg} for duration_ms={duration_ms}",
            )
        normalized_arc.append({"start_ms": start_ms, "end_ms": end_ms, "mood": mood})
        prev_end = end_ms

    estimated_cost = float(request.get("estimated_cost_cny", 0.0))
    budget_cap = float(request.get("budget_cap_cny", 30.0))
    if not (math.isfinite(estimated_cost) and math.isfinite(budget_cap) and 0 <= estimated_cost <= budget_cap):
        raise ShortDramaFeishuError(
            "BGM_BUDGET_EXCEEDED",
            f"Estimated BGM cost {estimated_cost:.2f} exceeds cap {budget_cap:.2f}",
        )

    return {
        "schema": 1,
        "task_id": task_id,
        "mode": BGM_MODE_API,
        "mode_label": BGM_MODE_LABELS[BGM_MODE_API],
        "provider_profile": provider_profile,
        "commercial_rights_cleared": True,
        "force_instrumental": True,
        "target_duration_ms": duration_ms,
        "emotional_arc": normalized_arc,
        "estimated_cost_cny": round(estimated_cost, 2),
        "budget_cap_cny": round(budget_cap, 2),
        "requires_billing_approval": True,
        "paid_model_calls": 0,
    }


def register(subparsers: Any) -> None:
    """Register `vfctl short-drama-feishu` subcommands."""
    parser = subparsers.add_parser(
        "short-drama-feishu",
        help="export 3-table Feishu Base schema, evaluate 6-gate reviews, and plan BGM (no paid calls)",
    )
    sub = parser.add_subparsers(dest="feishu_sd_action", required=True)

    s = sub.add_parser("schema", help="export 3-table Feishu Bitable schema and 6-gate options")
    s.add_argument("--out", type=Path, default=None)
    s.add_argument("--project-prefix", default="SD")
    s.add_argument("--task-table-name", default="短剧生产任务表")
    s.add_argument("--sku-table-id", default=None)
    s.add_argument("--text-task-id", action="store_true")

    ps = sub.add_parser("plan-script", help="validate a brief-driven short-drama script request (0 paid calls)")
    ps.add_argument("--request", type=Path, required=True)

    rs = sub.add_parser("render-script", help="execute one approved DeepSeek or Gemini short-drama script plan")
    rs.add_argument("--request", type=Path, required=True)
    rs.add_argument("--out-dir", type=Path, required=True)
    rs.add_argument("--approve-plan", required=True)
    rs.add_argument("--key-file", type=Path, required=True)

    t = sub.add_parser("transition", help="validate a 6-gate Feishu review event and emit writeback patch")
    t.add_argument("--state", type=Path, required=True)
    t.add_argument("--event", type=Path, required=True)

    b = sub.add_parser("plan-bgm", help="validate an official BGM API plan or user_override_bgm file")
    b.add_argument("--request", type=Path, required=True)


    render = sub.add_parser("render-bgm", help="execute one approved music plan or copy operator audio")
    render.add_argument("--request", type=Path, required=True)
    render.add_argument("--out-dir", type=Path, required=True)
    render.add_argument("--approve-plan")
    render.add_argument("--key-file", type=Path)
    evidence = sub.add_parser("record-evidence", help="record separate host-authorized gate prerequisites")
    for arg in ("project", "record", "stage"):
        evidence.add_argument("--" + arg, required=True)
    evidence.add_argument("--revision", type=int, required=True)
    evidence.add_argument("--root", type=Path, required=True)
    evidence.add_argument("--admin-token-file", type=Path, required=True)
    evidence.add_argument("--action", choices=("lock-scale","verify-bundle","authorize_billing","approve_pilot"), required=True)
    evidence.add_argument("--bundle-sha256", default="")
    evidence.add_argument("--quoted-cny", type=float)


def cli(args: Any) -> int:
    """Execute `vfctl short-drama-feishu`."""
    try:
        if args.feishu_sd_action == "schema":
            payload = export_feishu_bitable_schema(
                project_prefix=args.project_prefix,
                task_table_name=args.task_table_name,
                sku_table_id=args.sku_table_id,
                use_auto_number=not args.text_task_id,
            )
            text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
            if args.out is not None:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(text, encoding="utf-8")
            print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
            return 0
        if args.feishu_sd_action == "plan-script":
            from .short_drama_script import plan_short_drama_script
            req = json.loads(args.request.read_text(encoding="utf-8"))
            receipt = plan_short_drama_script(req)
            print(json.dumps(receipt, ensure_ascii=False, sort_keys=True))
            return 0
        if args.feishu_sd_action == "render-script":
            from .runtime_cli import secret_input
            from .short_drama_script import render_short_drama_script
            req = json.loads(args.request.read_text(encoding="utf-8"))
            receipt = render_short_drama_script(
                req,
                args.out_dir,
                args.approve_plan,
                lambda: secret_input(args.key_file, ""),
            )
            print(json.dumps(receipt, ensure_ascii=False, sort_keys=True))
            return 0
        if args.feishu_sd_action == "transition":
            state = ShortDramaTaskState.from_dict(json.loads(args.state.read_text(encoding="utf-8")))
            event = GateReviewEvent.from_dict(json.loads(args.event.read_text(encoding="utf-8")))
            next_state, patch = evaluate_gate_transition(state, event)
            out = {
                "next_state": next_state.to_dict(),
                "feishu_writeback_patch": patch,
                "paid_model_calls": 0,
            }
            print(json.dumps(out, ensure_ascii=False, sort_keys=True))
            return 0
        if args.feishu_sd_action == "record-evidence":
            from .postgres_store import selected_store
            from .runtime_cli import secret_input
            from .short_drama_native import record_evidence
            receipt = record_evidence(selected_store()(args.root), secret_input(args.admin_token_file, ""),
                                      args.project, args.record, args.revision, args.stage, args.action,
                                      digest=args.bundle_sha256, cost=args.quoted_cny)
            print(json.dumps(receipt))
            return 0
        if args.feishu_sd_action == "render-bgm":
            from .runtime_cli import secret_input
            from .short_drama_music import render
            request = json.loads(args.request.read_text())
            receipt = render(request, args.request.parent, args.out_dir, args.approve_plan,
                             lambda: secret_input(args.key_file, "") if args.key_file else "")
            print(json.dumps(receipt))
            return 0
        if args.feishu_sd_action == "plan-bgm":
            req = json.loads(args.request.read_text(encoding="utf-8"))
            receipt = plan_bgm_track(req, base_dir=args.request.parent)
            receipt["plan_sha256"] = fingerprint(receipt)
            print(json.dumps(receipt, ensure_ascii=False, sort_keys=True))
            return 0
        raise ShortDramaFeishuError("SHORT_DRAMA_UNKNOWN_ACTION", str(args.feishu_sd_action))
    except (ShortDramaFeishuError, RuntimeFault, OSError, KeyError, ValueError, json.JSONDecodeError) as err:
        code = err.code if isinstance(err, ShortDramaFeishuError) else "SHORT_DRAMA_FEISHU_CLI_ERROR"
        print(json.dumps({"error": code, "detail": str(err)}, ensure_ascii=False, sort_keys=True))
        return 2
