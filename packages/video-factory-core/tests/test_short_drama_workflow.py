"""Synthetic-fixture unit tests for short-drama workflow v0.2 quality gates.

Uses purely synthetic fixtures (no customer media, credentials, or external I/O).
Designed to execute in cloud CI under unittest or pytest.
"""
from __future__ import annotations

import unittest

from video_factory.short_drama_workflow import (
    ColorSwatchLock,
    GenerationRequest,
    RawIdentity,
    SceneBlockPlan,
    ShortDramaGateError,
    StateLookSheet,
    TimelineClip,
    VoiceCard,
    audit_color_swatch_rgb,
    invalidate_downstream_on_look_change,
    preflight_director_plan,
    validate_deliverable_timeline,
    validate_identity_lineage,
    validate_video_block_request,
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


if __name__ == "__main__":
    unittest.main()
