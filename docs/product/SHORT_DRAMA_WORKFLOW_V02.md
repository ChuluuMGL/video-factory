# Short-Drama Ad Workflow v0.2 (Pre-Billing Gates & Continuity Contracts)

This document defines the reusable short-drama ad quality gates added in `video_factory.short_drama_workflow`. It keeps project configuration, human acceptance, paid model execution, and deliverable assembly strictly separated.

## Core Contracts

1. **One-Hop Identity Lineage (`RawIdentity -> StateLookSheet`)**
   - Every face-bearing keyframe or video block must bind both an immutable `RawIdentity` and a human-approved `StateLookSheet` with `lineage_depth <= 1` and `parent_sha256 == raw_identity.sha256`.
   - Multi-hop storyboard derivatives (`lineage_depth >= 2`) are rejected before upload, budget reservation, or provider submission (`SHORT_DRAMA_MULTIHOP_IDENTITY_BLOCKED`).
   - Faceless transition inserts (`unit_kind == "faceless_bridge"`, `has_face == False`) bypass face-anchor checks cleanly so pacing transitions do not multiply identity drift risk.

2. **Cascade `stale` Invalidation**
   - `invalidate_downstream_on_look_change` marks any downstream timeline clip bound to an older `look_sha256` as `stale`.
   - `validate_deliverable_timeline` rejects any `stale`, `pending`, or `rejected` clip from deliverable assembly (`SHORT_DRAMA_STALE_ASSET_IN_DELIVERABLE`).

3. **SKU HSV Color-Swatch Audit (`ColorSwatchLock`)**
   - `audit_color_swatch_rgb` computes median pigment HSV (filtering extreme shadow/highlight pixels) and validates circular hue bounds (`hue_min_deg`..`hue_max_deg`) and saturation bounds (`sat_min_pct`..`sat_max_pct`).
   - Supports review-page color strip QA and secondary color-grading verification for color-sensitive SKUs.

4. **Scene-Block Director Preflight (`preflight_director_plan`)**
   - Encourages 6–10s multi-cut `SceneBlock` execution plus faceless bridges and post-composite endings instead of over-sliced micro-shots.
   - Emits warnings for excessive block counts (`> 8`), excessive total cuts (`> 22`), or missing early opening hooks (`< 4.0s`).
   - Blocks unmotivated 180-degree screen-side flips within the same scene (`SHORT_DRAMA_AXIS_FLIP_BLOCKED`) and missing `no_music` constraints (`SHORT_DRAMA_MISSING_NO_MUSIC_CONSTRAINT`).

5. **Deliverable Audio Consistency**
   - Rejects exporting placeholder TTS (`SHORT_DRAMA_PLACEHOLDER_TTS_IN_DELIVERABLE`) and flags abrupt ambient floor jumps (`SHORT_DRAMA_AMBIENT_FLOOR_CLIFF`).
   - Requires human-approved `VoiceCard` assets for spoken `scene_block` requests.

## Verification Policy

- Unit tests live in `packages/video-factory-core/tests/test_short_drama_workflow.py` and use synthetic fixtures only (no customer assets, credentials, or external API calls).
- Per repository policy, full test execution runs in cloud CI; on operator macOS machines only static parsing and Git inspection are performed.
