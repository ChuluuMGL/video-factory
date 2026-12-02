"""Short-drama ad workflow v0.2 contracts and pre-billing quality gates.

Pure standard-library guards intended to sit ahead of paid image/video
submission and final deliverable assembly:

1. One-hop actor identity lineage lock (RawIdentity -> StateLookSheet).
2. Cascade stale invalidation when an upstream look sheet changes.
3. SKU HSV color-swatch drift audit (circular hue + saturation bounds).
4. Director Scene-Block + FacelessInsertBridge static preflight (slicing cap,
   opening hook window, 180-degree axis consistency, and no_music lock).
5. Deliverable audio consistency gate (blocks mixing placeholder TTS with
   native voice-card audio or abrupt ambient floor jumps).

No provider I/O occurs in this module. Paid execution and human acceptance
remain strictly separate upstream/downstream concerns.
"""
from __future__ import annotations

import colorsys
from dataclasses import dataclass, field, replace
from statistics import median
from typing import Iterable, Mapping, Sequence


class ShortDramaGateError(ValueError):
    """Raised when a hard pre-billing or pre-delivery gate rejects an input."""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message or code
        super().__init__(f"{code}: {self.message}" if message else code)


@dataclass(frozen=True)
class RawIdentity:
    actor_id: str
    sha256: str


@dataclass(frozen=True)
class StateLookSheet:
    look_id: str
    actor_id: str
    state: str
    sha256: str
    parent_sha256: str
    lineage_depth: int
    wardrobe_lock: str
    review_status: str = "pending"
    approved_by: str | None = None
    version: int = 1


@dataclass(frozen=True)
class VoiceCard:
    voice_card_id: str
    actor_id: str
    sample_sha256: str
    language: str
    review_status: str = "pending"
    approved_by: str | None = None


@dataclass(frozen=True)
class ColorSwatchLock:
    swatch_id: str
    sku_id: str
    hue_min_deg: float
    hue_max_deg: float
    sat_min_pct: float
    sat_max_pct: float


@dataclass(frozen=True)
class GenerationRequest:
    unit_id: str
    unit_kind: str  # "keyframe" | "scene_block" | "faceless_bridge" | "post_ending"
    has_face: bool
    identity_look: StateLookSheet | None = None
    raw_identity: RawIdentity | None = None
    no_music: bool = True
    voice_cards: tuple[VoiceCard, ...] = ()


@dataclass(frozen=True)
class SceneBlockPlan:
    block_id: str
    scene_id: str
    start_sec: float
    end_sec: float
    cuts_inside: int
    has_conflict_or_hook: bool = False
    screen_sides: Mapping[str, str] = field(default_factory=dict)  # actor_id -> "left" | "right"
    axis_change_motivated: bool = False
    no_music: bool = True


@dataclass(frozen=True)
class TimelineClip:
    clip_id: str
    unit_kind: str  # "scene_block" | "faceless_bridge" | "post_ending"
    status: str  # "approved" | "pending" | "stale" | "rejected"
    look_id: str | None = None
    look_sha256: str | None = None
    audio_source: str = "native_voice_card"  # "native_voice_card" | "placeholder_tts" | "silent"
    ambient_dbfs: float | None = None


@dataclass(frozen=True)
class ColorAuditResult:
    unit_id: str
    hue_deg: float
    sat_pct: float
    val_pct: float
    passed: bool
    reason: str = ""


@dataclass(frozen=True)
class PreflightReport:
    ok: bool
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


def validate_identity_lineage(request: GenerationRequest) -> None:
    """Enforce one-hop approved identity anchors on face-bearing requests."""
    if not request.has_face or request.unit_kind in ("faceless_bridge", "post_ending"):
        return

    look = request.identity_look
    raw = request.raw_identity
    if look is None or raw is None:
        raise ShortDramaGateError(
            "SHORT_DRAMA_IDENTITY_ANCHOR_MISSING",
            f"{request.unit_id} requires both raw_identity and approved StateLookSheet",
        )
    if look.actor_id != raw.actor_id:
        raise ShortDramaGateError(
            "SHORT_DRAMA_IDENTITY_ACTOR_MISMATCH",
            f"{request.unit_id} look actor {look.actor_id} != raw actor {raw.actor_id}",
        )
    if look.lineage_depth > 1 or look.parent_sha256 != raw.sha256:
        raise ShortDramaGateError(
            "SHORT_DRAMA_MULTIHOP_IDENTITY_BLOCKED",
            f"{request.unit_id} identity reference exceeds 1-hop lineage (depth={look.lineage_depth})",
        )
    if look.review_status != "approved" or not look.approved_by:
        raise ShortDramaGateError(
            "SHORT_DRAMA_UNAPPROVED_IDENTITY_BLOCKED",
            f"{request.unit_id} look {look.look_id} is not human-approved ({look.review_status})",
        )


def validate_video_block_request(request: GenerationRequest) -> None:
    """Validate identity lineage, voice-card approval, and no_music lock."""
    validate_identity_lineage(request)
    if request.unit_kind == "scene_block":
        if not request.no_music:
            raise ShortDramaGateError(
                "SHORT_DRAMA_MISSING_NO_MUSIC_CONSTRAINT",
                f"{request.unit_id} must set no_music=True to avoid conflicting AI BGM",
            )
        for vc in request.voice_cards:
            if vc.review_status != "approved" or not vc.approved_by:
                raise ShortDramaGateError(
                    "SHORT_DRAMA_UNAPPROVED_VOICE_CARD",
                    f"{request.unit_id} voice card {vc.voice_card_id} is not approved",
                )


def invalidate_downstream_on_look_change(
    clips: Sequence[TimelineClip],
    updated_look: StateLookSheet,
) -> list[TimelineClip]:
    """Mark any clip referencing an outdated hash of updated_look as stale."""
    out: list[TimelineClip] = []
    for clip in clips:
        if (
            clip.look_id == updated_look.look_id
            and clip.look_sha256 is not None
            and clip.look_sha256 != updated_look.sha256
        ):
            out.append(replace(clip, status="stale"))
        else:
            out.append(clip)
    return out


def _hue_in_range(hue_deg: float, min_deg: float, max_deg: float) -> bool:
    h = hue_deg % 360.0
    lo = min_deg % 360.0
    hi = max_deg % 360.0
    if lo <= hi:
        return lo <= h <= hi
    return h >= lo or h <= hi


def audit_color_swatch_rgb(
    unit_id: str,
    rgb_samples: Iterable[tuple[int, int, int]],
    lock: ColorSwatchLock,
) -> ColorAuditResult:
    """Measure median pigment HSV of RGB samples against a SKU ColorSwatchLock."""
    filtered: list[tuple[int, int, int]] = []
    raw_list = list(rgb_samples)
    if not raw_list:
        return ColorAuditResult(unit_id, 0.0, 0.0, 0.0, False, "empty_rgb_samples")

    for r, g, b in raw_list:
        lum = (r + g + b) / 3.0
        if 18.0 < lum < 220.0:
            filtered.append((r, g, b))
    samples = filtered if filtered else raw_list

    med_r = median(p[0] for p in samples)
    med_g = median(p[1] for p in samples)
    med_b = median(p[2] for p in samples)
    h, s, v = colorsys.rgb_to_hsv(med_r / 255.0, med_g / 255.0, med_b / 255.0)
    hue_deg = round(h * 360.0, 1)
    sat_pct = round(s * 100.0, 1)
    val_pct = round(v * 100.0, 1)

    reasons: list[str] = []
    if not _hue_in_range(hue_deg, lock.hue_min_deg, lock.hue_max_deg):
        reasons.append(f"hue_drift:{hue_deg}deg_outside_[{lock.hue_min_deg},{lock.hue_max_deg}]")
    if not (lock.sat_min_pct <= sat_pct <= lock.sat_max_pct):
        reasons.append(f"sat_drift:{sat_pct}%_outside_[{lock.sat_min_pct},{lock.sat_max_pct}]")

    return ColorAuditResult(
        unit_id=unit_id,
        hue_deg=hue_deg,
        sat_pct=sat_pct,
        val_pct=val_pct,
        passed=not reasons,
        reason=";".join(reasons),
    )


def preflight_director_plan(
    blocks: Sequence[SceneBlockPlan],
    *,
    max_scene_blocks: int = 8,
    max_total_cuts: int = 22,
    hook_window_sec: float = 4.0,
) -> PreflightReport:
    """Static director preflight before spending budget on images or video."""
    errors: list[str] = []
    warnings: list[str] = []

    if len(blocks) > max_scene_blocks:
        warnings.append(f"over_slicing_blocks:{len(blocks)}>{max_scene_blocks}")

    total_cuts = sum(b.cuts_inside for b in blocks)
    if total_cuts > max_total_cuts:
        warnings.append(f"over_slicing_cuts:{total_cuts}>{max_total_cuts}")

    has_early_hook = any(
        b.has_conflict_or_hook and b.start_sec < hook_window_sec for b in blocks
    )
    if blocks and not has_early_hook:
        warnings.append(f"weak_opening_hook:no_hook_before_{hook_window_sec}s")

    prev_by_scene: dict[str, SceneBlockPlan] = {}
    for block in blocks:
        if not block.no_music:
            errors.append(f"SHORT_DRAMA_MISSING_NO_MUSIC_CONSTRAINT:{block.block_id}")
        prev = prev_by_scene.get(block.scene_id)
        if prev is not None and not block.axis_change_motivated:
            shared = set(prev.screen_sides).intersection(block.screen_sides)
            for actor_id in sorted(shared):
                if prev.screen_sides[actor_id] != block.screen_sides[actor_id]:
                    errors.append(
                        f"SHORT_DRAMA_AXIS_FLIP_BLOCKED:{prev.block_id}->{block.block_id}:{actor_id}"
                    )
        prev_by_scene[block.scene_id] = block

    return PreflightReport(ok=not errors, errors=tuple(errors), warnings=tuple(warnings))


def validate_deliverable_timeline(
    clips: Sequence[TimelineClip],
    *,
    max_ambient_jump_db: float = 12.0,
) -> None:
    """Hard gate before assembling a deliverable short-drama export."""
    if not clips:
        raise ShortDramaGateError("SHORT_DRAMA_EMPTY_TIMELINE", "Timeline has no clips")

    audio_sources: set[str] = set()
    prev_ambient: float | None = None

    for clip in clips:
        if clip.status in ("stale", "rejected", "pending"):
            raise ShortDramaGateError(
                "SHORT_DRAMA_STALE_ASSET_IN_DELIVERABLE",
                f"Clip {clip.clip_id} has non-deliverable status={clip.status}",
            )
        if clip.audio_source != "silent":
            audio_sources.add(clip.audio_source)
        if clip.ambient_dbfs is not None:
            if prev_ambient is not None and abs(clip.ambient_dbfs - prev_ambient) > max_ambient_jump_db:
                raise ShortDramaGateError(
                    "SHORT_DRAMA_AMBIENT_FLOOR_CLIFF",
                    f"Ambient jump > {max_ambient_jump_db}dB at clip {clip.clip_id}",
                )
            prev_ambient = clip.ambient_dbfs

    if "placeholder_tts" in audio_sources:
        raise ShortDramaGateError(
            "SHORT_DRAMA_PLACEHOLDER_TTS_IN_DELIVERABLE",
            "Placeholder TTS cannot be exported in a deliverable cut",
        )
