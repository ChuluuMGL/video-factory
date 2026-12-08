"""Execution-host music providers. Each output directory is one durable submission."""
import hashlib
import json
from pathlib import Path
from urllib.request import Request, ProxyHandler, build_opener

from .h3_provider import NoRedirect
from .runtime_store import RuntimeFault, fingerprint
from .short_drama_feishu import BGM_MODE_OVERRIDE, plan_bgm_track


def elevenlabs(plan, key):
    prompt = 'Instrumental underscore for dialogue. ' + ' '.join(
        f"{s['start_ms']}-{s['end_ms']} ms: {s['mood']}." for s in plan['emotional_arc'])
    if len(prompt) > 4100:
        raise RuntimeFault('BGM_PROMPT_TOO_LONG')
    body = {'prompt': prompt, 'music_length_ms': plan['target_duration_ms'], 'force_instrumental': True}
    request = Request('https://api.elevenlabs.io/v1/music?output_format=mp3_44100_128',
                      data=json.dumps(body).encode(), headers={'xi-api-key': key, 'Content-Type': 'application/json'})
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=300) as response:
            if response.status != 200 or response.headers.get_content_type() != 'audio/mpeg':
                raise ValueError()
            audio = response.read(16 * 1024 * 1024 + 1)
            if not audio or len(audio) > 16 * 1024 * 1024: raise ValueError()
            return audio
    except Exception:
        raise RuntimeFault('BGM_SUBMISSION_UNKNOWN_RECONCILE') from None


def render(request, base, out_dir, approval, get_key, providers=None):
    plan = plan_bgm_track(request, base_dir=base)
    digest = fingerprint(plan)
    override = plan['mode'] == BGM_MODE_OVERRIDE
    if not override:
        if approval != digest:
            raise RuntimeFault('BGM_EXACT_PLAN_APPROVAL_REQUIRED')
        registry = providers if providers is not None else {'elevenlabs_music': elevenlabs}
        provider = registry.get(plan['provider_profile'])
        if provider is None: raise RuntimeFault('BGM_OFFICIAL_PROVIDER_UNKNOWN')
        key = get_key()
        if not key: raise RuntimeFault('BGM_PROVIDER_KEY_REQUIRED')
    # Exclusive intent survives lost responses/process restarts. No implicit retry.
    out_dir.mkdir(parents=True, exist_ok=True)
    receipt_path = out_dir / 'music_receipt.json'
    if receipt_path.exists():
        receipt = json.loads(receipt_path.read_text())
        if (receipt['plan_sha256'] == digest and
                hashlib.sha256((out_dir / receipt['filename']).read_bytes()).hexdigest() == receipt['sha256']):
            return receipt
        raise RuntimeFault('BGM_OUTPUT_CONFLICT')
    with (out_dir / 'music_intent.json').open('x') as f:
        json.dump({'plan_sha256': digest, 'mode': plan['mode']}, f)
    if override:
        source = base / request['override_audio_path']
        audio = source.read_bytes()
        if hashlib.sha256(audio).hexdigest() != plan['sha256']: raise RuntimeFault('BGM_OVERRIDE_CHANGED')
        filename = 'music' + source.suffix.lower()
    else:
        audio = provider(plan, key)
        filename = 'music.mp3'
    with (out_dir / filename).open('xb') as f: f.write(audio)
    receipt = {'plan_sha256': digest, 'mode': plan['mode'], 'filename': filename,
               'paid_model_calls': int(not override), 'sha256': hashlib.sha256(audio).hexdigest(),
               'commercial_rights_cleared': plan['commercial_rights_cleared']}
    temp = out_dir / 'music_receipt.tmp'
    temp.write_text(json.dumps(receipt))
    temp.replace(receipt_path)
    return receipt
