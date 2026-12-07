"""Synthetic unit tests for Feishu-safe short-drama review bundle and cut-boundary planner.

Uses purely synthetic minimal image headers and temporary directories (zero
customer assets, credentials, external binaries, or network calls).
"""
from __future__ import annotations

import base64
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from video_factory import cli as vf_cli
from video_factory.short_drama_review_bundle import (
    DirectorStoryboard,
    MusicArcPhase,
    NativeMediaAttachment,
    ReviewBundleError,
    ReviewBundleSpec,
    StoryboardScene,
    StoryboardShot,
    VisualAuditImage,
    build_feishu_review_html,
    plan_cut_boundary_frames,
)


# Valid minimal 1x1 PNG bytes (no Pillow dependency required)
_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)

# Valid minimal JPEG header bytes
_TINY_JPG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"


class ShortDramaReviewBundleTests(unittest.TestCase):
    def test_plan_cut_boundary_frames_is_deterministic(self) -> None:
        sequence = [
            {"shot": "S1", "master_start_frame": 0, "frames": 48},
            {"shot": "S2", "master_start_frame": 48, "frames": 72},
            {"shot": "S3", "master_start_frame": 120, "frames": 24},
        ]
        cuts = plan_cut_boundary_frames(sequence, fps=24)
        self.assertEqual(len(cuts), 2)
        self.assertEqual((cuts[0].prev_shot, cuts[0].next_shot), ("S1", "S2"))
        self.assertEqual((cuts[0].out_frame, cuts[0].in_frame), (47, 48))
        self.assertEqual((cuts[1].out_frame, cuts[1].in_frame), (119, 120))
        self.assertAlmostEqual(cuts[1].in_sec, 5.0, places=3)

        with self.assertRaises(ReviewBundleError) as ctx:
            plan_cut_boundary_frames([{"shot": "BAD", "master_start_frame": 0, "frames": 0}, sequence[1]])
        self.assertEqual(ctx.exception.code, "REVIEW_INVALID_SHOT_LENGTH")

    def test_build_feishu_review_html_inlines_images_and_escapes_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scale_img = root / "scale_lineup.png"
            cuts_img = root / "cuts_audit.jpg"
            scale_img.write_bytes(_TINY_PNG)
            cuts_img.write_bytes(_TINY_JPG)

            spec = ReviewBundleSpec(
                task_id="TASK-SYNTH-01",
                title="Synthetic Ad <script>alert(1)</script>",
                current_stage="stage_6_final",
                script_summary="Scene 1 -> Scene 2 -> Endcard",
                budget_spent_cny=145.0,
                budget_cap_cny=300.0,
                images=(
                    VisualAuditImage("scale_lineup", "Cast & SKU Scale", scale_img, "Locked 1:1 proportions"),
                    VisualAuditImage("audit_cuts", "Cut Boundaries", cuts_img, "28 cuts checked"),
                ),
                native_attachments=(
                    NativeMediaAttachment("deliverable", "Bilingual Final", "final_bilingual.mp4", 62.5, 31.3, "a" * 64),
                ),
                notes=("All 3 audit sheets verified.",),
            )
            html_doc, receipt = build_feishu_review_html(spec)

            self.assertTrue(receipt["feishu_direct_preview_safe"])
            self.assertTrue(receipt["self_contained_no_relative_refs"])
            self.assertEqual(receipt["paid_model_calls"], 0)
            self.assertEqual(len(receipt["embedded_images"]), 2)
            self.assertIn("data:image/png;base64,", html_doc)
            self.assertIn("data:image/jpeg;base64,", html_doc)
            self.assertNotIn("<script>alert(1)</script>", html_doc)
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html_doc)
            self.assertIn("第 3 关：定比例合照", html_doc)
            self.assertIn("final_bilingual.mp4", html_doc)

    def test_blocks_video_audio_embedding_and_feishu_size_overflow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_mp4 = root / "clip.mp4"
            fake_mp4.write_bytes(b"0000ftypmp42")
            spec_mp4 = ReviewBundleSpec(
                task_id="TASK-SYNTH-02",
                title="Bad Embed",
                current_stage="stage_5_video",
                images=(VisualAuditImage("storyboard", "Video", fake_mp4),),
            )
            with self.assertRaises(ReviewBundleError) as ctx_media:
                build_feishu_review_html(spec_mp4)
            self.assertEqual(ctx_media.exception.code, "REVIEW_MEDIA_EMBED_BLOCKED")

            big_png = root / "big.png"
            big_png.write_bytes(_TINY_PNG + b"\x00" * 4096)
            spec_big = ReviewBundleSpec(
                task_id="TASK-SYNTH-03",
                title="Oversized HTML",
                current_stage="stage_6_final",
                images=(VisualAuditImage("audit_grade", "Big Sheet", big_png),),
            )
            with self.assertRaises(ReviewBundleError) as ctx_size:
                build_feishu_review_html(spec_big, max_html_bytes=1024)
            self.assertEqual(ctx_size.exception.code, "REVIEW_HTML_EXCEEDS_FEISHU_LIMIT")

    def test_cli_build_and_plan_cuts_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            img = root / "audit_sku.png"
            img.write_bytes(_TINY_PNG)

            manifest = root / "manifest.json"
            manifest.write_text(
                json.dumps(
                    {
                        "task_id": "TASK-SYNTH-CLI",
                        "title": "Synthetic CLI Review",
                        "current_stage": "stage_4_storyboard",
                        "budget_spent_cny": 12.5,
                        "budget_cap_cny": 300.0,
                        "images": [
                            {"section": "storyboard", "title": "Storyboard Strip", "path": "audit_sku.png"}
                        ],
                        "native_attachments": [
                            {"kind": "animatic", "label": "Animatic Preview", "filename": "animatic.mp4", "duration_sec": 50.0}
                        ],
                    }
                ),
                encoding="utf-8",
            )
            out_dir = root / "bundle_out"

            buf = io.StringIO()
            with patch("sys.stdout", buf):
                rc = vf_cli.main(
                    ["short-drama-review", "build", "--manifest", str(manifest), "--out-dir", str(out_dir)]
                )
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["feishu_direct_preview_safe"])
            self.assertTrue((out_dir / "review.html").is_file())
            self.assertTrue((out_dir / "review_bundle_receipt.json").is_file())

            seq_path = root / "seq.json"
            seq_path.write_text(
                json.dumps(
                    {
                        "sequence": [
                            {"shot": "A1", "master_start_frame": 0, "frames": 24},
                            {"shot": "B1", "master_start_frame": 24, "frames": 48},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            buf2 = io.StringIO()
            with patch("sys.stdout", buf2):
                rc2 = vf_cli.main(["short-drama-review", "plan-cuts", "--sequence", str(seq_path), "--fps", "24"])
            self.assertEqual(rc2, 0)
            cuts_out = json.loads(buf2.getvalue())
            self.assertEqual(cuts_out["cut_count"], 1)
            self.assertEqual(cuts_out["cuts"][0]["out_frame"], 23)
            self.assertEqual(cuts_out["cuts"][0]["in_frame"], 24)

    def test_director_storyboard_renders_eight_field_cards_and_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            kf1 = root / "s01.png"
            kf2 = root / "s02.jpg"
            kf1.write_bytes(_TINY_PNG)
            kf2.write_bytes(_TINY_JPG)

            sb = DirectorStoryboard(
                aspect_ratio="9:16",
                resolution="720x1280",
                fps=24,
                hook_sec=2.5,
                sku_first_appear_sec=8.0,
                sku_swatch_label="SKU-SYNTH · H 350-358",
                sku_swatch_hex=("#a3162b", "#8f1224"),
                cast_scale_summary="Actor A 168cm · Actor B 183cm",
                pilot_cost_cny=28.0,
                full_cost_cny=64.0,
                music_arc=(
                    MusicArcPhase("0-15s", "Setup", "Minimal strings"),
                    MusicArcPhase("15-30s", "Reveal", "Warm confident beat"),
                ),
                scenes=(
                    StoryboardScene(
                        scene_id="SCENE 1",
                        title="Scene 1 · Opening <img src=x>",
                        environment="Cool office desk",
                        shots=(
                            StoryboardShot(
                                shot_id="S01",
                                timecode="00:00.0-00:02.5",
                                duration_sec=2.5,
                                block_id="Block 1",
                                keyframe_path=kf1,
                                camera="MCU static push",
                                action="Actor A checks phone",
                                scale_anchor="Actor A seated 168cm baseline",
                                dialogue="Silent reaction",
                                voice_card="Muted",
                                audio_beat="Soft room tone",
                                cut_and_redline="Cut on look-up | keep top-right clear",
                                is_pilot=True,
                            ),
                            StoryboardShot(
                                shot_id="S02",
                                timecode="00:02.5-00:06.0",
                                duration_sec=3.5,
                                block_id="Block 1",
                                keyframe_path=kf2,
                                camera="OTS right",
                                action="Actor B enters holding SKU box",
                                scale_anchor="Actor B 183cm + SKU box 18cm height",
                                dialogue="Ready for tonight?",
                                voice_card="VOICE-ACTOR-B",
                                audio_beat="Dialogue clean, BGM -8dB",
                                cut_and_redline="Match axis | never occlude box label",
                                tags=("SKU核心镜",),
                            ),
                        ),
                    ),
                ),
            )

            spec = ReviewBundleSpec(
                task_id="TASK-SB-01",
                title="Synthetic Storyboard Review",
                current_stage="stage_4_storyboard",
                storyboard=sb,
            )
            html_doc, receipt = build_feishu_review_html(spec)
            self.assertTrue(receipt["feishu_direct_preview_safe"])
            self.assertEqual(receipt["paid_model_calls"], 0)
            self.assertEqual(receipt["storyboard_summary"]["shot_count"], 2)
            self.assertEqual(receipt["storyboard_summary"]["pilot_shot_ids"], ["S01"])
            self.assertAlmostEqual(receipt["storyboard_summary"]["total_duration_sec"], 6.0, places=2)
            self.assertIn("第 4 关 · 标准导演故事板（固定 8 栏逐镜格式）", html_doc)
            self.assertIn("试拍锚点", html_doc)
            self.assertIn("③ 景别与运镜", html_doc)
            self.assertIn("⑧ 接镜方式与防穿帮红线", html_doc)
            self.assertNotIn("<img src=x>", html_doc)
            self.assertIn("&lt;img src=x&gt;", html_doc)

            # Reject CSS injection in swatch hex
            bad_hex_sb = DirectorStoryboard(sku_swatch_hex=("#a3162b;color:red",), scenes=sb.scenes)
            with self.assertRaises(ReviewBundleError) as ctx_hex:
                build_feishu_review_html(
                    ReviewBundleSpec("TASK-SB-BAD", "Bad Hex", "stage_4_storyboard", storyboard=bad_hex_sb)
                )
            self.assertEqual(ctx_hex.exception.code, "REVIEW_STORYBOARD_INVALID_SWATCH_HEX")

            # Reject duplicate shot IDs
            dup_scene = StoryboardScene("SCENE 1", "Dup", shots=(sb.scenes[0].shots[0], sb.scenes[0].shots[0]))
            with self.assertRaises(ReviewBundleError) as ctx_dup:
                build_feishu_review_html(
                    ReviewBundleSpec(
                        "TASK-SB-DUP",
                        "Dup Shots",
                        "stage_4_storyboard",
                        storyboard=DirectorStoryboard(scenes=(dup_scene,)),
                    )
                )
            self.assertEqual(ctx_dup.exception.code, "REVIEW_STORYBOARD_DUPLICATE_SHOT_ID")

            # Reject missing required field in fixed 8-field contract
            missing_shot = StoryboardShot(
                shot_id="S03",
                timecode="00:06.0-00:08.0",
                duration_sec=2.0,
                block_id="Block 2",
                keyframe_path=kf1,
                camera="CU",
                action="Smiles",
                scale_anchor="   ",
                dialogue="Nice",
                voice_card="VOICE-A",
                audio_beat="Beat",
                cut_and_redline="Hard cut",
            )
            with self.assertRaises(ReviewBundleError) as ctx_miss:
                build_feishu_review_html(
                    ReviewBundleSpec(
                        "TASK-SB-MISS",
                        "Missing Scale",
                        "stage_4_storyboard",
                        storyboard=DirectorStoryboard(scenes=(StoryboardScene("S1", "S1", shots=(missing_shot,)),)),
                    )
                )
            self.assertEqual(ctx_miss.exception.code, "REVIEW_STORYBOARD_MISSING_REQUIRED_FIELD")

            # CLI build with JSON storyboard manifest
            manifest = root / "sb_manifest.json"
            manifest.write_text(
                json.dumps(
                    {
                        "task_id": "TASK-SB-CLI",
                        "title": "CLI Storyboard",
                        "current_stage": "stage_4_storyboard",
                        "storyboard": {
                            "aspect_ratio": "9:16",
                            "resolution": "720x1280",
                            "fps": 24,
                            "pilot_cost_cny": 20.0,
                            "full_cost_cny": 55.0,
                            "music_arc": [{"time_range": "0-6s", "label": "Hook", "detail": "Steady pulse"}],
                            "scenes": [
                                {
                                    "scene_id": "SCENE 1",
                                    "title": "Scene 1",
                                    "shots": [
                                        {
                                            "shot_id": "S01",
                                            "timecode": "00:00-00:03",
                                            "duration_sec": 3.0,
                                            "block_id": "Block 1",
                                            "keyframe_path": "s01.png",
                                            "camera": "MCU",
                                            "action": "Opens box",
                                            "scale_anchor": "Box 18cm",
                                            "dialogue": "Silent",
                                            "voice_card": "Muted",
                                            "audio_beat": "Soft click",
                                            "cut_and_redline": "Hard cut | clean hands",
                                            "is_pilot": True,
                                        }
                                    ],
                                }
                            ],
                        },
                    }
                ),
                encoding="utf-8",
            )
            out_dir = root / "sb_out"
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                rc = vf_cli.main(
                    ["short-drama-review", "build", "--manifest", str(manifest), "--out-dir", str(out_dir)]
                )
            self.assertEqual(rc, 0)
            out_json = json.loads(buf.getvalue())
            self.assertEqual(out_json["storyboard_summary"]["shot_count"], 1)
            self.assertEqual(out_json["storyboard_summary"]["pilot_shot_ids"], ["S01"])
            self.assertEqual(out_json["paid_model_calls"], 0)


if __name__ == "__main__":
    unittest.main()
