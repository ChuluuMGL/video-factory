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
   - Emits warnings for excessive block counts (`> 8`), excessive total cuts (`> 22`), missing early opening hooks (`< 4.0s`), or omitted product-use/transformation montage beats (`missing_transform_or_use_montage`) when `require_transform_or_use_beat=True`.
   - Blocks unmotivated 180-degree screen-side flips (`SHORT_DRAMA_AXIS_FLIP_BLOCKED`), unmotivated same-scene spatial zone teleports (`SHORT_DRAMA_SPATIAL_TELEPORT_BLOCKED`), fragmented actor-pair dialogue arcs split across non-adjacent blocks (`SHORT_DRAMA_FRAGMENTED_ACTOR_PAIR_BLOCKED` — keep one interaction partner's praise/response/invite progression inside one cohesive `SceneBlock`), static human actor stills (`> 0.8s`) inserted inside live-motion cuts (`SHORT_DRAMA_STATIC_ACTOR_STILL_BLOCKED`), and missing `no_music` constraints (`SHORT_DRAMA_MISSING_NO_MUSIC_CONSTRAINT`).

5. **Multi-Cut Reference Framing, HD Uploads & Provider Asset Quota GC**
   - Multi-cut `scene_block` requests (`planned_cuts >= 2`) must supply at least 2 distinct-framing references (`SHORT_DRAMA_MULTICUT_REFS_INSUFFICIENT`) so video models do not collapse shot/reverse-shot scripts into a flat single-take medium shot.
   - `validate_reference_assets` blocks uploading upscaled low-resolution thumbnails (`min_short_edge < 512`, `SHORT_DRAMA_LOW_RES_REF_UPLOAD_BLOCKED`).
   - `select_stale_provider_assets_for_gc` selects only oldest unreferenced, non-pinned external asset IDs when reclaiming shared provider quota slots, preventing accidental deletion of active/shared reference IDs (`SHORT_DRAMA_PROVIDER_QUOTA_EXHAUSTED` if insufficient).

6. **Real-Product Anti-Jitter Compositing (`validate_product_overlay_plan`)**
   - Rejects raw unsmoothed 2D planar product overlays on 3D rotating handheld shots (`SHORT_DRAMA_UNSTABLE_PRODUCT_OVERLAY_BLOCKED`), which produce frame-to-frame jitter and pasted-on lighting mismatches.
   - Standard pattern: pair a clean static real-packshot hero push (`static_hero_push`) ahead of native smooth hand-pickup footage (`none` or `feather_static_then_native`), and match ambient warm lighting, contact shadow softness, and film grain on static endcards.

7. **Deliverable Audio, Cross-Block Voice Timbre & Emotional Music Arc**
   - Rejects exporting placeholder TTS (`SHORT_DRAMA_PLACEHOLDER_TTS_IN_DELIVERABLE`) and flags abrupt ambient floor jumps (`SHORT_DRAMA_AMBIENT_FLOOR_CLIFF`).
   - Requires human-approved `VoiceCard` assets for spoken `scene_block` requests.
   - `validate_voice_timbre_consistency` gates cross-block speaker similarity against each actor's canonical vocal anchor (`SHORT_DRAMA_VOICE_TIMBRE_DRIFT_BLOCKED`), exempts sub-second exclamations (`duration_sec < 1.0s`) from embedding false-positives, blocks cloned TTS on lip-sync shots (`SHORT_DRAMA_TTS_ON_LIP_SYNC_BLOCKED`, preferring zero-inference local STS conversion to preserve natural cadence), and enforces lip-sync timing tolerance (`SHORT_DRAMA_LIP_SYNC_DRIFT_BLOCKED`).
   - `validate_music_arc_plan` enforces instrumental-only scoring (`SHORT_DRAMA_VOCAL_BGM_COLLISION_BLOCKED`) with a rising emotional arc from `setup` to `climax` (`SHORT_DRAMA_FLAT_MUSIC_ARC_BLOCKED`).

8. **Cut-Boundary Contact-Sheet Continuity Gate (`validate_cut_boundary_audit`)**
   - Requires an explicit `OUT[n] | IN[n+1]` cut-boundary contact-sheet audit before final delivery (`SHORT_DRAMA_CUT_SHEET_NOT_REVIEWED`) because 1 fps video sampling easily misses 1-frame continuity bloopers.
   - Blocks unmotivated same-scene wardrobe jumps (`SHORT_DRAMA_WARDROBE_JUMP_AT_CUT`), 1-frame foreground shoulder/actor swaps caused by splitting a continuous multi-character block (`SHORT_DRAMA_FOREGROUND_SWAP_AT_CUT`), and unmotivated overexposed provider flash frames leaked at a shot tail (`SHORT_DRAMA_OVEREXPOSED_FLASH_LEAK_AT_CUT`).

9. **Scene-Level Color Temperature & Grade Consistency (`validate_scene_color_consistency`)**
   - Complements SKU-level `ColorSwatchLock`: because separately generated video blocks carry independent white-balance and shadow tints, `validate_scene_color_consistency` rejects abrupt warm/cool temperature jumps (`> 450K`, `SHORT_DRAMA_SCENE_COLOR_TEMP_JUMP_BLOCKED`) or tint jumps (`SHORT_DRAMA_SCENE_TINT_JUMP_BLOCKED`) between shots in the same scene, enforcing a unified hero-reference scene grade pass before final export.

## Verification Policy

- Unit tests live in `packages/video-factory-core/tests/test_short_drama_workflow.py` and use synthetic fixtures only (no customer assets, credentials, or external API calls).
- Per repository policy, full test execution runs in cloud CI; on operator macOS machines only static parsing and Git inspection are performed.
