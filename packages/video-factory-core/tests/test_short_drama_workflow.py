"""Synthetic-fixture unit tests for short-drama workflow v0.2 quality gates.

Uses purely synthetic fixtures (no customer media, credentials, or external I/O).
Designed to execute in cloud CI under unittest or pytest.
"""
from __future__ import annotations

import unittest

from video_factory.short_drama_workflow import (
    ColorSwatchLock,
    CutBoundaryPair,
    DeliverableVariant,
    EnsembleScaleSheet,
    GenerationRequest,
    MusicArcPlan,
    MusicArcSegment,
    ProductOverlayPlan,
    RawIdentity,
    ReferenceAsset,
    SceneBlockPlan,
    ShortDramaGateError,
    ShotColorProfile,
    SpokenLineAudit,
    StateLookSheet,
    TimelineClip,
    VoiceCard,
    audit_color_swatch_rgb,
    invalidate_downstream_on_look_change,
    preflight_director_plan,
    select_stale_provider_assets_for_gc,
    validate_cut_boundary_audit,
    validate_deliverable_package,
    validate_deliverable_timeline,
    validate_ensemble_scale_sheet,
    validate_identity_lineage,
    validate_music_arc_plan,
    validate_product_overlay_plan,
    validate_reference_assets,
    validate_scale_proportion_consistency,
    validate_scene_color_consistency,
    validate_video_block_request,
    validate_voice_timbre_consistency,
)


def _synth_raw() -> RawIdentity:
    return RawIdentity(actor_id="ACT-SYNTH-001", sha256="a" * 64)


def _synth_look(*, depth: int = 1, parent: str | None = None, status: str = "approved",
                sha: str = "b" * 64, version: int = 1) -> StateLookSheet:
    return StateLookSheet(
        look_id="LOOK-SYNTH-AFTER",
        actor_id="ACT-SYNTH-001",
        state="after_transform",
        sha256=sha,
        parent_sha256=("a" * 64) if parent is None else parent,
        lineage_depth=depth,
        wardrobe_lock="dark_square_neck_dress",
        review_status=status,
        approved_by="reviewer-synth" if status == "approved" else None,
        version=version,
    )


class ShortDramaWorkflowV02Tests(unittest.TestCase):
    def test_reject_multihop_identity_lineage(self) -> None:
        raw = _synth_raw()
        derived_depth2 = _synth_look(depth=2, parent="c" * 64)
        req = GenerationRequest(
            unit_id="SHOT-SYNTH-01",
            unit_kind="keyframe",
            has_face=True,
            identity_look=derived_depth2,
            raw_identity=raw,
        )
        with self.assertRaises(ShortDramaGateError) as ctx:
            validate_identity_lineage(req)
        self.assertEqual(ctx.exception.code, "SHORT_DRAMA_MULTIHOP_IDENTITY_BLOCKED")

    def test_stale_invalidation_on_look_update(self) -> None:
        old_clip = TimelineClip(
            clip_id="CLIP-01",
            unit_kind="scene_block",
            status="approved",
            look_id="LOOK-SYNTH-AFTER",
            look_sha256="b" * 64,
            audio_source="native_voice_card",
            ambient_dbfs=-34.0,
        )
        unaffected = TimelineClip(
            clip_id="CLIP-BRIDGE",
            unit_kind="faceless_bridge",
            status="approved",
            look_id=None,
            look_sha256=None,
            audio_source="silent",
            ambient_dbfs=-33.0,
        )
        updated_look = _synth_look(sha="d" * 64, version=2)
        reconciled = invalidate_downstream_on_look_change([old_clip, unaffected], updated_look)
        self.assertEqual(reconciled[0].status, "stale")
        self.assertEqual(reconciled[1].status, "approved")

        with self.assertRaises(ShortDramaGateError) as ctx:
            validate_deliverable_timeline(reconciled)
        self.assertEqual(ctx.exception.code, "SHORT_DRAMA_STALE_ASSET_IN_DELIVERABLE")

    def test_color_swatch_drift_detection(self) -> None:
        lock = ColorSwatchLock(
            swatch_id="SWATCH-SYNTH-RED",
            sku_id="SKU-SYNTH-01",
            hue_min_deg=348.0,
            hue_max_deg=359.0,
            sat_min_pct=62.0,
            sat_max_pct=78.0,
        )
        passing = audit_color_swatch_rgb("U-GOOD", [(105, 25, 33)] * 20, lock)
        muted_brown = audit_color_swatch_rgb("U-MUTED", [(60, 38, 35)] * 20, lock)
        neon_oversat = audit_color_swatch_rgb("U-NEON", [(120, 8, 22)] * 20, lock)
        copper_warm = audit_color_swatch_rgb("U-COPPER", [(140, 68, 42)] * 20, lock)

        self.assertTrue(passing.passed)
        self.assertFalse(muted_brown.passed)
        self.assertIn("sat_drift", muted_brown.reason)
        self.assertFalse(neon_oversat.passed)
        self.assertIn("sat_drift", neon_oversat.reason)
        self.assertFalse(copper_warm.passed)
        self.assertIn("hue_drift", copper_warm.reason)

    def test_over_slicing_and_weak_hook_preflight(self) -> None:
        blocks = [
            SceneBlockPlan(
                block_id=f"B{i:02d}",
                scene_id="S1",
                start_sec=float(i * 4),
                end_sec=float((i + 1) * 4),
                cuts_inside=4,
                has_conflict_or_hook=(i == 4),
                no_music=True,
            )
            for i in range(9)
        ]
        report = preflight_director_plan(blocks)
        self.assertTrue(report.ok)
        self.assertTrue(any("over_slicing_blocks" in w for w in report.warnings))
        self.assertTrue(any("over_slicing_cuts" in w for w in report.warnings))
        self.assertTrue(any("weak_opening_hook" in w for w in report.warnings))

    def test_axis_flip_detection(self) -> None:
        b1 = SceneBlockPlan(
            block_id="B4",
            scene_id="PARTY",
            start_sec=0.0,
            end_sec=8.0,
            cuts_inside=3,
            has_conflict_or_hook=True,
            screen_sides={"ACT-A": "left", "ACT-B": "right"},
            no_music=True,
        )
        b2_flipped = SceneBlockPlan(
            block_id="B5",
            scene_id="PARTY",
            start_sec=8.0,
            end_sec=16.0,
            cuts_inside=3,
            screen_sides={"ACT-A": "left", "ACT-B": "left"},
            axis_change_motivated=False,
            no_music=True,
        )
        report = preflight_director_plan([b1, b2_flipped])
        self.assertFalse(report.ok)
        self.assertTrue(any("SHORT_DRAMA_AXIS_FLIP_BLOCKED" in e for e in report.errors))

    def test_faceless_bridge_bypasses_face_lock(self) -> None:
        bridge = GenerationRequest(
            unit_id="BRIDGE-HAND-01",
            unit_kind="faceless_bridge",
            has_face=False,
            identity_look=None,
            raw_identity=None,
        )
        validate_identity_lineage(bridge)
        validate_video_block_request(bridge)

    def test_reject_mixed_tts_and_native_audio_deliverable(self) -> None:
        c1 = TimelineClip(
            clip_id="B1",
            unit_kind="scene_block",
            status="approved",
            audio_source="placeholder_tts",
            ambient_dbfs=-42.0,
        )
        c2 = TimelineClip(
            clip_id="B2",
            unit_kind="scene_block",
            status="approved",
            audio_source="native_voice_card",
            ambient_dbfs=-26.0,
        )
        with self.assertRaises(ShortDramaGateError) as ctx:
            validate_deliverable_timeline([c1, c2])
        self.assertIn(
            ctx.exception.code,
            ("SHORT_DRAMA_PLACEHOLDER_TTS_IN_DELIVERABLE", "SHORT_DRAMA_AMBIENT_FLOOR_CLIFF"),
        )

    def test_video_block_requires_no_music_and_approved_voice_card(self) -> None:
        raw = _synth_raw()
        look = _synth_look()
        vc_ok = VoiceCard("VC-1", raw.actor_id, "e" * 64, "en-US", "approved", "reviewer-synth")
        vc_pending = VoiceCard("VC-2", raw.actor_id, "f" * 64, "en-US", "pending", None)

        req_ok = GenerationRequest(
            unit_id="BLK-OK",
            unit_kind="scene_block",
            has_face=True,
            identity_look=look,
            raw_identity=raw,
            no_music=True,
            voice_cards=(vc_ok,),
        )
        validate_video_block_request(req_ok)

        req_bad_bgm = GenerationRequest(
            unit_id="BLK-BGM",
            unit_kind="scene_block",
            has_face=True,
            identity_look=look,
            raw_identity=raw,
            no_music=False,
            voice_cards=(vc_ok,),
        )
        with self.assertRaises(ShortDramaGateError) as ctx:
            validate_video_block_request(req_bad_bgm)
        self.assertEqual(ctx.exception.code, "SHORT_DRAMA_MISSING_NO_MUSIC_CONSTRAINT")

        req_bad_vc = GenerationRequest(
            unit_id="BLK-VC",
            unit_kind="scene_block",
            has_face=True,
            identity_look=look,
            raw_identity=raw,
            no_music=True,
            voice_cards=(vc_pending,),
        )
        with self.assertRaises(ShortDramaGateError) as ctx2:
            validate_video_block_request(req_bad_vc)
        self.assertEqual(ctx2.exception.code, "SHORT_DRAMA_UNAPPROVED_VOICE_CARD")

    def test_multicut_block_requires_distinct_framing_refs(self) -> None:
        raw = _synth_raw()
        look = _synth_look()
        vc_ok = VoiceCard("VC-1", raw.actor_id, "e" * 64, "en-US", "approved", "reviewer-synth")

        req_flat = GenerationRequest(
            unit_id="BLK-MULTICUT-FLAT",
            unit_kind="scene_block",
            has_face=True,
            identity_look=look,
            raw_identity=raw,
            no_music=True,
            voice_cards=(vc_ok,),
            planned_cuts=4,
            distinct_framing_refs=1,
        )
        with self.assertRaises(ShortDramaGateError) as ctx:
            validate_video_block_request(req_flat)
        self.assertEqual(ctx.exception.code, "SHORT_DRAMA_MULTICUT_REFS_INSUFFICIENT")

        req_ok = GenerationRequest(
            unit_id="BLK-MULTICUT-OK",
            unit_kind="scene_block",
            has_face=True,
            identity_look=look,
            raw_identity=raw,
            no_music=True,
            voice_cards=(vc_ok,),
            planned_cuts=4,
            distinct_framing_refs=3,
        )
        validate_video_block_request(req_ok)

    def test_reference_asset_hd_guard_and_safe_gc(self) -> None:
        thumb = ReferenceAsset("AST-THUMB", 288, 512, "1" * 64, pinned=False, created_order=1)
        hd_old = ReferenceAsset("AST-OLD", 720, 1280, "2" * 64, pinned=False, created_order=2)
        hd_pinned = ReferenceAsset("AST-PIN", 720, 1280, "3" * 64, pinned=True, created_order=3)
        hd_active = ReferenceAsset("AST-ACT", 720, 1280, "4" * 64, pinned=False, created_order=4)
        hd_unused = ReferenceAsset("AST-UNUSED", 1080, 1920, "5" * 64, pinned=False, created_order=5)

        with self.assertRaises(ShortDramaGateError) as ctx:
            validate_reference_assets([hd_old, thumb])
        self.assertEqual(ctx.exception.code, "SHORT_DRAMA_LOW_RES_REF_UPLOAD_BLOCKED")

        validate_reference_assets([hd_old, hd_pinned, hd_active, hd_unused])
        reclaimed = select_stale_provider_assets_for_gc(
            [hd_old, hd_pinned, hd_active, hd_unused],
            active_asset_ids={"AST-ACT"},
            slots_needed=2,
        )
        self.assertEqual(reclaimed, ["AST-OLD", "AST-UNUSED"])

        with self.assertRaises(ShortDramaGateError) as ctx2:
            select_stale_provider_assets_for_gc(
                [hd_old, hd_pinned, hd_active],
                active_asset_ids={"AST-ACT"},
                slots_needed=2,
            )
        self.assertEqual(ctx2.exception.code, "SHORT_DRAMA_PROVIDER_QUOTA_EXHAUSTED")

    def test_product_overlay_blocks_unsmoothed_planar_on_3d_motion(self) -> None:
        bad = ProductOverlayPlan(
            clip_id="CLIP-BOX-HAND",
            subject_motion="3d_hand_rotation",
            overlay_mode="planar_2d_tracking",
            trajectory_smoothed=False,
            lighting_matched=False,
        )
        with self.assertRaises(ShortDramaGateError) as ctx:
            validate_product_overlay_plan(bad)
        self.assertEqual(ctx.exception.code, "SHORT_DRAMA_UNSTABLE_PRODUCT_OVERLAY_BLOCKED")

        good_hero = ProductOverlayPlan(
            clip_id="CLIP-BOX-HERO",
            subject_motion="static",
            overlay_mode="static_hero_push",
            has_preceding_static_hero=True,
        )
        good_native = ProductOverlayPlan(
            clip_id="CLIP-BOX-LIFT",
            subject_motion="3d_hand_rotation",
            overlay_mode="feather_static_then_native",
            has_preceding_static_hero=True,
        )
        validate_product_overlay_plan(good_hero)
        validate_product_overlay_plan(good_native)

    def test_cross_block_voice_timbre_and_lip_sync_gate(self) -> None:
        drifted = [
            SpokenLineAudit("L1", "ACT-A", "B1", timbre_similarity=0.95, lip_sync_required=True),
            SpokenLineAudit("L2", "ACT-A", "B2", timbre_similarity=0.68, lip_sync_required=False),
        ]
        with self.assertRaises(ShortDramaGateError) as ctx:
            validate_voice_timbre_consistency(drifted)
        self.assertEqual(ctx.exception.code, "SHORT_DRAMA_VOICE_TIMBRE_DRIFT_BLOCKED")

        bad_lipsync = [
            SpokenLineAudit(
                "L3",
                "ACT-A",
                "B3",
                timbre_similarity=0.91,
                lip_sync_required=True,
                timing_offset_ms=85.0,
                unified_pass_applied=True,
            ),
        ]
        with self.assertRaises(ShortDramaGateError) as ctx2:
            validate_voice_timbre_consistency(bad_lipsync)
        self.assertEqual(ctx2.exception.code, "SHORT_DRAMA_LIP_SYNC_DRIFT_BLOCKED")

        unified_ok = [
            SpokenLineAudit("L1", "ACT-A", "B1", timbre_similarity=0.95, lip_sync_required=True, timing_offset_ms=0.0),
            SpokenLineAudit("L2", "ACT-A", "B2", timbre_similarity=0.90, lip_sync_required=False, timing_offset_ms=120.0, unified_pass_applied=True),
            SpokenLineAudit("L3", "ACT-A", "B3", timbre_similarity=0.88, lip_sync_required=True, timing_offset_ms=-25.0, unified_pass_applied=True),
        ]
        validate_voice_timbre_consistency(unified_ok)

    def test_preflight_warns_missing_transform_montage_when_required(self) -> None:
        b1 = SceneBlockPlan("B1", "S1", 0.0, 9.0, cuts_inside=3, has_conflict_or_hook=True, no_music=True)
        b2 = SceneBlockPlan("B2", "S2", 9.0, 17.0, cuts_inside=2, no_music=True)
        report_warn = preflight_director_plan([b1, b2], require_transform_or_use_beat=True)
        self.assertTrue(report_warn.ok)
        self.assertIn("missing_transform_or_use_montage", report_warn.warnings)

        b2b = SceneBlockPlan("B2B", "S2", 17.0, 23.0, cuts_inside=2, is_transform_or_use_beat=True, no_music=True)
        report_ok = preflight_director_plan([b1, b2, b2b], require_transform_or_use_beat=True)
        self.assertTrue(report_ok.ok)
        self.assertNotIn("missing_transform_or_use_montage", report_ok.warnings)

    def test_spatial_teleport_and_static_actor_still_blocked(self) -> None:
        b_near = SceneBlockPlan(
            block_id="B4",
            scene_id="HALL",
            start_sec=0.0,
            end_sec=6.0,
            cuts_inside=2,
            has_conflict_or_hook=True,
            actor_zones={"ACT-LEAD": "entrance", "ACT-B": "beside_lead"},
            no_music=True,
        )
        b_teleport = SceneBlockPlan(
            block_id="B5",
            scene_id="HALL",
            start_sec=6.0,
            end_sec=12.0,
            cuts_inside=2,
            actor_zones={"ACT-LEAD": "entrance", "ACT-B": "far_bar"},
            zone_transition_motivated=False,
            no_music=True,
        )
        report = preflight_director_plan([b_near, b_teleport])
        self.assertFalse(report.ok)
        self.assertTrue(any("SHORT_DRAMA_SPATIAL_TELEPORT_BLOCKED" in e for e in report.errors))

        b_static_still = SceneBlockPlan(
            block_id="B-STILL",
            scene_id="HALL",
            start_sec=0.0,
            end_sec=1.3,
            cuts_inside=1,
            has_conflict_or_hook=True,
            is_static_actor_still=True,
            is_freeze_frame_ending=False,
            no_music=True,
        )
        report_still = preflight_director_plan([b_static_still])
        self.assertFalse(report_still.ok)
        self.assertTrue(any("SHORT_DRAMA_STATIC_ACTOR_STILL_BLOCKED" in e for e in report_still.errors))

        b_freeze_ok = SceneBlockPlan(
            block_id="B-FREEZE",
            scene_id="HALL",
            start_sec=0.0,
            end_sec=1.5,
            cuts_inside=1,
            has_conflict_or_hook=True,
            is_static_actor_still=True,
            is_freeze_frame_ending=True,
            no_music=True,
        )
        self.assertTrue(preflight_director_plan([b_freeze_ok]).ok)

    def test_short_exclamation_exempt_and_tts_on_lipsync_blocked(self) -> None:
        short_ok = [
            SpokenLineAudit(
                "L-SHORT",
                "ACT-A",
                "B1",
                timbre_similarity=0.71,
                lip_sync_required=True,
                timing_offset_ms=0.0,
                duration_sec=0.65,
                voice_method="native",
            ),
            SpokenLineAudit(
                "L-STS",
                "ACT-A",
                "B3",
                timbre_similarity=0.84,
                lip_sync_required=True,
                timing_offset_ms=12.0,
                unified_pass_applied=True,
                duration_sec=1.2,
                voice_method="sts",
            ),
        ]
        validate_voice_timbre_consistency(short_ok)

        bad_tts = [
            SpokenLineAudit(
                "L-TTS-LIP",
                "ACT-A",
                "B3",
                timbre_similarity=0.88,
                lip_sync_required=True,
                timing_offset_ms=5.0,
                duration_sec=1.5,
                voice_method="tts_cloned",
            ),
        ]
        with self.assertRaises(ShortDramaGateError) as ctx:
            validate_voice_timbre_consistency(bad_tts)
        self.assertEqual(ctx.exception.code, "SHORT_DRAMA_TTS_ON_LIP_SYNC_BLOCKED")

    def test_music_arc_plan_blocks_vocals_and_flat_energy(self) -> None:
        vocal_bgm = MusicArcPlan(
            track_id="TRK-VOCAL",
            instrumental_only=False,
            segments=(
                MusicArcSegment("setup", 0.0, 18.0, 2),
                MusicArcSegment("climax", 32.0, 56.0, 4),
            ),
        )
        with self.assertRaises(ShortDramaGateError) as ctx:
            validate_music_arc_plan(vocal_bgm)
        self.assertEqual(ctx.exception.code, "SHORT_DRAMA_VOCAL_BGM_COLLISION_BLOCKED")

        flat_bgm = MusicArcPlan(
            track_id="TRK-FLAT",
            instrumental_only=True,
            segments=(
                MusicArcSegment("setup", 0.0, 18.0, 4),
                MusicArcSegment("climax", 32.0, 56.0, 4),
            ),
        )
        with self.assertRaises(ShortDramaGateError) as ctx2:
            validate_music_arc_plan(flat_bgm)
        self.assertEqual(ctx2.exception.code, "SHORT_DRAMA_FLAT_MUSIC_ARC_BLOCKED")

        good_arc = MusicArcPlan(
            track_id="TRK-ARC",
            instrumental_only=True,
            segments=(
                MusicArcSegment("setup", 0.0, 19.0, 1),
                MusicArcSegment("transform", 19.0, 32.0, 3),
                MusicArcSegment("climax", 32.0, 58.0, 5),
                MusicArcSegment("outro", 58.0, 65.0, 2),
            ),
        )
        validate_music_arc_plan(good_arc)

    def test_cut_boundary_contact_sheet_audit_catches_bloopers(self) -> None:
        unreviewed = [CutBoundaryPair(1, "S1", "S2", same_scene=True, contact_sheet_reviewed=False)]
        with self.assertRaises(ShortDramaGateError) as ctx0:
            validate_cut_boundary_audit(unreviewed)
        self.assertEqual(ctx0.exception.code, "SHORT_DRAMA_CUT_SHEET_NOT_REVIEWED")

        wardrobe_jump = [
            CutBoundaryPair(
                2,
                "S-GOWN",
                "S-MINI",
                same_scene=True,
                prev_wardrobe_tag="long_gown",
                next_wardrobe_tag="mini_dress",
                contact_sheet_reviewed=True,
            )
        ]
        with self.assertRaises(ShortDramaGateError) as ctx1:
            validate_cut_boundary_audit(wardrobe_jump)
        self.assertEqual(ctx1.exception.code, "SHORT_DRAMA_WARDROBE_JUMP_AT_CUT")

        fg_swap = [
            CutBoundaryPair(
                3,
                "S-BLK4",
                "S-BLK5",
                same_scene=True,
                prev_foreground_actor="ACT-B",
                next_foreground_actor="ACT-C",
                contact_sheet_reviewed=True,
            )
        ]
        with self.assertRaises(ShortDramaGateError) as ctx2:
            validate_cut_boundary_audit(fg_swap)
        self.assertEqual(ctx2.exception.code, "SHORT_DRAMA_FOREGROUND_SWAP_AT_CUT")

        flash_leak = [
            CutBoundaryPair(
                4,
                "S-SMILE",
                "S-PHOTO",
                same_scene=True,
                prev_out_luma_pct=94.5,
                intentional_flash_cut=False,
                contact_sheet_reviewed=True,
            )
        ]
        with self.assertRaises(ShortDramaGateError) as ctx3:
            validate_cut_boundary_audit(flash_leak)
        self.assertEqual(ctx3.exception.code, "SHORT_DRAMA_OVEREXPOSED_FLASH_LEAK_AT_CUT")

        clean = [
            CutBoundaryPair(
                5,
                "S-SMILE-CLEAN",
                "S-PHOTO",
                same_scene=True,
                prev_wardrobe_tag="mini_dress",
                next_wardrobe_tag="mini_dress",
                prev_foreground_actor="ACT-C",
                next_foreground_actor="ACT-C",
                prev_out_luma_pct=62.0,
                contact_sheet_reviewed=True,
            )
        ]
        validate_cut_boundary_audit(clean)

    def test_fragmented_actor_pair_dialogue_arc_blocked(self) -> None:
        b1 = SceneBlockPlan(
            block_id="B4-PRAISE",
            scene_id="PARTY",
            start_sec=0.0,
            end_sec=6.0,
            cuts_inside=2,
            has_conflict_or_hook=True,
            dialogue_partner_id="ACT-PARTNER-B",
            no_music=True,
        )
        b2 = SceneBlockPlan(
            block_id="B5-QA",
            scene_id="PARTY",
            start_sec=6.0,
            end_sec=11.0,
            cuts_inside=2,
            dialogue_partner_id="ACT-PARTNER-C",
            no_music=True,
        )
        b3_split = SceneBlockPlan(
            block_id="B5-INVITE",
            scene_id="PARTY",
            start_sec=11.0,
            end_sec=14.0,
            cuts_inside=1,
            dialogue_partner_id="ACT-PARTNER-B",
            reentry_motivated=False,
            no_music=True,
        )
        report_bad = preflight_director_plan([b1, b2, b3_split])
        self.assertFalse(report_bad.ok)
        self.assertTrue(any("SHORT_DRAMA_FRAGMENTED_ACTOR_PAIR_BLOCKED" in e for e in report_bad.errors))

        b_grouped_c = SceneBlockPlan(
            block_id="B5-C",
            scene_id="PARTY",
            start_sec=0.0,
            end_sec=5.0,
            cuts_inside=2,
            has_conflict_or_hook=True,
            dialogue_partner_id="ACT-PARTNER-C",
            no_music=True,
        )
        b_grouped_b = SceneBlockPlan(
            block_id="B5B-B",
            scene_id="PARTY",
            start_sec=5.0,
            end_sec=13.0,
            cuts_inside=3,
            dialogue_partner_id="ACT-PARTNER-B",
            no_music=True,
        )
        self.assertTrue(preflight_director_plan([b_grouped_c, b_grouped_b]).ok)

    def test_scene_color_temperature_and_tint_consistency(self) -> None:
        jumpy = [
            ShotColorProfile("S-COOL", "HALL", color_temp_kelvin=4200.0, tint_shift=0.0),
            ShotColorProfile("S-WARM", "HALL", color_temp_kelvin=5100.0, tint_shift=2.0),
        ]
        with self.assertRaises(ShortDramaGateError) as ctx:
            validate_scene_color_consistency(jumpy)
        self.assertEqual(ctx.exception.code, "SHORT_DRAMA_SCENE_COLOR_TEMP_JUMP_BLOCKED")

        graded_ok = [
            ShotColorProfile("S-COOL", "HALL", color_temp_kelvin=4300.0, tint_shift=-1.0, grade_matched=True),
            ShotColorProfile("S-WARM-MATCHED", "HALL", color_temp_kelvin=4500.0, tint_shift=1.0, grade_matched=True),
            ShotColorProfile("S-OTHER-SCENE", "HOME", color_temp_kelvin=3200.0, tint_shift=0.0, grade_matched=True),
        ]
        validate_scene_color_consistency(graded_ok)

    def test_deliverable_package_parity_loudness_and_bitrate_hygiene(self) -> None:
        base_ok = DeliverableVariant(
            variant_name="clean",
            duration_sec=62.5,
            file_size_mb=31.3,
            audio_sha256="9" * 64,
            integrated_lufs=-14.0,
            true_peak_dbtp=-1.47,
            frame_count=1501,
        )
        sub_ok = DeliverableVariant(
            variant_name="bilingual_sub",
            duration_sec=62.5,
            file_size_mb=31.4,
            audio_sha256="9" * 64,
            integrated_lufs=-14.0,
            true_peak_dbtp=-1.47,
            frame_count=1501,
        )
        validate_deliverable_package([base_ok, sub_ok])

        bloated = DeliverableVariant(
            variant_name="bloated_grain",
            duration_sec=62.5,
            file_size_mb=106.1,
            audio_sha256="9" * 64,
            integrated_lufs=-14.0,
            true_peak_dbtp=-1.47,
            frame_count=1501,
        )
        with self.assertRaises(ShortDramaGateError) as ctx_bloat:
            validate_deliverable_package([base_ok, bloated])
        self.assertEqual(ctx_bloat.exception.code, "SHORT_DRAMA_DELIVERABLE_BITRATE_BLOAT_BLOCKED")

        bad_audio = DeliverableVariant(
            variant_name="en_sub",
            duration_sec=62.5,
            file_size_mb=31.3,
            audio_sha256="8" * 64,
            integrated_lufs=-14.0,
            true_peak_dbtp=-1.47,
            frame_count=1501,
        )
        with self.assertRaises(ShortDramaGateError) as ctx_audio:
            validate_deliverable_package([base_ok, bad_audio])
        self.assertEqual(ctx_audio.exception.code, "SHORT_DRAMA_AUDIO_TRACK_DIVERGENCE_BLOCKED")

        bad_lufs = DeliverableVariant(
            variant_name="loud",
            duration_sec=62.5,
            file_size_mb=31.3,
            audio_sha256="9" * 64,
            integrated_lufs=-10.2,
            true_peak_dbtp=-0.3,
            frame_count=1501,
        )
        with self.assertRaises(ShortDramaGateError) as ctx_lufs:
            validate_deliverable_package([bad_lufs])
        self.assertEqual(ctx_lufs.exception.code, "SHORT_DRAMA_LOUDNESS_OUT_OF_SPEC_BLOCKED")

    def test_ensemble_scale_sheet_locks_cast_heights_and_product_proportions(self) -> None:
        raw = _synth_raw()
        look = _synth_look()
        vc_ok = VoiceCard("VC-1", raw.actor_id, "e" * 64, "en-US", "approved", "reviewer-synth")

        sheet_pending = EnsembleScaleSheet(
            sheet_id="SCALE-SYNTH-01",
            sha256="7" * 64,
            scene_backdrop_id="SCENE-HALL",
            actor_heights_cm={"ACT-SYNTH-001": 165.0, "ACT-SYNTH-002": 182.0},
            product_dimensions_cm={"SKU-SYNTH-01": (7.2, 16.5, 4.5)},
            review_status="pending",
            approved_by=None,
        )
        req_missing = GenerationRequest(
            unit_id="BLK-MULTI",
            unit_kind="scene_block",
            has_face=True,
            identity_look=look,
            raw_identity=raw,
            voice_cards=(vc_ok,),
            requires_scale_anchor=True,
            ensemble_scale_sheet=None,
        )
        with self.assertRaises(ShortDramaGateError) as ctx_missing:
            validate_video_block_request(req_missing)
        self.assertEqual(ctx_missing.exception.code, "SHORT_DRAMA_SCALE_SHEET_MISSING")

        req_unapproved = GenerationRequest(
            unit_id="BLK-MULTI",
            unit_kind="scene_block",
            has_face=True,
            identity_look=look,
            raw_identity=raw,
            voice_cards=(vc_ok,),
            requires_scale_anchor=True,
            ensemble_scale_sheet=sheet_pending,
        )
        with self.assertRaises(ShortDramaGateError) as ctx_unapproved:
            validate_video_block_request(req_unapproved)
        self.assertEqual(ctx_unapproved.exception.code, "SHORT_DRAMA_UNAPPROVED_SCALE_SHEET_BLOCKED")

        sheet_ok = EnsembleScaleSheet(
            sheet_id="SCALE-SYNTH-01",
            sha256="7" * 64,
            scene_backdrop_id="SCENE-HALL",
            actor_heights_cm={"ACT-SYNTH-001": 165.0, "ACT-SYNTH-002": 182.0},
            product_dimensions_cm={"SKU-SYNTH-01": (7.2, 16.5, 4.5)},
            includes_cast_lineup=True,
            includes_product_in_scene=True,
            review_status="approved",
            approved_by="reviewer-synth",
        )
        validate_ensemble_scale_sheet(
            sheet_ok,
            required_actor_ids=("ACT-SYNTH-001", "ACT-SYNTH-002"),
            required_sku_ids=("SKU-SYNTH-01",),
        )
        validate_video_block_request(
            GenerationRequest(
                unit_id="BLK-MULTI-OK",
                unit_kind="scene_block",
                has_face=True,
                identity_look=look,
                raw_identity=raw,
                voice_cards=(vc_ok,),
                requires_scale_anchor=True,
                ensemble_scale_sheet=sheet_ok,
            )
        )

        # Height inversion / excessive height drift should fail
        with self.assertRaises(ShortDramaGateError) as ctx_h:
            validate_scale_proportion_consistency(
                sheet_ok,
                observed_actor_height_ratios={("ACT-SYNTH-002", "ACT-SYNTH-001"): 0.90},
            )
        self.assertEqual(ctx_h.exception.code, "SHORT_DRAMA_CAST_HEIGHT_DRIFT_BLOCKED")

        # Oversized SKU product box should fail (expected 16.5/165 = 0.10, observed 0.16)
        with self.assertRaises(ShortDramaGateError) as ctx_p:
            validate_scale_proportion_consistency(
                sheet_ok,
                observed_product_to_actor_ratios={("SKU-SYNTH-01", "ACT-SYNTH-001"): 0.16},
            )
        self.assertEqual(ctx_p.exception.code, "SHORT_DRAMA_PRODUCT_SCALE_DRIFT_BLOCKED")

        # Within ±15% tolerance passes cleanly
        validate_scale_proportion_consistency(
            sheet_ok,
            observed_actor_height_ratios={("ACT-SYNTH-002", "ACT-SYNTH-001"): 1.08},
            observed_product_to_actor_ratios={("SKU-SYNTH-01", "ACT-SYNTH-001"): 0.105},
        )


if __name__ == "__main__":
    unittest.main()
