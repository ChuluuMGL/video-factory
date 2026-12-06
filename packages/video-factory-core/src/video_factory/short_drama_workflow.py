"""Short-drama ad workflow v0.2 contracts and pre-billing quality gates.

Pure standard-library guards intended to sit ahead of paid image/video
submission and final deliverable assembly:

1. One-hop actor identity lineage lock (RawIdentity -> StateLookSheet).
2. Cascade stale invalidation when an upstream look sheet changes.
3. SKU HSV color-swatch drift audit (circular hue + saturation bounds).
4. Director Scene-Block + FacelessInsertBridge static preflight (slicing cap,
   opening hook window, 180-degree axis consistency, transformation montage
   check, and no_music lock).
5. Multi-cut distinct-framing reference guard, HD reference resolution guard,
   and safe external provider asset GC selection.
6. Real-product 3D-motion compositing guard (blocks unsmoothed 2D planar
   overlays on rotating handheld product shots).
7. Deliverable audio & cross-block voice timbre consistency gate (blocks
   placeholder TTS, ambient floor cliffs, cross-block timbre drift, and
   lip-sync timing offsets).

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
class EnsembleScaleSheet:
    """Locked cast-lineup + physical SKU scale reference inside a hero scene.

    Produced immediately after individual look sheets and strictly before
    storyboard/keyframe generation so relative actor heights and product-to-body
    proportions stay consistent across all downstream multi-person and SKU shots.
    """

    sheet_id: str
    sha256: str
    scene_backdrop_id: str
    actor_heights_cm: Mapping[str, float] = field(default_factory=dict)
    product_dimensions_cm: Mapping[str, tuple[float, float, float]] = field(default_factory=dict)
    includes_cast_lineup: bool = True
    includes_product_in_scene: bool = True
    review_status: str = "pending"
    approved_by: str | None = None


@dataclass(frozen=True)
class GenerationRequest:
    unit_id: str
    unit_kind: str  # "keyframe" | "scene_block" | "faceless_bridge" | "post_ending"
    has_face: bool
    identity_look: StateLookSheet | None = None
    raw_identity: RawIdentity | None = None
    no_music: bool = True
    voice_cards: tuple[VoiceCard, ...] = ()
    planned_cuts: int = 1
    distinct_framing_refs: int = 1
    ensemble_scale_sheet: EnsembleScaleSheet | None = None
    requires_scale_anchor: bool = False


@dataclass(frozen=True)
class ReferenceAsset:
    asset_id: str
    width: int
    height: int
    sha256: str
    pinned: bool = False
    created_order: int = 0


@dataclass(frozen=True)
class ProductOverlayPlan:
    clip_id: str
    subject_motion: str  # "static" | "3d_hand_rotation"
    overlay_mode: str  # "none" | "static_hero_push" | "planar_2d_tracking" | "feather_static_then_native"
    has_preceding_static_hero: bool = False
    trajectory_smoothed: bool = False
    lighting_matched: bool = False


@dataclass(frozen=True)
class SpokenLineAudit:
    line_id: str
    actor_id: str
    block_id: str
    timbre_similarity: float
    lip_sync_required: bool = True
    timing_offset_ms: float = 0.0
    unified_pass_applied: bool = False
    duration_sec: float = 1.5
    voice_method: str = "native"  # "native" | "sts" | "tts_cloned"


@dataclass(frozen=True)
class MusicArcSegment:
    stage: str  # "setup" | "transform" | "climax" | "outro"
    start_sec: float
    end_sec: float
    energy_level: int  # 1 (low/minimal) .. 5 (peak groove)


@dataclass(frozen=True)
class MusicArcPlan:
    track_id: str
    instrumental_only: bool
    segments: tuple[MusicArcSegment, ...]


@dataclass(frozen=True)
class CutBoundaryPair:
    cut_index: int
    prev_shot_id: str
    next_shot_id: str
    same_scene: bool
    prev_wardrobe_tag: str | None = None
    next_wardrobe_tag: str | None = None
    prev_foreground_actor: str | None = None
    next_foreground_actor: str | None = None
    prev_out_luma_pct: float = 50.0
    intentional_flash_cut: bool = False
    wardrobe_change_motivated: bool = False
    foreground_swap_motivated: bool = False
    contact_sheet_reviewed: bool = True


@dataclass(frozen=True)
class ShotColorProfile:
    shot_id: str
    scene_id: str
    color_temp_kelvin: float
    tint_shift: float = 0.0
    grade_matched: bool = False


@dataclass(frozen=True)
class DeliverableVariant:
    variant_name: str  # e.g. "clean" | "en_sub" | "bilingual_sub"
    duration_sec: float
    file_size_mb: float
    audio_sha256: str
    integrated_lufs: float
    true_peak_dbtp: float
    frame_count: int
    width: int = 720
    height: int = 1280
    fps: int = 24


@dataclass(frozen=True)
class SceneBlockPlan:
    block_id: str
    scene_id: str
    start_sec: float
    end_sec: float
    cuts_inside: int
    has_conflict_or_hook: bool = False
    is_transform_or_use_beat: bool = False
    screen_sides: Mapping[str, str] = field(default_factory=dict)  # actor_id -> "left" | "right"
    axis_change_motivated: bool = False
    actor_zones: Mapping[str, str] = field(default_factory=dict)  # actor_id -> zone e.g. "bar" | "beside_lead"
    zone_transition_motivated: bool = False
    is_static_actor_still: bool = False
    is_freeze_frame_ending: bool = False
    dialogue_partner_id: str | None = None
    reentry_motivated: bool = False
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


def validate_ensemble_scale_sheet(
    sheet: EnsembleScaleSheet | None,
    *,
    required_actor_ids: Iterable[str] = (),
    required_sku_ids: Iterable[str] = (),
) -> None:
    """Enforce a human-approved cast + product scale lineup sheet before storyboarding."""
    if sheet is None:
        raise ShortDramaGateError(
            "SHORT_DRAMA_SCALE_SHEET_MISSING",
            "Multi-actor or SKU-interaction work requires a locked EnsembleScaleSheet",
        )
    if sheet.review_status != "approved" or not sheet.approved_by:
        raise ShortDramaGateError(
            "SHORT_DRAMA_UNAPPROVED_SCALE_SHEET_BLOCKED",
            f"Scale sheet {sheet.sheet_id} is not human-approved ({sheet.review_status})",
        )
    if not sheet.includes_cast_lineup or not sheet.includes_product_in_scene:
        raise ShortDramaGateError(
            "SHORT_DRAMA_INCOMPLETE_SCALE_SHEET_BLOCKED",
            f"Scale sheet {sheet.sheet_id} must place both principal cast lineup and core SKU in scene",
        )
    for actor_id in required_actor_ids:
        h = sheet.actor_heights_cm.get(actor_id)
        if h is None or h <= 0:
            raise ShortDramaGateError(
                "SHORT_DRAMA_SCALE_SHEET_ACTOR_MISSING",
                f"Scale sheet {sheet.sheet_id} is missing valid height_cm for actor {actor_id}",
            )
    for sku_id in required_sku_ids:
        dims = sheet.product_dimensions_cm.get(sku_id)
        if dims is None or len(dims) != 3 or any(d <= 0 for d in dims):
            raise ShortDramaGateError(
                "SHORT_DRAMA_SCALE_SHEET_SKU_MISSING",
                f"Scale sheet {sheet.sheet_id} is missing valid (w, h, d) cm dimensions for SKU {sku_id}",
            )


def validate_scale_proportion_consistency(
    sheet: EnsembleScaleSheet,
    *,
    observed_actor_height_ratios: Mapping[tuple[str, str], float] = (),
    observed_product_to_actor_ratios: Mapping[tuple[str, str], float] = (),
    max_relative_error: float = 0.15,
) -> None:
    """Verify downstream shot actor height ratios and product proportions stay within tolerance."""
    validate_ensemble_scale_sheet(sheet)
    for (actor_a, actor_b), observed in dict(observed_actor_height_ratios).items():
        ha = sheet.actor_heights_cm.get(actor_a)
        hb = sheet.actor_heights_cm.get(actor_b)
        if ha is None or hb is None or hb <= 0:
            raise ShortDramaGateError(
                "SHORT_DRAMA_SCALE_SHEET_ACTOR_MISSING",
                f"Cannot verify ratio ({actor_a}/{actor_b}): missing from {sheet.sheet_id}",
            )
        expected = ha / hb
        if abs(observed - expected) / expected > max_relative_error:
            raise ShortDramaGateError(
                "SHORT_DRAMA_CAST_HEIGHT_DRIFT_BLOCKED",
                f"Observed height ratio {actor_a}/{actor_b}={observed:.3f} drifts from "
                f"locked {expected:.3f} (> {max_relative_error:.0%})",
            )
    for (sku_id, actor_id), observed in dict(observed_product_to_actor_ratios).items():
        dims = sheet.product_dimensions_cm.get(sku_id)
        ha = sheet.actor_heights_cm.get(actor_id)
        if dims is None or ha is None or ha <= 0:
            raise ShortDramaGateError(
                "SHORT_DRAMA_SCALE_SHEET_SKU_MISSING",
                f"Cannot verify SKU ratio ({sku_id}/{actor_id}): missing from {sheet.sheet_id}",
            )
        expected = dims[1] / ha
        if abs(observed - expected) / expected > max_relative_error:
            raise ShortDramaGateError(
                "SHORT_DRAMA_PRODUCT_SCALE_DRIFT_BLOCKED",
                f"Observed product/actor ratio {sku_id}/{actor_id}={observed:.4f} drifts from "
                f"locked {expected:.4f} (> {max_relative_error:.0%})",
            )


def validate_video_block_request(request: GenerationRequest) -> None:
    """Validate identity lineage, scale anchor, multi-cut refs, voice cards, and no_music lock."""
    validate_identity_lineage(request)
    if request.requires_scale_anchor:
        validate_ensemble_scale_sheet(request.ensemble_scale_sheet)
    if request.unit_kind == "scene_block":
        if not request.no_music:
            raise ShortDramaGateError(
                "SHORT_DRAMA_MISSING_NO_MUSIC_CONSTRAINT",
                f"{request.unit_id} must set no_music=True to avoid conflicting AI BGM",
            )
        if request.planned_cuts >= 2 and request.distinct_framing_refs < 2:
            raise ShortDramaGateError(
                "SHORT_DRAMA_MULTICUT_REFS_INSUFFICIENT",
                f"{request.unit_id} plans {request.planned_cuts} cuts but provides only "
                f"{request.distinct_framing_refs} distinct-framing reference(s)",
            )
        for vc in request.voice_cards:
            if vc.review_status != "approved" or not vc.approved_by:
                raise ShortDramaGateError(
                    "SHORT_DRAMA_UNAPPROVED_VOICE_CARD",
                    f"{request.unit_id} voice card {vc.voice_card_id} is not approved",
                )


def validate_reference_assets(
    assets: Sequence[ReferenceAsset],
    *,
    min_short_edge: int = 512,
) -> None:
    """Block uploading upscaled low-resolution thumbnails as provider references."""
    for asset in assets:
        short_edge = min(asset.width, asset.height)
        if short_edge < min_short_edge:
            raise ShortDramaGateError(
                "SHORT_DRAMA_LOW_RES_REF_UPLOAD_BLOCKED",
                f"Reference asset {asset.asset_id} ({asset.width}x{asset.height}) "
                f"is below min_short_edge={min_short_edge}",
            )


def select_stale_provider_assets_for_gc(
    assets: Sequence[ReferenceAsset],
    active_asset_ids: Iterable[str],
    slots_needed: int,
) -> list[str]:
    """Select oldest unreferenced, non-pinned provider assets to reclaim quota slots."""
    if slots_needed <= 0:
        return []
    active = set(active_asset_ids)
    candidates = [
        asset for asset in assets
        if asset.asset_id not in active and not asset.pinned
    ]
    candidates.sort(key=lambda item: (item.created_order, item.asset_id))
    if len(candidates) < slots_needed:
        raise ShortDramaGateError(
            "SHORT_DRAMA_PROVIDER_QUOTA_EXHAUSTED",
            f"Need {slots_needed} free slot(s) but only {len(candidates)} unreferenced asset(s) can be reclaimed",
        )
    return [item.asset_id for item in candidates[:slots_needed]]


def validate_product_overlay_plan(plan: ProductOverlayPlan) -> None:
    """Block unsmoothed 2D planar product overlays on 3D rotating handheld shots."""
    if (
        plan.subject_motion == "3d_hand_rotation"
        and plan.overlay_mode == "planar_2d_tracking"
        and not (plan.trajectory_smoothed and plan.lighting_matched)
    ):
        raise ShortDramaGateError(
            "SHORT_DRAMA_UNSTABLE_PRODUCT_OVERLAY_BLOCKED",
            f"Clip {plan.clip_id} applies raw 2D planar tracking onto 3D rotating motion; "
            "use a preceding static real-product hero push plus native motion instead",
        )


def validate_voice_timbre_consistency(
    lines: Sequence[SpokenLineAudit],
    *,
    min_similarity: float = 0.82,
    max_lip_sync_offset_ms: float = 50.0,
    min_duration_for_timbre_gate_sec: float = 1.0,
    allow_tts_on_lip_sync: bool = False,
) -> None:
    """Gate cross-block speaker timbre consistency and lip-sync timing alignment.

    Sub-second exclamations (duration_sec < min_duration_for_timbre_gate_sec) are
    exempted from hard speaker-embedding cosine rejection because short utterances
    carry high embedding variance even on canonical anchor clips.
    """
    for line in lines:
        if line.lip_sync_required and line.voice_method == "tts_cloned" and not allow_tts_on_lip_sync:
            raise ShortDramaGateError(
                "SHORT_DRAMA_TTS_ON_LIP_SYNC_BLOCKED",
                f"Line {line.line_id} uses cloned TTS on a lip-sync shot; use STS conversion to preserve cadence",
            )
        if line.duration_sec >= min_duration_for_timbre_gate_sec and line.timbre_similarity < min_similarity:
            raise ShortDramaGateError(
                "SHORT_DRAMA_VOICE_TIMBRE_DRIFT_BLOCKED",
                f"Line {line.line_id} ({line.actor_id} in {line.block_id}) similarity "
                f"{line.timbre_similarity:.2f} < {min_similarity:.2f}; run VO re-dub or STS unification",
            )
        if line.lip_sync_required and abs(line.timing_offset_ms) > max_lip_sync_offset_ms:
            raise ShortDramaGateError(
                "SHORT_DRAMA_LIP_SYNC_DRIFT_BLOCKED",
                f"Line {line.line_id} timing offset {line.timing_offset_ms:.1f}ms exceeds "
                f"{max_lip_sync_offset_ms:.1f}ms lip-sync tolerance",
            )


def validate_music_arc_plan(plan: MusicArcPlan) -> None:
    """Ensure commercial BGM is instrumental and follows an emotional energy arc."""
    if not plan.instrumental_only:
        raise ShortDramaGateError(
            "SHORT_DRAMA_VOCAL_BGM_COLLISION_BLOCKED",
            f"Track {plan.track_id} contains vocals that collide with spoken dialogue",
        )
    by_stage = {seg.stage: seg for seg in plan.segments}
    setup = by_stage.get("setup")
    climax = by_stage.get("climax")
    if setup is None or climax is None:
        raise ShortDramaGateError(
            "SHORT_DRAMA_INCOMPLETE_MUSIC_ARC_BLOCKED",
            f"Track {plan.track_id} must define at least setup and climax segments",
        )
    if climax.energy_level <= setup.energy_level:
        raise ShortDramaGateError(
            "SHORT_DRAMA_FLAT_MUSIC_ARC_BLOCKED",
            f"Track {plan.track_id} has flat or inverted energy (setup={setup.energy_level}, climax={climax.energy_level})",
        )


def validate_cut_boundary_audit(
    pairs: Sequence[CutBoundaryPair],
    *,
    max_out_luma_pct: float = 88.0,
    require_contact_sheet_review: bool = True,
) -> None:
    """Gate every adjacent cut boundary OUT[n] | IN[n+1] before final export."""
    for pair in pairs:
        if require_contact_sheet_review and not pair.contact_sheet_reviewed:
            raise ShortDramaGateError(
                "SHORT_DRAMA_CUT_SHEET_NOT_REVIEWED",
                f"Cut #{pair.cut_index} ({pair.prev_shot_id}->{pair.next_shot_id}) "
                "lacks OUT|IN contact-sheet sign-off",
            )
        if (
            pair.same_scene
            and pair.prev_wardrobe_tag is not None
            and pair.next_wardrobe_tag is not None
            and pair.prev_wardrobe_tag != pair.next_wardrobe_tag
            and not pair.wardrobe_change_motivated
        ):
            raise ShortDramaGateError(
                "SHORT_DRAMA_WARDROBE_JUMP_AT_CUT",
                f"Cut #{pair.cut_index} ({pair.prev_shot_id}->{pair.next_shot_id}) "
                f"jumps wardrobe {pair.prev_wardrobe_tag}->{pair.next_wardrobe_tag} within same scene",
            )
        if (
            pair.same_scene
            and pair.prev_foreground_actor is not None
            and pair.next_foreground_actor is not None
            and pair.prev_foreground_actor != pair.next_foreground_actor
            and not pair.foreground_swap_motivated
        ):
            raise ShortDramaGateError(
                "SHORT_DRAMA_FOREGROUND_SWAP_AT_CUT",
                f"Cut #{pair.cut_index} ({pair.prev_shot_id}->{pair.next_shot_id}) "
                f"swaps foreground actor {pair.prev_foreground_actor}->{pair.next_foreground_actor}",
            )
        if pair.prev_out_luma_pct > max_out_luma_pct and not pair.intentional_flash_cut:
            raise ShortDramaGateError(
                "SHORT_DRAMA_OVEREXPOSED_FLASH_LEAK_AT_CUT",
                f"Cut #{pair.cut_index} ({pair.prev_shot_id}->{pair.next_shot_id}) "
                f"OUT frame luma {pair.prev_out_luma_pct:.1f}% leaks an unmotivated provider flash",
            )


def validate_scene_color_consistency(
    shots: Sequence[ShotColorProfile],
    *,
    max_kelvin_delta: float = 450.0,
    max_tint_delta: float = 12.0,
) -> None:
    """Gate scene-level white-balance consistency across separately generated shots."""
    prev_by_scene: dict[str, ShotColorProfile] = {}
    for shot in shots:
        prev = prev_by_scene.get(shot.scene_id)
        if prev is not None:
            k_delta = abs(shot.color_temp_kelvin - prev.color_temp_kelvin)
            if k_delta > max_kelvin_delta:
                raise ShortDramaGateError(
                    "SHORT_DRAMA_SCENE_COLOR_TEMP_JUMP_BLOCKED",
                    f"Scene {shot.scene_id} color temp jumps {k_delta:.0f}K "
                    f"({prev.shot_id}->{shot.shot_id}) > {max_kelvin_delta:.0f}K; run scene grade pass",
                )
            t_delta = abs(shot.tint_shift - prev.tint_shift)
            if t_delta > max_tint_delta:
                raise ShortDramaGateError(
                    "SHORT_DRAMA_SCENE_TINT_JUMP_BLOCKED",
                    f"Scene {shot.scene_id} tint jumps {t_delta:.1f} "
                    f"({prev.shot_id}->{shot.shot_id}) > {max_tint_delta:.1f}",
                )
        prev_by_scene[shot.scene_id] = shot


def validate_deliverable_package(
    variants: Sequence[DeliverableVariant],
    *,
    target_lufs: float = -14.0,
    lufs_tolerance: float = 1.0,
    max_true_peak_dbtp: float = -1.0,
    max_mb_per_minute: float = 45.0,
) -> None:
    """Gate final multi-variant deliverable exports for audio parity, loudness, and bitrate hygiene."""
    if not variants:
        raise ShortDramaGateError("SHORT_DRAMA_EMPTY_DELIVERABLE_PACKAGE", "No deliverable variants supplied")

    ref = variants[0]
    for variant in variants:
        if variant.audio_sha256 != ref.audio_sha256:
            raise ShortDramaGateError(
                "SHORT_DRAMA_AUDIO_TRACK_DIVERGENCE_BLOCKED",
                f"Variant {variant.variant_name} audio hash diverges from {ref.variant_name}",
            )
        if variant.frame_count != ref.frame_count:
            raise ShortDramaGateError(
                "SHORT_DRAMA_FRAME_COUNT_DIVERGENCE_BLOCKED",
                f"Variant {variant.variant_name} frame_count={variant.frame_count} != {ref.frame_count}",
            )
        if abs(variant.integrated_lufs - target_lufs) > lufs_tolerance or variant.true_peak_dbtp > max_true_peak_dbtp:
            raise ShortDramaGateError(
                "SHORT_DRAMA_LOUDNESS_OUT_OF_SPEC_BLOCKED",
                f"Variant {variant.variant_name} loudness {variant.integrated_lufs:.2f} LUFS / "
                f"{variant.true_peak_dbtp:.2f} dBTP violates target {target_lufs}±{lufs_tolerance} LUFS, "
                f"<= {max_true_peak_dbtp} dBTP",
            )
        if variant.duration_sec > 0:
            mb_per_min = variant.file_size_mb / (variant.duration_sec / 60.0)
            if mb_per_min > max_mb_per_minute:
                raise ShortDramaGateError(
                    "SHORT_DRAMA_DELIVERABLE_BITRATE_BLOAT_BLOCKED",
                    f"Variant {variant.variant_name} size {variant.file_size_mb:.1f} MB "
                    f"({mb_per_min:.1f} MB/min > {max_mb_per_minute:.1f} MB/min); re-encode at commercial bitrate",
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
    require_transform_or_use_beat: bool = False,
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

    if require_transform_or_use_beat and blocks and not any(
        b.is_transform_or_use_beat for b in blocks
    ):
        warnings.append("missing_transform_or_use_montage")

    prev_by_scene: dict[str, SceneBlockPlan] = {}
    closed_partners_by_scene: dict[str, set[str]] = {}
    last_partner_by_scene: dict[str, str | None] = {}
    for block in blocks:
        if not block.no_music:
            errors.append(f"SHORT_DRAMA_MISSING_NO_MUSIC_CONSTRAINT:{block.block_id}")
        duration = block.end_sec - block.start_sec
        if block.is_static_actor_still and not block.is_freeze_frame_ending and duration > 0.8:
            errors.append(f"SHORT_DRAMA_STATIC_ACTOR_STILL_BLOCKED:{block.block_id}")
        if block.dialogue_partner_id is not None:
            closed = closed_partners_by_scene.setdefault(block.scene_id, set())
            last_partner = last_partner_by_scene.get(block.scene_id)
            if (
                block.dialogue_partner_id in closed
                and last_partner != block.dialogue_partner_id
                and not block.reentry_motivated
            ):
                errors.append(
                    f"SHORT_DRAMA_FRAGMENTED_ACTOR_PAIR_BLOCKED:{block.block_id}:{block.dialogue_partner_id}"
                )
            if last_partner is not None and last_partner != block.dialogue_partner_id:
                closed.add(last_partner)
            last_partner_by_scene[block.scene_id] = block.dialogue_partner_id
        prev = prev_by_scene.get(block.scene_id)
        if prev is not None:
            if not block.axis_change_motivated:
                shared = set(prev.screen_sides).intersection(block.screen_sides)
                for actor_id in sorted(shared):
                    if prev.screen_sides[actor_id] != block.screen_sides[actor_id]:
                        errors.append(
                            f"SHORT_DRAMA_AXIS_FLIP_BLOCKED:{prev.block_id}->{block.block_id}:{actor_id}"
                        )
            if not block.zone_transition_motivated:
                shared_zones = set(prev.actor_zones).intersection(block.actor_zones)
                for actor_id in sorted(shared_zones):
                    if prev.actor_zones[actor_id] != block.actor_zones[actor_id]:
                        errors.append(
                            f"SHORT_DRAMA_SPATIAL_TELEPORT_BLOCKED:{prev.block_id}->{block.block_id}:{actor_id}"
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
