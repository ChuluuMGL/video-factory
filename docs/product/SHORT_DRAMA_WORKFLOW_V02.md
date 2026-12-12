# Short-Drama Ad Workflow v0.2 (Stage-Gate Blueprint & Quality Contracts)

This document captures the end-to-end reusable commercial short-drama workflow and pre-billing/pre-delivery quality gates implemented in `video_factory.short_drama_workflow`. It keeps installation, project configuration, review identity, paid model execution, and human acceptance strictly separated.

---

## 1. Six-Gate Production Architecture

Commercial short-drama ads (45–65 seconds, vertical 9:16) fail when assembled as 30–40 fragmented single-shot AI renders (causing multi-hop face drift, wardrobe drift, voice drift, spatial teleports, and runaway retries). Workflow v0.2 replaces fragmented shot rendering with six structured gates:

| Stage | Goal | Paid Calls | Mandatory Human / Automated Gate |
|---|---|---|---|
| **Gate 0A · Script, Casting, 1-Hop Look & Voice Lock** | Approve 45–65s short-drama script, lock 1-hop `StateLookSheet` per costume/transformation state, approved `VoiceCard` anchors, and physical SKU `ColorSwatchLock` HSV bounds. | Keyframes + voice cards only | Review script hook/dialogue, 1-hop look sheets, SKU HSV swatch strip, and voice-card audition. |
| **Gate 0B · Cast & Product Scale Lineup (`EnsembleScaleSheet`)** | Place all principal cast side-by-side on the same floor plane **inside a hero scene together with the core physical SKU** (locking relative heights, shoulder widths, and palm/body-to-product scale) **strictly before storyboarding**. | 1 composite lineup reference | Human sign-off on relative cast height ratios and realistic product size; all downstream multi-actor and SKU shots bind this sheet. |
| **Gate 0C · Storyboard & Animatic Lock** | Plan 5–7 grouped 6–10s `SceneBlock`s + faceless bridges, render anchor keyframes referencing the locked look & scale sheets, and review the full storyboard strip. | Anchor keyframes only | Director preflight passes (`axis`, `spatial_zones`, `actor_pair_grouping`); human signs off story flow before unlocking video budget. |
| **Gate 1A · High-Risk Pilot** | Run the 1–2 highest-risk dialogue `SceneBlock`s first (opening conflict + multi-speaker climax) under a hard per-gate budget cap. | 1–2 video blocks | Human acceptance of acting cadence, multi-cut shot/reverse-shot framing, and zero-BGM dry dialogue before scaling out. |
| **Gate 1B · Grouped Scene-Blocks & Faceless Bridges** | Run remaining 6–10s multi-cut `SceneBlock`s grouped by dialogue partner, plus faceless product-use/transformation bridges (`has_face=False`). | Remaining blocks (single-shot) | Preflight blocks axis flips, spatial teleports, fragmented actor-pair arcs, low-res reference uploads, and unsafe quota GC. |
| **Gate 2 · Voice Unification & Emotional Music Arc** | Extract canonical vocal anchor per actor; run zero-cost local STS voice conversion on drifted lines; score with an instrumental emotional-arc track (`setup → transform → climax → outro`). | ¥0 local STS + API BGM | Speaker-embedding cosine receipt (`>= 0.82`, exempting `< 1.0s` exclamations), lip-sync edge check (`<= 50ms`), and `MusicArcPlan` check. |
| **Gate 2.5 · Cut Continuity, Scene Grade & SKU Match** | Inspect every cut boundary (`OUT[n] \| IN[n+1]`), unify scene-level white balance to one hero reference frame, and secondary-match SKU color (including endcard photo vs physical packshot). | ¥0 local post | Mandatory `cut_boundary_contact_sheet.jpg`, `scene_grade_comparison.jpg`, and `sku_color_swatch_strip.jpg` audit artifacts. |
| **Gate 3 · Package & Human Acceptance** | Export clean, single-language subtitle, and bilingual subtitle variants with bit-exact shared audio stream, broadcast loudness, and commercial bitrate. | ¥0 local encode | `validate_deliverable_package` receipt + final human sign-off. |

---

## 2. Core Enforced Contracts (`video_factory.short_drama_workflow`)

1. **One-Hop Identity Lineage (`RawIdentity -> StateLookSheet`) & Cast/Product Scale Anchor (`EnsembleScaleSheet`)**
   - Every face-bearing keyframe or video block must bind both an immutable `RawIdentity` and a human-approved `StateLookSheet` with `lineage_depth <= 1` and `parent_sha256 == raw_identity.sha256`.
   - Multi-hop storyboard derivatives (`lineage_depth >= 2`) are blocked before upload or billing (`SHORT_DRAMA_MULTIHOP_IDENTITY_BLOCKED`).
   - Faceless transition inserts (`unit_kind == "faceless_bridge"`, `has_face == False`) cleanly bypass face-anchor checks so transformation/use montages do not add identity-drift risk.
   - Immediately after individual look sheets are approved—and **strictly before storyboard/keyframe generation**—a locked `EnsembleScaleSheet` places all principal actors and the physical SKU product together in one hero scene (`validate_ensemble_scale_sheet`). Downstream multi-actor or product-interaction requests (`requires_scale_anchor=True`) require this approved sheet (`SHORT_DRAMA_SCALE_SHEET_MISSING` / `SHORT_DRAMA_UNAPPROVED_SCALE_SHEET_BLOCKED`), and `validate_scale_proportion_consistency` catches relative height inversion (`SHORT_DRAMA_CAST_HEIGHT_DRIFT_BLOCKED`) or oversized/undersized product drift (`SHORT_DRAMA_PRODUCT_SCALE_DRIFT_BLOCKED`).

2. **Cascade `stale` Invalidation**
   - `invalidate_downstream_on_look_change` marks any downstream timeline clip bound to an older `look_sha256` as `stale`.
   - `validate_deliverable_timeline` rejects `stale`, `pending`, or `rejected` clips from deliverable assembly (`SHORT_DRAMA_STALE_ASSET_IN_DELIVERABLE`).

3. **SKU HSV Color-Swatch Audit (`ColorSwatchLock`)**
   - `audit_color_swatch_rgb` measures median pigment HSV (filtering shadow/highlight extremes) against circular hue bounds (`hue_min_deg`..`hue_max_deg`) and saturation bounds (`sat_min_pct`..`sat_max_pct`).
   - Applies across all transformation shots **and** endcard composites (ensuring framed/hero photos match the physical SKU packshot when placed side-by-side).

4. **Scene-Block Director Preflight (`preflight_director_plan`)**
   - Encourages 6–10s multi-cut `SceneBlock` execution plus faceless bridges and post-composite endings instead of over-sliced micro-shots.
   - Emits warnings for excessive block counts (`> 8`), excessive total cuts (`> 22`), missing early opening hooks (`< 4.0s`), or omitted product-use/transformation montage beats (`missing_transform_or_use_montage`) when `require_transform_or_use_beat=True`.
   - Hard-blocks:
     - Unmotivated 180-degree screen-side flips (`SHORT_DRAMA_AXIS_FLIP_BLOCKED`);
     - Unmotivated same-scene spatial zone teleports (`SHORT_DRAMA_SPATIAL_TELEPORT_BLOCKED`);
     - Fragmented actor-pair dialogue arcs split across non-adjacent blocks (`SHORT_DRAMA_FRAGMENTED_ACTOR_PAIR_BLOCKED` — keep one interaction partner's praise/response/invite arc inside one cohesive `SceneBlock` rather than welding two different partners together);
     - Static human actor stills (`> 0.8s`) inserted inside live-motion sequences (`SHORT_DRAMA_STATIC_ACTOR_STILL_BLOCKED`);
     - Missing `no_music` constraints (`SHORT_DRAMA_MISSING_NO_MUSIC_CONSTRAINT`).

5. **Multi-Cut Framing Refs, HD Uploads & Safe Provider Asset GC**
   - Multi-cut `scene_block` requests (`planned_cuts >= 2`) must supply at least 2 distinct-framing references (`SHORT_DRAMA_MULTICUT_REFS_INSUFFICIENT`) so video models do not collapse shot/reverse-shot scripts into a flat single-take medium shot.
   - `validate_reference_assets` blocks uploading upscaled low-resolution thumbnails (`min_short_edge < 512`, `SHORT_DRAMA_LOW_RES_REF_UPLOAD_BLOCKED`).
   - `select_stale_provider_assets_for_gc` selects only oldest unreferenced, non-pinned external asset IDs when reclaiming shared provider quota slots (`SHORT_DRAMA_PROVIDER_QUOTA_EXHAUSTED` if insufficient), preventing accidental deletion of active reference IDs.

6. **Real-Product Anti-Jitter Compositing (`validate_product_overlay_plan`)**
   - Blocks unsmoothed 2D planar product overlays on 3D rotating handheld shots (`SHORT_DRAMA_UNSTABLE_PRODUCT_OVERLAY_BLOCKED`), which create frame-to-frame jitter and pasted-on lighting mismatches.
   - Proven standard pattern: lead with a sharp static HD packshot slow push (`static_hero_push`), cut to native smooth handheld motion (`none` or `feather_static_then_native`), and apply smoothed local text-only micro-retouching **only** on stationary held frames while preserving real finger occlusion and warm lighting.

7. **Deliverable Audio, Cross-Block Voice Unification & Emotional Music Arc**
   - Rejects placeholder TTS (`SHORT_DRAMA_PLACEHOLDER_TTS_IN_DELIVERABLE`) and abrupt ambient floor cliffs (`SHORT_DRAMA_AMBIENT_FLOOR_CLIFF`), and requires human-approved `VoiceCard` assets for spoken blocks.
   - `validate_voice_timbre_consistency` gates cross-block speaker similarity against each actor's canonical vocal anchor (`SHORT_DRAMA_VOICE_TIMBRE_DRIFT_BLOCKED`), exempts sub-second exclamations (`duration_sec < 1.0s`) from embedding false-positives, blocks cloned TTS on lip-sync shots (`SHORT_DRAMA_TTS_ON_LIP_SYNC_BLOCKED`, preferring zero-cost local STS conversion to preserve natural cadence), and enforces lip-sync edge tolerance (`SHORT_DRAMA_LIP_SYNC_DRIFT_BLOCKED`, default `<= 50ms`).
   - `validate_music_arc_plan` enforces instrumental-only scoring (`SHORT_DRAMA_VOCAL_BGM_COLLISION_BLOCKED`) with rising energy from `setup` to `climax` (`SHORT_DRAMA_FLAT_MUSIC_ARC_BLOCKED`).

8. **Cut-Boundary Contact-Sheet Continuity Gate (`validate_cut_boundary_audit`)**
   - Requires an explicit `OUT[n] | IN[n+1]` cut-boundary contact-sheet audit before final delivery (`SHORT_DRAMA_CUT_SHEET_NOT_REVIEWED`) because 1 fps video sampling misses 1-frame continuity bloopers.
   - Blocks unmotivated same-scene wardrobe jumps (`SHORT_DRAMA_WARDROBE_JUMP_AT_CUT`), 1-frame foreground shoulder/actor swaps (`SHORT_DRAMA_FOREGROUND_SWAP_AT_CUT`), and unmotivated overexposed provider flash frames leaked at a shot tail (`SHORT_DRAMA_OVEREXPOSED_FLASH_LEAK_AT_CUT`).

9. **Scene-Level Color Temperature & Grade Consistency (`validate_scene_color_consistency`)**
   - Complements SKU-level `ColorSwatchLock`: because separately generated video blocks carry independent white balance and shadow tints, `validate_scene_color_consistency` blocks abrupt warm/cool temperature jumps (`> 450K`, `SHORT_DRAMA_SCENE_COLOR_TEMP_JUMP_BLOCKED`) or tint jumps (`SHORT_DRAMA_SCENE_TINT_JUMP_BLOCKED`) within the same scene, enforcing a hero-reference scene grade pass ahead of export.

10. **Deliverable Package Parity, Loudness & Bitrate Hygiene (`validate_deliverable_package`)**
    - Enforces bit-exact `audio_sha256` and `frame_count` parity across clean / single-subtitle / bilingual-subtitle variants (`SHORT_DRAMA_AUDIO_TRACK_DIVERGENCE_BLOCKED`, `SHORT_DRAMA_FRAME_COUNT_DIVERGENCE_BLOCKED`).
    - Enforces broadcast loudness (`-14.0 ± 1.0 LUFS`, `<= -1.0 dBTP`, `SHORT_DRAMA_LOUDNESS_OUT_OF_SPEC_BLOCKED`).
    - Blocks film-grain or encoder bitrate bloat (`> 45 MB/min` for 720p vertical, `SHORT_DRAMA_DELIVERABLE_BITRATE_BLOAT_BLOCKED`) so final assets stay distribution-ready (~20–35 MB per 60s ad).

---

## 3. Operational Boundaries & Provider Strategy

- **Unattended Music Automation vs Human-Gated Web Tools**:
  - Unattended production pipelines MUST bind a pluggable, official rights-cleared music API adapter (supporting deterministic duration control and `instrumental_only` forcing) rather than browser-automating consumer web generators protected by CAPTCHA or anti-bot gates.
  - Consumer web music generators may be supported strictly as an optional human-uploaded `user_override_bgm` slot in project inputs, never as a headless worker dependency.
- **Provider Audio Leakage Rule**:
  - Even when `no_music=True` is requested, video models may occasionally leak background chords or chimes on non-dialogue bridge/reaction blocks. Non-speaking bridge and reaction clips MUST have raw provider audio muted by default and replaced with continuous scene room tone.
- **Mandatory Visual Audit Artifacts & Feishu-Safe Single-File Review Bundle (`vfctl short-drama-review`)**:
  - Every deliverable candidate produces three lightweight visual proof artifacts before human acceptance:
    1. `cut_boundary_contact_sheet.jpg` (`OUT[n] | IN[n+1]` for every cut, planned deterministically via `vfctl short-drama-review plan-cuts`);
    2. `scene_grade_comparison.jpg` (before/after white-balance & neutral RGB swatches per scene);
    3. `sku_color_swatch_strip.jpg` (HSV measurements across all SKU shots plus endcard packshot side-by-side).
  - `vfctl short-drama-review build` compiles all visual review artifacts into **one self-contained Base64 `review.html` capped at `<= 8 MB`** (safely below Feishu Drive's `12 MB` direct-preview cap, with zero relative asset links so images never break in sandbox preview), while keeping all audio/video files (`WAV`/`MP3`/`MP4`) out of HTML as native Feishu attachments.
  - Supports a standardized 3-layer **Director Storyboard (`DirectorStoryboard`)** format for Gate 4 review inside `review.html`: executive header (rhythm, locked SKU hex swatches, cast/product scale summary, pilot vs. full budget estimate), instrumental music emotional arc bar, and scene-grouped **fixed 8-field shot cards** (shot ID/timecode, individual Base64 keyframe, framing & camera axis, motion/performance, cast & SKU scale anchor, dialogue & voice card, SFX/BGM beat, transition & anti-blooper redline) with pilot-shot badges and return-by-shot-ID instructions.
- **Feishu Base 3-Table Workbench, Per-Project Task Isolation, 6-Gate State Machine & Pluggable LLM/BGM Contracts (`vfctl short-drama-feishu`)**:
  - `vfctl short-drama-feishu schema` exports the 3-table Feishu Bitable schema (`品牌与SKU资产表`, `演员与声卡库表`, plus an isolated per-project task table such as `短剧生产任务表`) using Feishu native **Auto Number (`type=1005`)** for `任务编号` (with customizable `--project-prefix`), **Single-Link (`type=18`)** for `SKU编号` pointing to `品牌与SKU资产表`, per-task **`创意Brief`** input, **`脚本模型`** (`DeepSeek` / `Gemini`), and plain-Chinese 6-gate single-select options (`第 1 关：定剧本` … `第 6 关：看体检图 & 签收成片` → `已签收成片`). Distinct commercial projects MUST use separate task tables to prevent cross-project misoperation.
  - `vfctl short-drama-feishu plan-script` / `render-script` (`video_factory.short_drama_script`) executes brief-driven Gate 1 script generation via pluggable **DeepSeek** (`deepseek-chat` / `deepseek-reasoner`) or **Gemini** (`gemini-2.5-pro` / `gemini-2.5-flash`) adapters, combining Table 1 SKU facts, the task's unique `创意Brief` (avoiding cookie-cutter templates), optional Gate 1 rejection feedback, and the 5 non-negotiable film & compliance guardrails under durable `script_intent.json` / `script_receipt.json` idempotency.
  - `vfctl short-drama-feishu transition` enforces reviewer `open_id` authorization, revision locks, non-empty rejection feedback, Gate 3 scale-lineup lock before storyboarding, explicit billing authorization + pilot-before-batch approval at Gate 5, visual audit verification at Gate 6, and automatic downstream `stale` cascade invalidation on upstream revisions, returning an idempotent Feishu Base writeback patch.
  - `vfctl short-drama-feishu plan-bgm` validates unattended rights-cleared instrumental BGM API plans (rejecting web-scraping/CAPTCHA flows and vocal collisions) or resolves a zero-billing `user_override_bgm` local audio file.

---

## 4. Verification Policy

- Unit tests live in `packages/video-factory-core/tests/test_short_drama_workflow.py`, `test_short_drama_review_bundle.py`, and `test_short_drama_feishu.py`, using purely synthetic fixtures (no customer media, brand/actor names, credentials, or external API calls).
- Per repository policy, full test execution runs in cloud CI (`.github/workflows/local-kernel.yml`); on operator macOS machines only static parsing and Git inspection are performed.

---

## 5. Field-Verified Cinema Staging, Pacing & STS Audio SOP

Field validation on real commercial short-drama runs established seven mandatory craft rules that must be applied across Gate 3–6:

1. **Scale Lineup Is a Physical Ruler, Never a Staging Template**:
   - The Gate 3 `EnsembleScaleSheet` locks relative cast heights, matte film skin texture, wardrobe, and real physical SKU proportions, but Gate 4 storyboard frames MUST NEVER reuse its side-by-side posed composition.
   - Break all flat front-facing symmetry via foreground/background depth (e.g. doorway or sofa-back framing), sit-vs-stand height contrast, over-the-shoulder reverse angles, and dynamic walk-out exits.
2. **Anti-Ad Product Reveal & Macro Insert Quota (`>= 35–50%`)**:
   - Ban TV-shopping "host holding box toward lens" framing. Reveal physical SKUs naturally inside the scene (e.g. casual tabletop still-life beside the product form, natural lifestyle macro inserts, or tactile fingertip verification).
   - At least 35–50% of a 30–40s vertical short-drama shot list should be tactile macro inserts, visual-clue details, and reaction shots so the film tells its story visually rather than via flat talking-head exposition.
3. **Full-Face Framing Rule for Speaking Close-Ups**:
   - Tight eye-only extreme close-ups (ECU) are reserved for silent suspense beats. Any vertical `9:16` close-up carrying on-camera spoken dialogue MUST frame head-to-collarbone cleanly inside the viewport without cropping the chin or cheeks.
4. **Speaking-Rate Budget & Faceless Macro Tempo Recovery**:
   - Keep natural Chinese conversational dialogue at `<= 4.5–5.0 chars/sec` per video block to prevent rushed "disclaimer-style" delivery.
   - If a purely faceless hand/product macro block runs fast, synchronize video (`setpts`) and pitch-preserved audio (`atempo`, e.g. `0.85–0.90x`) in post-production for natural conversational cadence plus subtle slow-motion product polish.
5. **Zero-TTS Speech-to-Speech (STS) Cross-Block Voice Unification**:
   - Never overwrite on-camera live-action dialogue with pure text-to-speech (TTS), which breaks syllable-level lip sync, breathing cadence, and acting micro-expressions.
   - When video providers do not support cross-block reference-audio locking, select each actor's best native spoken clip as the canonical vocal reference, run source separation (`demucs --two-stems=vocals`) on any clip containing active real Foley (e.g. pouring water) to preserve the untouched Foley stem, convert drifted vocal stems with zero-shot STS (`Seed-VC` with `length_adjust=1.0`, or an official STS API), and splice with 20 ms crossfades plus RMS level matching.
6. **Subtitle & Compliance Compositing Hygiene**:
   - Never ask video models to render burned-in Chinese subtitles (`no subtitles or text overlays`). Composite crisp vector/RGBA Chinese subtitles above the bottom 14% platform safe zone during final assembly, and place required statutory disclaimers + AI-generation notices cleanly inside the bottom safe zone.
   - Always deliver paired final masters: (a) subtitled + rights-cleared BGM + compliance master, and (b) clean textless master for downstream editing or mix-cuts.
7. **Rights-Cleared Acoustic BGM & Sidechain Ducking**:
   - Never ship synthetic tone/MIDI beds under photorealistic film footage. Use an official rights-cleared instrumental music API for unattended batch production, or the human-uploaded `user_override_bgm` slot for bespoke tracks; mix via dialogue-triggered `sidechaincompress` ducking and normalize final deliverables to `-14.0 LUFS / -1.5 dBTP`.

