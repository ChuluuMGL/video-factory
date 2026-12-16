"""Pluggable Chinese voice cloning, zero-drift studio mastering, and automated A/V QA gates.

Design principles derived from live commercial short-drama production:
1. Pluggable VoiceProvider architecture:
   - Default `minimax_speech_26`: MiniMax native Chinese instant voice clone (`v1/voice_clone` +
     `speech-2.6-hd` via `v1/t2a_v2`) with built-in Mandarin polyphone dictionary (`pronunciation_dict`)
     and one-take continuous flowing narration across multi-shot off-camera product montages.
   - Clean extension points (`indextts2`, `volcengine_seed_tts`) for future local-GPU or enterprise
     providers without changing upstream storyboard or assembly callers.
2. Zero-drift frame-locked mastering:
   - Filtergraph-exact `trim=start=..:duration=..,setpts=PTS-STARTPTS` (never `-ss` between two `-i`
     inputs, preventing accidental segment replay bugs).
   - Silence+VO+silence concat with static gain + `alimiter` (never `loudnorm+adelay` on VO tracks).
   - Per-segment `|A - V| <= 0.003s` lock, monotonic `filter_complex concat=v=1:a=1`, and zero-latency
     dialogue/master mixing (pre-normalizing ONLY the BGM track to `-14 LUFS`, mixed at `-10.5 dB`
     with gentle sidechain compression).
3. Automated pre-upload machine QA gates (`verify_master_qa`):
   - Blocks silent VO segments (`mean_volume <= -35 dB`), cumulative A/V drift (`|A - V| > 0.005s`),
     and detects accidental pre-cut flash frames in the tail window of sliced clips via FFmpeg `scenedetect`.
"""
from __future__ import annotations

import json
import re
import secrets
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .runtime_store import RuntimeFault

VOICE_PROVIDER_MINIMAX_26 = "minimax_speech_26"
VOICE_PROVIDER_INDEXTTS2 = "indextts2"
VOICE_PROVIDER_VOLCENGINE = "volcengine_seed_tts"

SUPPORTED_VOICE_PROVIDERS: tuple[str, ...] = (
    VOICE_PROVIDER_MINIMAX_26,
    VOICE_PROVIDER_INDEXTTS2,
    VOICE_PROVIDER_VOLCENGINE,
)

# Battle-tested Mandarin polyphones common in consumer-health & lifestyle commercial scripts.
DEFAULT_MANDARIN_POLYPHONES: tuple[str, ...] = (
    "补给/(bu3)(ji3)",
    "西洋参/(xi1)(yang2)(shen1)",
    "藏药/(zang4)(yao4)",
    "调理/(tiao2)(li3)",
    "重油/(zhong4)(you2)",
    "露面/(lou4)(mian4)",
    "差旅/(chai1)(lv3)",
    "出差/(chu1)(chai1)",
)

MINIMAX_API_ORIGIN = "https://api.minimax.cn"
DEFAULT_FPS = 24
DEFAULT_WIDTH = 768
DEFAULT_HEIGHT = 1344
MAX_SEGMENT_AV_DRIFT_SEC = 0.003
MAX_FINAL_AV_DRIFT_SEC = 0.005
MIN_VO_MEAN_DB = -35.0
MIN_NATIVE_SPEECH_MEAN_DB = -40.0


def build_pronunciation_dict(extra_tones: Sequence[str] | None = None) -> dict[str, list[str]]:
    """Merge default Mandarin polyphone rules with project-specific overrides (deduplicated)."""
    merged: list[str] = []
    seen: set[str] = set()
    for item in (*DEFAULT_MANDARIN_POLYPHONES, *(extra_tones or ())):
        clean = str(item or "").strip()
        if clean and clean not in seen:
            seen.add(clean)
            merged.append(clean)
    return {"tone": merged}


def plan_voice_clone_synthesis(request: Mapping[str, Any]) -> dict[str, Any]:
    """Build a deterministic, zero-billing plan for off-camera VO cloning & synthesis."""
    provider = str(request.get("provider") or VOICE_PROVIDER_MINIMAX_26).strip().lower()
    if provider not in SUPPORTED_VOICE_PROVIDERS:
        raise RuntimeFault(f"VOICE_PROVIDER_UNSUPPORTED:{provider}")

    task_id = str(request.get("task_id", "")).strip()
    speaker_tag = str(request.get("speaker_tag", "")).strip()
    if not task_id or not speaker_tag:
        raise RuntimeFault("VOICE_TASK_AND_SPEAKER_REQUIRED")

    raw_lines = request.get("lines")
    if not isinstance(raw_lines, Mapping) or not raw_lines:
        raise RuntimeFault("VOICE_LINES_REQUIRED")
    lines = {str(k).strip(): str(v).strip() for k, v in raw_lines.items() if str(k).strip() and str(v).strip()}
    if not lines:
        raise RuntimeFault("VOICE_LINES_REQUIRED")

    speed = float(request.get("speed", 1.04))
    if not 0.75 <= speed <= 1.35:
        raise RuntimeFault("VOICE_SPEED_OUT_OF_RANGE")

    pron_dict = build_pronunciation_dict(request.get("extra_polyphones"))
    return {
        "schema": 1,
        "task_id": task_id,
        "speaker_tag": speaker_tag,
        "provider": provider,
        "model": str(request.get("model") or "speech-2.6-hd"),
        "speed": round(speed, 3),
        "sample_rate": int(request.get("sample_rate", 44100)),
        "bitrate": int(request.get("bitrate", 256000)),
        "continuous_flow": bool(request.get("continuous_flow", True)),
        "pronunciation_dict": pron_dict,
        "lines": lines,
        "paid_model_calls": 0,
    }


def _mm_post_json(url: str, key: str, payload: Mapping[str, Any], *, timeout: int = 60) -> dict[str, Any]:
    req = Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read(8 * 1024 * 1024).decode("utf-8", "replace")
    except HTTPError as err:
        raw = err.read(1024 * 1024).decode("utf-8", "replace").replace(key, "[redacted]")
        raise RuntimeFault(f"VOICE_PROVIDER_HTTP_{err.code}:{raw[:200]}") from None
    data = json.loads(raw.replace(key, "[redacted]"))
    if data.get("base_resp", {}).get("status_code") != 0:
        raise RuntimeFault(f"VOICE_PROVIDER_REJECTED:{data.get('base_resp')}")
    return data


def clone_and_synthesize_minimax(
    plan: Mapping[str, Any],
    ref_mp3: Path,
    out_dir: Path,
    api_key: str,
    *,
    existing_voice_id: str | None = None,
    origin: str = MINIMAX_API_ORIGIN,
) -> dict[str, Any]:
    """Clone actor timbre on MiniMax speech-2.6-hd and synthesize all planned Mandarin VO tracks."""
    if not api_key or not api_key.strip():
        raise RuntimeFault("VOICE_PROVIDER_KEY_REQUIRED:MINIMAX_VIDEO_API_KEY")
    key = api_key.strip()
    out_dir.mkdir(parents=True, exist_ok=True)
    voice_id_path = out_dir / "voice_id.txt"
    voice_id = (existing_voice_id or "").strip()
    if not voice_id and voice_id_path.exists():
        voice_id = voice_id_path.read_text(encoding="utf-8").strip()

    if not voice_id:
        if not ref_mp3.is_file() or ref_mp3.stat().st_size < 4000:
            raise RuntimeFault("VOICE_REF_AUDIO_INVALID")
        boundary = "mmvf" + secrets.token_hex(12)
        parts = [
            f'--{boundary}\r\nContent-Disposition: form-data; name="purpose"\r\n\r\nvoice_clone\r\n'.encode(),
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{ref_mp3.name}"\r\nContent-Type: audio/mpeg\r\n\r\n'.encode(),
            ref_mp3.read_bytes(),
            f"\r\n--{boundary}--\r\n".encode(),
        ]
        up_req = Request(
            f"{origin}/v1/files/upload",
            data=b"".join(parts),
            headers={"Authorization": f"Bearer {key}", "Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urlopen(up_req, timeout=60) as resp:
            up_data = json.loads(resp.read(2 * 1024 * 1024).decode("utf-8", "replace"))
        if up_data.get("base_resp", {}).get("status_code") != 0:
            raise RuntimeFault(f"VOICE_UPLOAD_REJECTED:{up_data.get('base_resp')}")
        file_id = up_data["file"]["file_id"]

        safe_tag = re.sub(r"[^a-zA-Z0-9]", "", f"{plan['task_id'][-3:]}{plan['speaker_tag']}")[:14] or "spk"
        voice_id = f"vf{safe_tag}{secrets.token_hex(3)}"
        preview_text = next(iter(plan["lines"].values()))[:60]
        _mm_post_json(
            f"{origin}/v1/voice_clone",
            key,
            {
                "file_id": file_id,
                "voice_id": voice_id,
                "need_noise_reduction": True,
                "need_volume_normalization": True,
                "model": plan["model"],
                "text": preview_text,
            },
        )
        voice_id_path.write_text(voice_id, encoding="utf-8")

    outputs: dict[str, str] = {}
    for filename, text in plan["lines"].items():
        res = _mm_post_json(
            f"{origin}/v1/t2a_v2",
            key,
            {
                "model": plan["model"],
                "text": text,
                "stream": False,
                "voice_setting": {
                    "voice_id": voice_id,
                    "speed": plan["speed"],
                    "vol": 1.0,
                    "pitch": 0,
                },
                "audio_setting": {
                    "sample_rate": plan["sample_rate"],
                    "bitrate": plan["bitrate"],
                    "format": "mp3",
                    "channel": 1,
                },
                "language_boost": "Chinese",
                "pronunciation_dict": plan["pronunciation_dict"],
            },
        )
        out_path = out_dir / filename
        out_path.write_bytes(bytes.fromhex(res["data"]["audio"]))
        outputs[filename] = str(out_path)

    return {
        "provider": VOICE_PROVIDER_MINIMAX_26,
        "model": plan["model"],
        "voice_id": voice_id,
        "outputs": outputs,
        "paid_model_calls": len(outputs),
    }


def synthesize_voice_plan(
    request: Mapping[str, Any],
    ref_mp3: Path,
    out_dir: Path,
    get_key: Callable[[str], str],
    *,
    existing_voice_id: str | None = None,
    providers: Mapping[str, Callable[..., dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Dispatch voice synthesis through the pluggable VoiceProvider registry."""
    plan = plan_voice_clone_synthesis(request)
    provider = plan["provider"]
    if providers is not None and provider in providers:
        return providers[provider](plan, ref_mp3, out_dir, get_key)
    if provider == VOICE_PROVIDER_MINIMAX_26:
        return clone_and_synthesize_minimax(
            plan, ref_mp3, out_dir, get_key("MINIMAX_VIDEO_API_KEY"), existing_voice_id=existing_voice_id
        )
    raise RuntimeFault(f"VOICE_PROVIDER_NOT_CONFIGURED:{provider}")


# ===================== FFmpeg Zero-Drift Mastering & QA =====================


def probe_duration(path: Path, *, ffprobe: str = "ffprobe") -> float:
    out = subprocess.check_output(
        [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        text=True,
    ).strip()
    return float(out)


def probe_stream_durations(path: Path, *, ffprobe: str = "ffprobe") -> tuple[float, float]:
    """Return (video_duration_sec, audio_duration_sec) via ffprobe."""
    out = subprocess.check_output(
        [ffprobe, "-v", "error", "-show_entries", "stream=codec_type,duration", "-of", "csv=p=0", str(path)],
        text=True,
    )
    vd, ad = 0.0, 0.0
    for line in out.strip().splitlines():
        parts = line.split(",")
        if len(parts) >= 2 and parts[1] != "N/A":
            if parts[0] == "video":
                vd = float(parts[1])
            elif parts[0] == "audio":
                ad = float(parts[1])
    return vd, ad


def measure_mean_volume_db(path: Path, *, ffmpeg: str = "ffmpeg") -> float:
    res = subprocess.run([ffmpeg, "-i", str(path), "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True)
    for ln in res.stderr.splitlines():
        if "mean_volume:" in ln:
            return float(ln.split("mean_volume:")[1].split("dB")[0].strip())
    return -91.0


def detect_tail_jump_cut(
    src: Path,
    *,
    ss: float = 0.0,
    target_dur: float,
    tail_window_sec: float = 0.70,
    scene_threshold: float = 0.35,
    ffmpeg: str = "ffmpeg",
) -> float:
    """Detect accidental scene-change flash frames inside the tail window of a sliced shot.

    Returns a safe trimmed duration strictly before any detected tail jump-cut (with 0.08s guard),
    or `target_dur` unchanged if the tail is clean. Prevents 12-13s residual flash-cuts automatically.
    """
    start_probe = max(ss, ss + target_dur - tail_window_sec)
    probe_len = max(0.1, (ss + target_dur) - start_probe)
    res = subprocess.run(
        [
            ffmpeg, "-i", str(src),
            "-vf", f"trim=start={start_probe:.4f}:duration={probe_len:.4f},setpts=PTS-STARTPTS,select='gt(scene,{scene_threshold})',showinfo",
            "-an", "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
    )
    pts_hits: list[float] = []
    for ln in res.stderr.splitlines():
        m = re.search(r"pts_time:([0-9]+(?:\.[0-9]+)?)", ln)
        if m:
            hit = float(m.group(1))
            if hit > 0.04:
                pts_hits.append(hit)
    if not pts_hits:
        return target_dur
    first_flash = min(pts_hits)
    safe_dur = (start_probe - ss) + max(0.0, first_flash - 0.08)
    return max(0.5, min(target_dur, round(safe_dur, 3)))


def lock_segment_av_duration(mov: Path, *, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe") -> tuple[float, float]:
    """Pad or trim audio to match exact quantized video stream duration within 2ms."""
    vd, ad = probe_stream_durations(mov, ffprobe=ffprobe)
    if abs(ad - vd) <= 0.002:
        return vd, ad
    tmp = mov.with_suffix(".locked.mov")
    subprocess.run(
        [
            ffmpeg, "-y", "-i", str(mov), "-c:v", "copy",
            "-af", f"aresample=48000,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS,apad=whole_dur={vd:.6f},atrim=0:{vd:.6f},asetpts=PTS-STARTPTS",
            "-c:a", "pcm_s16le", str(tmp),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    tmp.replace(mov)
    vd2, ad2 = probe_stream_durations(mov, ffprobe=ffprobe)
    if abs(ad2 - vd2) > MAX_SEGMENT_AV_DRIFT_SEC:
        raise RuntimeFault(f"SEGMENT_AV_DRIFT_EXCEEDED:{mov.name}:{ad2 - vd2:+.4f}s")
    return vd2, ad2


@dataclass(frozen=True)
class SegmentQA:
    key: str
    video_dur: float
    audio_dur: float
    mean_db: float
    expect_speech: bool


def evaluate_master_qa(
    segments: Sequence[SegmentQA],
    final_video_dur: float,
    final_audio_dur: float,
) -> dict[str, Any]:
    """Pure deterministic pre-upload QA evaluator — catches silent VO and A/V desync before Feishu upload."""
    violations: list[str] = []
    for seg in segments:
        drift = abs(seg.audio_dur - seg.video_dur)
        if drift > MAX_SEGMENT_AV_DRIFT_SEC:
            violations.append(f"SEG_AV_DRIFT:{seg.key}:{seg.audio_dur - seg.video_dur:+.4f}s")
        if seg.expect_speech and seg.mean_db <= MIN_VO_MEAN_DB:
            violations.append(f"SEG_SPEECH_SILENT:{seg.key}:{seg.mean_db:.1f}dB")

    final_drift = abs(final_audio_dur - final_video_dur)
    if final_drift > MAX_FINAL_AV_DRIFT_SEC:
        violations.append(f"FINAL_AV_DRIFT:{final_audio_dur - final_video_dur:+.4f}s")
    if final_video_dur <= 1.0:
        violations.append(f"FINAL_TOO_SHORT:{final_video_dur:.2f}s")

    return {
        "passed": len(violations) == 0,
        "final_video_dur": round(final_video_dur, 4),
        "final_audio_dur": round(final_audio_dur, 4),
        "final_av_drift_sec": round(final_audio_dur - final_video_dur, 4),
        "segment_count": len(segments),
        "violations": violations,
    }


def mix_bgm_zero_latency(
    raw_concat: Path,
    bgm_src: Path,
    out_wav: Path,
    *,
    total_dur: float,
    bgm_level_db: float = -10.5,
    ffmpeg: str = "ffmpeg",
    ffprobe: str = "ffprobe",
) -> Path:
    """Zero-latency dialogue + pre-normalized BGM master mix (0.000ms lip-sync shift)."""
    bgm_norm = out_wav.with_suffix(".bgm14.wav")
    subprocess.run(
        [
            ffmpeg, "-y", "-i", str(bgm_src),
            "-af", f"aresample=48000,aformat=channel_layouts=stereo,atrim=0:{total_dur:.6f},asetpts=PTS-STARTPTS,loudnorm=I=-14:TP=-1.5:LRA=9",
            "-c:a", "pcm_s16le", str(bgm_norm),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    mean_db = measure_mean_volume_db(raw_concat, ffmpeg=ffmpeg)
    vo_gain = max(-3.0, min(5.0, -17.0 - mean_db))
    fade_st = max(0.0, total_dur - 1.35)
    subprocess.run(
        [
            ffmpeg, "-y", "-i", str(raw_concat), "-i", str(bgm_norm),
            "-filter_complex",
            f"[0:a]highpass=f=75,aresample=48000,aformat=channel_layouts=stereo,volume={vo_gain:+.2f}dB,alimiter=limit=0.89:attack=3:release=40,asplit=2[vo_main][vo_sc];"
            f"[1:a]volume={bgm_level_db:.1f}dB,afade=t=in:st=0:d=0.35,afade=t=out:st={fade_st:.4f}:d=1.35[bgm_lvl];"
            f"[bgm_lvl][vo_sc]sidechaincompress=threshold=0.045:ratio=2.6:attack=30:release=260:makeup=1[bgm_ducked];"
            f"[vo_main][bgm_ducked]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
            f"alimiter=limit=0.89:attack=3:release=50[amix]",
            "-map", "[amix]", "-c:a", "pcm_s16le", str(out_wav),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    bgm_norm.unlink(missing_ok=True)
    _, mad = probe_stream_durations(out_wav, ffprobe=ffprobe)
    if abs(mad - total_dur) > MAX_FINAL_AV_DRIFT_SEC:
        raise RuntimeFault(f"MIX_ZERO_LATENCY_DRIFT:{mad - total_dur:+.4f}s")
    return out_wav
