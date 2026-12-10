#!/usr/bin/env python3
"""audio.py: make a game's music and sound effects with your local ComfyUI.

One file (sprite-tools/audio/<project>/audio.yaml) lists every track and sound with a
description. This script downloads the models once, then generates every missing take:

  music  ACE-Step 1.5 (turbo, all-in-one checkpoint): instrumental tracks from a style
         description, a tempo and a key
  sfx    Stable Audio 3 Small SFX: short sound effects and ambience from a description

and writes, next to the file:
  <id>/take-01.mp3, take-02.mp3 ...   every take is kept
  listen.html                        open it in a browser: every take with a player
  picked/<id>.mp3 + sounds.json      the take in use for each sound (the newest, or `pick: n`),
                                     named for the game, ready to copy into the game's audio folder

    python audio.py download audio/rotline/audio.yaml    fetch models in the background
    python audio.py all      audio/rotline/audio.yaml    wait for models, generate, build
    python audio.py all      audio/rotline/audio.yaml --only pistol music_Z1   one NEW take of these
    python audio.py build    audio/rotline/audio.yaml    listen page and picks only

Usually run from the queue: {"cmd": "pipeline", "config": "audio/rotline/audio.yaml"}
(pipeline.py hands audio files to this script). With "only": ["download"] the job just starts
the model downloads and returns at once.
"""
import argparse, hashlib, html, json, os, shutil, subprocess, sys, time, uuid

HERE = os.path.dirname(os.path.abspath(__file__))

MODELS = {
    'music': {'file': 'ace_step_1.5_turbo_aio.safetensors', 'dir': 'checkpoints', 'gb': 9.34,
              'url': 'https://huggingface.co/Comfy-Org/ace_step_1.5_ComfyUI_files/resolve/main/checkpoints/ace_step_1.5_turbo_aio.safetensors'},
    'sfx': {'file': 'stable_audio_3_small_sfx.safetensors', 'dir': 'checkpoints', 'gb': 2.27,
            'url': 'https://huggingface.co/Comfy-Org/stable-audio-3/resolve/main/checkpoints/stable_audio_3_small_sfx.safetensors'},
    'sfx_text': {'file': 't5gemma_b_b_ul2.safetensors', 'dir': 'text_encoders', 'gb': 1.11,
                 'url': 'https://huggingface.co/Comfy-Org/stable-audio-3/resolve/main/text_encoders/t5gemma_b_b_ul2.safetensors'},
}
NODES = ['TextEncodeAceStepAudio1.5', 'EmptyAceStep1.5LatentAudio', 'ModelSamplingAuraFlow', 'ConditioningZeroOut',
         'EmptyLatentAudio', 'VAEDecodeAudio', 'SaveAudioMP3', 'CLIPLoader', 'CheckpointLoaderSimple', 'KSampler']


def load(path):
    text = open(path, encoding='utf-8').read()
    if path.lower().endswith('.json'):
        d = json.loads(text)
    else:
        import yaml
        d = yaml.safe_load(text)
    d['_path'], d['_dir'] = os.path.abspath(path), os.path.dirname(os.path.abspath(path))
    return d


def is_audio_config(path):
    try:
        d = load(path)
        return isinstance(d, dict) and ('music' in d or 'sfx' in d) and 'pages' not in d
    except Exception:
        return False


def models_dir(cfg):
    return os.path.abspath(cfg.get('models_dir') or os.path.join(HERE, '..', 'models'))


def model_path(cfg, key):
    m = dict(MODELS[key], **(cfg.get('models') or {}).get(key, {}))
    return os.path.join(models_dir(cfg), m['dir'], m['file']), m


def log_to(cfg, name):
    path = os.path.join(cfg['_dir'], name)

    def log(msg):
        line = time.strftime('%H:%M:%S ') + msg
        print(line, flush=True)
        with open(path, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    return log


# ======================================================================== models
def fetch(cfg):
    """Download any missing model, resumable (runs detached, see download())."""
    import urllib.request
    log = log_to(cfg, 'download.log')
    for key in MODELS:
        dest, m = model_path(cfg, key)
        if os.path.exists(dest):
            log(f'have {m["file"]}')
            continue
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        part = dest + '.part'
        for attempt in range(1, 6):
            have = os.path.getsize(part) if os.path.exists(part) else 0
            log(f'downloading {m["file"]} ({m["gb"]} GB) to {os.path.dirname(dest)}' + (f', resuming at {have / 1e9:.2f} GB' if have else ''))
            try:
                req = urllib.request.Request(m['url'], headers={'User-Agent': 'sprite-tools-audio', **({'Range': f'bytes={have}-'} if have else {})})
                with urllib.request.urlopen(req, timeout=60) as r, open(part, 'ab' if have and r.status == 206 else 'wb') as f:
                    last = time.time()
                    while True:
                        chunk = r.read(1 << 22)
                        if not chunk:
                            break
                        f.write(chunk)
                        if time.time() - last > 60:
                            log(f'  {m["file"]}: {f.tell() / 1e9:.2f} GB')
                            last = time.time()
                os.replace(part, dest)
                log(f'done {m["file"]}')
                break
            except Exception as e:
                log(f'  {m["file"]}: {e} (try {attempt} of 5)')
                time.sleep(20 * attempt)
        else:
            log(f'FAILED {m["file"]}; run the download again to resume')
    log('all models present' if all(os.path.exists(model_path(cfg, k)[0]) for k in MODELS) else 'some models missing')


def download(cfg):
    """Start the downloads in a detached process so the queue moves on at once."""
    missing = [k for k in MODELS if not os.path.exists(model_path(cfg, k)[0])]
    log = log_to(cfg, 'download.log')
    if not missing:
        log('all models present')
        return
    args = [sys.executable, os.path.abspath(__file__), '_fetch', cfg['_path']]
    kw = {}
    if os.name == 'nt':
        kw['creationflags'] = 0x00000008 | 0x00000200   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw['start_new_session'] = True
    subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, **kw)
    log(f'started background download of {", ".join(MODELS[k]["file"] for k in missing)}; progress in download.log')


def check_nodes(c, log):
    missing = []
    for n in NODES:
        try:
            if not c.get_json(f'/object_info/{n}'):
                missing.append(n)
        except Exception:
            missing.append(n)
    try:
        types = c.get_json('/object_info/CLIPLoader')['CLIPLoader']['input']['required']['type'][0]
        if 'stable_audio' not in types:
            missing.append('CLIPLoader type stable_audio')
    except Exception:
        pass
    if missing:
        log('This ComfyUI is missing: ' + ', '.join(missing) + '. Update ComfyUI (Comfy Desktop updates itself on restart).')
    return not missing


# ======================================================================== workflows
def music_prompt(cfg, t, seed, prefix):
    m = MODELS['music']['file']
    secs = float(t.get('seconds', 90))
    return {
        'ckpt': {'class_type': 'CheckpointLoaderSimple', 'inputs': {'ckpt_name': m}},
        'shift': {'class_type': 'ModelSamplingAuraFlow', 'inputs': {'model': ['ckpt', 0], 'shift': float(t.get('shift', 3))}},
        'text': {'class_type': 'TextEncodeAceStepAudio1.5', 'inputs': {
            'clip': ['ckpt', 1], 'tags': ' '.join(str(t['tags']).split()), 'lyrics': t.get('lyrics', '[Instrumental]'),
            'seed': seed, 'bpm': int(t.get('bpm', 100)), 'duration': secs, 'timesignature': str(t.get('time', 4)),
            'language': t.get('language', 'en'), 'keyscale': t.get('key', 'E minor'), 'generate_audio_codes': True,
            'cfg_scale': 2.0, 'temperature': 0.85, 'top_p': 0.9, 'top_k': 0, 'min_p': 0.0}},
        'neg': {'class_type': 'ConditioningZeroOut', 'inputs': {'conditioning': ['text', 0]}},
        'latent': {'class_type': 'EmptyAceStep1.5LatentAudio', 'inputs': {'seconds': secs, 'batch_size': 1}},
        'sample': {'class_type': 'KSampler', 'inputs': {'model': ['shift', 0], 'positive': ['text', 0], 'negative': ['neg', 0],
                   'latent_image': ['latent', 0], 'seed': seed, 'steps': 8, 'cfg': 1.0, 'sampler_name': 'euler',
                   'scheduler': 'simple', 'denoise': 1.0}},
        'decode': {'class_type': 'VAEDecodeAudio', 'inputs': {'samples': ['sample', 0], 'vae': ['ckpt', 2]}},
        'save': {'class_type': 'SaveAudioMP3', 'inputs': {'audio': ['decode', 0], 'filename_prefix': prefix, 'quality': 'V0'}},
    }


def sfx_prompt(cfg, t, seed, prefix):
    return {
        'ckpt': {'class_type': 'CheckpointLoaderSimple', 'inputs': {'ckpt_name': MODELS['sfx']['file']}},
        'clip': {'class_type': 'CLIPLoader', 'inputs': {'clip_name': MODELS['sfx_text']['file'], 'type': 'stable_audio', 'device': 'default'}},
        'pos': {'class_type': 'CLIPTextEncode', 'inputs': {'clip': ['clip', 0], 'text': ' '.join(str(t['prompt']).split())}},
        'neg': {'class_type': 'CLIPTextEncode', 'inputs': {'clip': ['clip', 0], 'text': cfg.get('sfx_negative', '')}},
        'latent': {'class_type': 'EmptyLatentAudio', 'inputs': {'seconds': max(1.0, float(t.get('seconds', 2))), 'batch_size': 1}},
        'sample': {'class_type': 'KSampler', 'inputs': {'model': ['ckpt', 0], 'positive': ['pos', 0], 'negative': ['neg', 0],
                   'latent_image': ['latent', 0], 'seed': seed, 'steps': int(cfg.get('sfx_steps', 8)), 'cfg': float(cfg.get('sfx_cfg', 1.0)),
                   'sampler_name': 'lcm', 'scheduler': 'simple', 'denoise': 1.0}},
        'decode': {'class_type': 'VAEDecodeAudio', 'inputs': {'samples': ['sample', 0], 'vae': ['ckpt', 2]}},
        'save': {'class_type': 'SaveAudioMP3', 'inputs': {'audio': ['decode', 0], 'filename_prefix': prefix, 'quality': 'V0'}},
    }


def items(cfg):
    return [('music', t) for t in cfg.get('music') or []] + [('sfx', t) for t in cfg.get('sfx') or []]


def takes(cfg, sid):
    d = os.path.join(cfg['_dir'], sid)
    return sorted(f for f in os.listdir(d) if f.startswith('take-') and f.endswith('.mp3')) if os.path.isdir(d) else []


def generate(cfg, url=None, only=None, extra=1, wait_models=10800):
    log = log_to(cfg, 'audio.log')
    want = []
    for kind, t in items(cfg):
        have = len(takes(cfg, t['id']))
        if only:
            if t['id'] in only:
                want += [(kind, t, have + i + 1) for i in range(extra)]
        else:
            need = int(t.get('takes', (cfg.get('takes') or {}).get(kind, 1))) - have
            want += [(kind, t, have + i + 1) for i in range(max(0, need))]
    if not want:
        log('Every sound has its takes. Nothing to generate.')
        return True
    kinds = {k for k, _, _ in want}
    needed = ['music'] if 'music' in kinds else []
    needed += ['sfx', 'sfx_text'] if 'sfx' in kinds else []
    start = time.time()
    while [k for k in needed if not os.path.exists(model_path(cfg, k)[0])]:
        missing = [MODELS[k]['file'] for k in needed if not os.path.exists(model_path(cfg, k)[0])]
        if time.time() - start > wait_models:
            log('Gave up waiting for models: ' + ', '.join(missing))
            return False
        if time.time() - start < 1:
            download(cfg)
            log('Waiting for models: ' + ', '.join(missing))
        time.sleep(30)
    sys.path.insert(0, HERE)
    import comfy
    c = comfy.find_server(url)
    if not check_nodes(c, log):
        return False
    if os.name == 'nt':
        try:
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)
        except Exception:
            pass
    slug = cfg.get('project', 'game')
    client = uuid.uuid4().hex
    ok, done = True, 0
    nm = sum(1 for k, _, _ in want if k == 'music')
    log(f'Generating {len(want)} take(s): {nm} music, {len(want) - nm} sound effects')
    # music first, then sfx, so each model loads once
    for kind, t, n in sorted(want, key=lambda w: w[0] != 'music'):
        seed = int(hashlib.sha1(f"{slug}|{t['id']}|{n}|{t.get('seed', 0)}".encode()).hexdigest()[:8], 16)
        prompt = (music_prompt if kind == 'music' else sfx_prompt)(cfg, t, seed, f"{slug}-audio/{t['id']}")
        t0 = time.time()
        try:
            pid = c.post_json('/prompt', {'prompt': prompt, 'client_id': client})['prompt_id']
            entry = None
            while time.time() - t0 < 1800:
                try:
                    entry = c.get_json(f'/history/{pid}').get(pid)
                except Exception as e:   # ComfyUI busy or a network blip: try again shortly
                    log(f"(ComfyUI didn't answer: {e}; retrying)")
                    time.sleep(10)
                    continue
                if entry:
                    break
                time.sleep(2)
            outs = [a for o in ((entry or {}).get('outputs') or {}).values() for a in o.get('audio', []) + o.get('images', [])]
            if not outs:
                ok = False
                log(f"! {t['id']} take {n} failed: {json.dumps(((entry or {}).get('status') or {}).get('messages', []))[:500]}")
                continue
            dest = os.path.join(cfg['_dir'], t['id'], f'take-{n:02d}.mp3')
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            for attempt in range(5):
                try:
                    c.download(outs[0]['filename'], outs[0].get('subfolder', ''), outs[0].get('type', 'output'), dest)
                    break
                except Exception as e:
                    log(f"(download of {t['id']} failed: {e}; retrying)")
                    time.sleep(10)
            meta = os.path.join(cfg['_dir'], t['id'], 'takes.json')
            m = json.load(open(meta)) if os.path.exists(meta) else {}
            m[str(n)] = {'seed': seed, 'description': t.get('tags') or t.get('prompt'), 'made': time.strftime('%Y-%m-%d %H:%M')}
            json.dump(m, open(meta, 'w'), indent=1)
            done += 1
            log(f"Done {t['id']} take {n} ({done}/{len(want)}, {time.time() - t0:.0f} s)")
        except Exception as e:
            ok = False
            log(f"! {t['id']} take {n}: {e}")
    return ok


# ======================================================================== clean-up
def read_audio(path):
    """Decode any audio file to float32 stereo samples (n, 2) and its sample rate."""
    import av, numpy as np
    with av.open(path) as f:
        s = f.streams.audio[0]
        rate = s.rate or 44100
        res = av.AudioResampler(format='flt', layout='stereo', rate=rate)
        chunks = []
        for fr in f.decode(s):
            for r in res.resample(fr):
                chunks.append(r.to_ndarray().reshape(-1, 2))
        for r in res.resample(None):
            chunks.append(r.to_ndarray().reshape(-1, 2))
    return np.concatenate(chunks).astype('float32'), rate


def write_mp3(path, x, rate):
    """Encode (n, 2) float samples to MP3 the way ComfyUI's own SaveAudioMP3 does (V0)."""
    import av, numpy as np
    out = av.open(path, mode='w', format='mp3')
    st = out.add_stream('libmp3lame', rate=rate, layout='stereo')
    try:
        st.codec_context.qscale = 1
    except Exception:
        st.bit_rate = 256000
    frame = av.AudioFrame.from_ndarray(np.ascontiguousarray(x, dtype='float32').reshape(1, -1), format='flt', layout='stereo')
    frame.sample_rate, frame.pts = rate, 0
    out.mux(st.encode(frame))
    out.mux(st.encode(None))
    out.close()


def clean(src, dst, kind, t, cfg):
    """Game-ready copy of a take. Sound effects: trim the silence, short fades, even loudness.
    Music: trim, crossfade the end into the start so it loops without a seam, peak at -1 dB.
    Returns a short note for the log."""
    import numpy as np
    x, rate = read_audio(src)
    db = lambda v: 20 * np.log10(max(float(v), 1e-9))
    amp = np.abs(x).max(axis=1)
    peak = amp.max() if len(amp) else 0
    if peak < 1e-5:
        shutil.copyfile(src, dst)
        return 'silent, copied as is'
    thr = max(peak * 10 ** ((-40 if kind == 'sfx' else -50) / 20), 10 ** (-65 / 20))
    loud = np.where(amp > thr)[0]
    a = max(0, loud[0] - int(.01 * rate))
    b = min(len(x), loud[-1] + int((.08 if kind == 'sfx' else .3) * rate))
    trimmed = (a + len(x) - b) / rate
    x = x[a:b].copy()
    note = f'trimmed {trimmed:.2f} s'
    if kind == 'music':
        n = int(float(t.get('loop_crossfade', cfg.get('loop_crossfade', 4))) * rate)
        if n > 0 and len(x) > 4 * n:
            f = np.linspace(0, 1, n, dtype='float32')[:, None]
            head, tail = x[:n].copy(), x[-n:]
            x = x[:-n]
            x[:n] = head * np.sqrt(f) + tail * np.sqrt(1 - f)   # equal-power: the end flows into the start
            note += f', loop crossfade {n / rate:.0f} s'
        gain = 10 ** (-1 / 20) / max(np.abs(x).max(), 1e-9)
    else:
        fi, fo = int(.003 * rate), int(.04 * rate)
        if len(x) > fi + fo:
            x[:fi] *= np.linspace(0, 1, fi, dtype='float32')[:, None]
            x[-fo:] *= np.linspace(1, 0, fo, dtype='float32')[:, None]
        rms = float(np.sqrt(np.mean(x ** 2)))
        target = 10 ** (float(cfg.get('sfx_loudness_db', -16)) / 20)
        gain = min(target / max(rms, 1e-9), 10 ** (-1 / 20) / max(np.abs(x).max(), 1e-9), 10 ** (36 / 20))
    x = np.clip(x * gain, -1, 1)
    write_mp3(dst, x, rate)
    return note + f', {db(gain):+.1f} dB, {len(x) / rate:.2f} s'


# ======================================================================== listen page and picks
def build(cfg):
    d = cfg['_dir']
    picked = os.path.join(d, 'picked')
    os.makedirs(picked, exist_ok=True)
    folder = cfg.get('game_folder', 'audio')
    sounds, rows, notes = {}, {'music': [], 'sfx': []}, []
    for kind, t in items(cfg):
        tk = takes(cfg, t['id'])
        use = None
        if tk:
            use = f"take-{int(t['pick']):02d}.mp3" if t.get('pick') and f"take-{int(t['pick']):02d}.mp3" in tk else tk[-1]
            src, dst = os.path.join(d, t['id'], use), os.path.join(picked, f"{t['id']}.mp3")
            stamp = os.path.join(picked, f".{t['id']}.src")
            key = f"{use}|{os.path.getmtime(src)}|{t.get('clean', True)}|{t.get('loop_crossfade', cfg.get('loop_crossfade', 4))}|{cfg.get('sfx_loudness_db', -16)}"
            if not (os.path.exists(dst) and os.path.exists(stamp) and open(stamp).read() == key):
                note = 'copied as is'
                if t.get('clean', cfg.get('clean', True)):
                    try:
                        note = clean(src, dst, kind, t, cfg)
                    except Exception as e:
                        shutil.copyfile(src, dst)
                        note = f'clean-up failed ({e}); copied as is'
                else:
                    shutil.copyfile(src, dst)
                open(stamp, 'w').write(key)
                notes.append(f"{t['id']} ({use}): {note}")
            sounds[t.get('game_key', t['id'])] = f"{folder}/{t['id']}.mp3"
        game = (f'<div class="take game"><b>game</b><audio controls preload="none" src="picked/{t["id"]}.mp3"></audio></div>'
                if use else '')
        players = game + ''.join(
            f'<div class="take{" use" if f == use else ""}"><b>{int(f[5:7])}</b><audio controls preload="none" src="{t["id"]}/{f}"></audio></div>'
            for f in tk) or '<i>not made yet</i>'
        desc = t.get('tags') or t.get('prompt', '')
        extra = f" &middot; {t.get('bpm')} bpm, {t.get('key')}" if kind == 'music' else ''
        rows[kind].append(f'<tr><td class="id">{html.escape(t["id"])}<small>{t.get("seconds", "")} s{extra}</small></td>'
                          f'<td>{players}<p>{html.escape(" ".join(str(desc).split()))}</p></td></tr>')
    json.dump(sounds, open(os.path.join(d, 'sounds.json'), 'w'), indent=1)
    if notes:
        log = log_to(cfg, 'audio.log')
        for n in notes:
            log('cleaned ' + n)
    if cfg.get('install_to'):
        dest = os.path.normpath(os.path.join(d, cfg['install_to']))
        if os.path.isdir(os.path.dirname(dest)):
            os.makedirs(dest, exist_ok=True)
            for f in os.listdir(picked):
                if f.endswith('.mp3'):
                    shutil.copyfile(os.path.join(picked, f), os.path.join(dest, f))
            game_json = os.path.join(dest, 'sounds.json')
            merged = {}
            try:
                merged = json.load(open(game_json, encoding='utf-8'))
            except Exception:
                pass
            merged.update(sounds)
            json.dump(merged, open(game_json, 'w', encoding='utf-8'), indent=1)
            print(f'Installed {len(sounds)} sounds into {dest}')
        else:
            print(f'install_to folder not found: {dest}')
    title = html.escape(str(cfg.get('title', cfg.get('project', 'Audio'))))
    page = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>{title}: listen</title><style>
body{{font:15px system-ui,sans-serif;background:#141216;color:#eee;margin:24px;max-width:1100px}}
h1{{font-size:24px}} h2{{margin-top:32px;color:#ff9a2e}} table{{border-collapse:collapse;width:100%}}
td{{border-top:1px solid #333;padding:10px 8px;vertical-align:top}} td.id{{width:170px;font-weight:600}}
small{{display:block;color:#999;font-weight:400}} p{{color:#aaa;margin:6px 0 0;font-size:13px}}
.take{{display:inline-flex;align-items:center;gap:6px;margin:0 14px 6px 0;padding:4px 8px;border-radius:8px;background:#222}}
.take.use{{outline:2px solid #3bff6a}} .take.game{{background:#2a2412;outline:2px solid #ff9a2e}} audio{{height:32px}}
</style></head><body><h1>{title}</h1>
<p>Every take of every sound. The green one is in use (the newest, unless audio.yaml says <code>pick: n</code>).
The orange <b>game</b> player is that take after clean-up (silence trimmed, loudness evened out, music looped):
that is the file in <code>picked/</code> that the game plays.</p>
<h2>Music</h2><table>{''.join(rows['music'])}</table><h2>Sound effects</h2><table>{''.join(rows['sfx'])}</table></body></html>"""
    open(os.path.join(d, 'listen.html'), 'w', encoding='utf-8').write(page)
    print(f"Built listen.html, picked/ ({len(sounds)} sounds) and sounds.json in {d}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('action', choices=['download', 'all', 'generate', 'build', '_fetch'])
    ap.add_argument('config')
    ap.add_argument('--url')
    ap.add_argument('--only', nargs='+')
    ap.add_argument('--takes', type=int, default=1)
    a = ap.parse_args(argv)
    cfg = load(a.config)
    if a.action == '_fetch':
        fetch(cfg); return 0
    if a.action == 'download' or (a.only == ['download']):
        download(cfg); return 0
    ok = True
    if a.action in ('all', 'generate'):
        ok = generate(cfg, a.url, a.only, a.takes)
    if a.action in ('all', 'build'):
        build(cfg)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
