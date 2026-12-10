#!/usr/bin/env python3
"""Unattended full-game sprite run: generate every AI job of a game's asset manifest with a
local ComfyUI, clean the results into the game's frames, and build its high-res set.

Built for Rotline-style repos (assets/manifest.json with jobs, prompts and output paths,
a .gpl palette, tools/check-assets.mjs, tools/hd-match.mjs, tools/build-hd.mjs), working on
a separate test clone so the real repo is never touched.

    python pipeline.py --config rotline-full.json [--only <job> ...] [--limit N]
                       [--skip-finalize] [--url http://127.0.0.1:8188]

Resumable: a job whose raw image already exists is not generated again. Progress goes to
<out>/progress.json and <out>/pipeline.log; the final summary to <out>/summary.json and
<out>/report/ (contact sheets per category). Keeps Windows awake while it runs.
"""
import argparse
import glob
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import time
import traceback
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from PIL import Image  # noqa: E402
import comfy  # noqa: E402
from pixel_clean import block_downscale, cutout, find_segments, lock_palette  # noqa: E402

BOTTOM_ANCHORED = {"enemies", "bosses", "pickups", "props", "weapons"}
FIT = []          # palette-fit distances of the frames being processed (OKLab, lower is better)
USE_LAB = [True]  # perceptual palette lock (config "palette_match": "oklab" | "rgb")
EYE_GLOW = {"enemies", "bosses"}


# ---------------------------------------------------------------- helpers
class Run:
    def __init__(self, cfg, args):
        self.cfg = cfg
        self.args = args
        self.repo = cfg["repo"]
        self.out = cfg["out"]
        os.makedirs(os.path.join(self.out, "raw"), exist_ok=True)
        self.log_path = os.path.join(self.out, "pipeline.log")
        self.progress_path = os.path.join(self.out, "progress.json")
        self.progress = json.load(open(self.progress_path)) if os.path.exists(self.progress_path) else {"jobs": {}}
        self.manifest = json.load(open(os.path.join(self.repo, "assets", "manifest.json"), encoding="utf-8"))
        self.palette, self.names = self.load_gpl(os.path.join(self.repo, cfg.get("palette", "assets/palette/rotline.gpl")))
        glow_prefix = cfg.get("glow_ramp", "x")
        self.pal_noglow = [c for c, n in zip(self.palette, self.names) if not n.startswith(glow_prefix)]
        self.eye = tuple(int(cfg.get("eye_colour", "#3BFF6A").lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
        self.workflow = json.load(open(cfg["workflow"], encoding="utf-8"))
        self.server = None
        self.refs = {r["id"]: r for r in self.manifest.get("references", [])}
        self.anchor = {}      # chain key -> first raw made this run (second reference for the rest)
        self.backed_up = set()

    def log(self, msg):
        line = time.strftime("%H:%M:%S ") + msg
        print(line, flush=True)
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")

    def save_progress(self):
        tmp = self.progress_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.progress, f, indent=1)
        os.replace(tmp, self.progress_path)

    @staticmethod
    def load_gpl(path):
        cols, names = [], []
        for line in open(path, encoding="utf-8"):
            parts = line.split()
            if len(parts) >= 4 and all(p.isdigit() for p in parts[:3]):
                cols.append(tuple(int(p) for p in parts[:3]))
                names.append(parts[3])
        return cols, names


def keep_awake(on=True):
    if os.name != "nt":
        return
    try:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))
    except Exception:
        pass


def job_seed(name):
    return int(hashlib.sha1(name.encode()).hexdigest()[:8], 16) % 1_000_000


def gen_size(canvas, frames, strip, target=1.1e6):
    cw, ch = canvas
    aspect = (cw * (frames if strip else 1)) / ch
    h = math.sqrt(target / aspect)
    h = max(384, min(1536, h))
    w = aspect * h
    if w > 3072:
        w, h = 3072, max(256, 3072 / aspect)
    return int(round(w / 16) * 16), int(round(h / 16) * 16)


def raw_name(job):
    return (job["state"] or "main") + ".png"


# ---------------------------------------------------------------- generation
def generate_text(run, asset, job, dest):
    if run.server is None:
        run.server = comfy.find_server(run.args.url)
    strip = job["frames"] > 1 and "sprite sheet of" in job["prompt"]
    w, h = gen_size(asset["canvas"], job["frames"], strip)
    seed = job_seed(job["job"])
    row = {"name": job["job"].replace(":", "_"), "prompt": job["prompt"], "negative": job.get("negative", ""),
           "width": w, "height": h}
    bible = {"game": run.cfg.get("game", "game"), "seeds": [seed, seed], "batch": 1, "generate_at": [w, h]}
    _, jobs = comfy.build_jobs(bible, "", run.workflow, [row])
    res = run.server.post_json("/prompt", {"prompt": jobs[0]["workflow"], "client_id": uuid.uuid4().hex})
    pid = res["prompt_id"]
    deadline = time.time() + run.cfg.get("job_timeout", 900)
    while time.time() < deadline:
        entry = run.server.get_json(f"/history/{pid}").get(pid)
        if entry:
            status = (entry.get("status") or {}).get("status_str")
            for out in (entry.get("outputs") or {}).values():
                for img in out.get("images", []):
                    if img.get("type") == "output":
                        os.makedirs(os.path.dirname(dest), exist_ok=True)
                        run.server.download(img["filename"], img.get("subfolder", ""), "output", dest + ".part")
                        os.replace(dest + ".part", dest)
                        return {"seed": seed, "size": [w, h], "prompt_id": pid}
            raise RuntimeError(f"ComfyUI finished with status {status} and no image")
        time.sleep(1.5)
    raise RuntimeError("timed out waiting for ComfyUI")


# ---------------------------------------------------------------- reference-based generation
EDIT_FILES = {  # FLUX.2 [klein] 4B distilled: text-to-image and multi-reference editing (Apache 2.0)
    "unet": ("diffusion_models", "flux-2-klein-4b-fp8.safetensors"),
    "clip": ("text_encoders", "qwen_3_4b.safetensors"),
    "vae": ("vae", "flux2-vae.safetensors"),
}
EDIT_URLS = {
    "unet": ("https://huggingface.co/black-forest-labs/FLUX.2-klein-4b-fp8/resolve/main/flux-2-klein-4b-fp8.safetensors", 4.07),
    "clip": ("https://huggingface.co/Comfy-Org/flux2-klein-4B/resolve/main/split_files/text_encoders/qwen_3_4b.safetensors", 8.04),
    "vae": ("https://huggingface.co/Comfy-Org/flux2-dev/resolve/main/split_files/vae/flux2-vae.safetensors", 0.34),
}


def start_edit_download(run):
    import models
    lst = [{"dir": d, "file": f, "url": EDIT_URLS[k][0], "gb": EDIT_URLS[k][1]} for k, (d, f) in EDIT_FILES.items()]
    lst += run.cfg.get("downloads", [])   # extra files (LoRAs and the like) listed in the config
    log = os.path.join(run.out, "download.log")
    if models.start(lst, models_dir(run), log):
        run.log("Started background download of the FLUX.2 [klein] 4B files; progress in " + log)
    else:
        run.log("FLUX.2 [klein] 4B files already present")


EDIT_PREFIX = {
    "default": "Image 1 is the reference sheet: draw exactly this character, with the same design, face, "
               "clothes, colours and proportions.",
    "weapons": "Image 1 shows the player's hands holding this weapon in first-person view: keep exactly the same "
               "weapon, gloves, tape, angle, foreshortening and size, the barrel pointing straight ahead into the screen, "
               "never up at the sky.",
    "ui": "Image 1 is the reference portrait: draw exactly this person, the same face, head, scar and bandana.",
}
EDIT_CHAIN = (" Image 2 is the same subject in another animation of this sprite: match its design, size on "
              "the canvas, framing and colours exactly.")


def models_dir(run):
    return os.path.normpath(run.cfg.get("models_dir") or os.path.join(HERE, "..", "models"))


QWEN_FILES = {  # Qwen-Image-Edit-2511 (20B, Apache 2.0) with the 4-step Lightning LoRA: about 20 s an image on 8 GB
    "unet": ("diffusion_models", "qwen_image_edit_2511_int8_convrot.safetensors"),
    "clip": ("text_encoders", "qwen_2.5_vl_7b_fp8_scaled.safetensors"),
    "vae": ("vae", "qwen_image_vae.safetensors"),
    "lightning": ("loras", "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors"),
}
SPRITELY_LORA = "spritely_sheet_v5.safetensors"
QWEN_2509 = {  # the release Spritely was trained on; same int8 format, so the same speed
    "unet": ("diffusion_models", "qwen_image_edit_2509_int8_convrot.safetensors"),
    "lightning": ("loras", "Qwen-Image-Edit-2509-Lightning-4steps-V1.0-bf16.safetensors"),
}


def edit_model(run):
    return run.cfg.get("edit_model", "klein")


def wait_for_edit_models(run, limit=4 * 3600):
    start = time.time()
    files = dict(QWEN_FILES if edit_model(run) == "qwen" else EDIT_FILES)
    if run.cfg.get("spritely") and str(run.cfg.get("spritely_model", "2511")) == "2509":
        files.update({"unet2509": QWEN_2509["unet"], "lightning2509": QWEN_2509["lightning"]})
    while True:
        missing = [f for d, f in files.values() if not os.path.exists(os.path.join(models_dir(run), d, f))]
        if not missing:
            return
        if time.time() - start > limit:
            raise RuntimeError("models never arrived: " + ", ".join(missing))
        if time.time() - start < 1:
            run.log("Waiting for models: " + ", ".join(missing))
        time.sleep(30)


def chain_key(run, asset, job):
    if job.get("reference") in run.cfg.get("chain_by_reference", []):
        return "ref:" + job["reference"]
    return "asset:" + asset["id"]


def ensure_reference(run, ref_id):
    """The reference sheet for a job, made once with the text-to-image workflow."""
    path = os.path.join(run.repo, "art-source", "references", ref_id + ".png")
    if os.path.exists(path):
        return path
    ref = run.refs.get(ref_id)
    if not ref:
        raise RuntimeError(f"reference {ref_id} is not in the manifest")
    size = (1216, 832) if ref_id.startswith("wpn") else (1024, 1024)
    fake_asset = {"canvas": list(size), "category": "references"}
    fake_job = {"job": ref_id, "prompt": ref["prompt"], "negative": ref.get("negative", ""), "frames": 1, "state": None}
    generate_text(run, fake_asset, fake_job, path)
    run.log(f"made reference {ref_id}")
    return path


def upload_refs(run, refs, prefix_name):
    up = []
    for r in refs:
        tmp = os.path.join(run.out, "upload", f"{prefix_name}__ref{len(up)}_{os.path.basename(os.path.dirname(r))}_{os.path.basename(r)}")
        os.makedirs(os.path.dirname(tmp), exist_ok=True)
        if run.cfg.get("palette_lock_references", True) and not r.endswith("swatch.png"):
            palette_locked_copy(run, r, tmp)
        else:
            shutil.copy(r, tmp)
        up.append(run.server.upload_image(tmp))
    return up


def qwen_model_chain(wf, loras, lightning=True, cfgnorm=True, shift=3.1):
    """UNET -> extra LoRAs -> shift -> CFGNorm -> Lightning; returns the model output."""
    wf["unet"] = {"class_type": "UNETLoader", "inputs": {"unet_name": QWEN_FILES["unet"][1], "weight_dtype": "default"}}
    m = ["unet", 0]
    for i, (name, strength) in enumerate(loras):
        wf[f"lora{i}"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": m, "lora_name": name, "strength_model": float(strength)}}
        m = [f"lora{i}", 0]
    wf["shift"] = {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": m, "shift": shift}}
    m = ["shift", 0]
    if cfgnorm:
        wf["cfgnorm"] = {"class_type": "CFGNorm", "inputs": {"model": m, "strength": 1.0}}
        m = ["cfgnorm", 0]
    if lightning:
        wf["fast"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": m, "lora_name": QWEN_FILES["lightning"][1], "strength_model": 1.0}}
        m = ["fast", 0]
    return m


def edit_prompt_qwen(run, text, refs, w, h, seed, prefix_name):
    """The same edit as edit_prompt, on Qwen-Image-Edit-2511 (up to 3 reference pictures)."""
    import re
    refs = refs[:3]
    up = upload_refs(run, refs, prefix_name)
    text = re.sub(r"\b[Ii]mage (\d)", lambda mm: "Picture " + mm.group(1), text)   # Qwen's own name for inputs
    wf = {
        "clip": {"class_type": "CLIPLoader", "inputs": {"clip_name": QWEN_FILES["clip"][1], "type": "qwen_image", "device": "default"}},
        "vae": {"class_type": "VAELoader", "inputs": {"vae_name": QWEN_FILES["vae"][1]}},
    }
    model = qwen_model_chain(wf, run.cfg.get("qwen_loras", []))
    imgs = {}
    for i, name in enumerate(up):
        wf[f"load{i}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
        wf[f"scale{i}"] = {"class_type": "ImageScaleToTotalPixels", "inputs": {
            "image": [f"load{i}", 0], "upscale_method": "nearest-exact", "megapixels": 1.0, "resolution_steps": 1}}
        imgs[f"image{i + 1}"] = [f"scale{i}", 0]
    wf["pos"] = {"class_type": "TextEncodeQwenImageEditPlus", "inputs": {"clip": ["clip", 0], "vae": ["vae", 0], "prompt": text, **imgs}}
    wf["neg"] = {"class_type": "TextEncodeQwenImageEditPlus", "inputs": {"clip": ["clip", 0], "vae": ["vae", 0], "prompt": "", **imgs}}
    wf["posm"] = {"class_type": "FluxKontextMultiReferenceLatentMethod", "inputs": {"conditioning": ["pos", 0], "reference_latents_method": "index_timestep_zero"}}
    wf["negm"] = {"class_type": "FluxKontextMultiReferenceLatentMethod", "inputs": {"conditioning": ["neg", 0], "reference_latents_method": "index_timestep_zero"}}
    wf.update({
        "latent": {"class_type": "EmptySD3LatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
        "sample": {"class_type": "KSampler", "inputs": {"model": model, "positive": ["posm", 0], "negative": ["negm", 0],
                   "latent_image": ["latent", 0], "seed": seed, "steps": int(run.cfg.get("qwen_steps", 4)), "cfg": 1.0,
                   "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
        "decode": {"class_type": "VAEDecode", "inputs": {"samples": ["sample", 0], "vae": ["vae", 0]}},
        "save": {"class_type": "SaveImage", "inputs": {"images": ["decode", 0],
                 "filename_prefix": f"{run.cfg.get('game', 'game')}-qwen/{prefix_name}"}},
    })
    return wf


def edit_prompt(run, wf_text, refs, w, h, seed, prefix_name):
    if edit_model(run) == "qwen":
        return edit_prompt_qwen(run, wf_text, refs, w, h, seed, prefix_name)
    up = []
    for r in refs:   # upload under a unique name: many raws share names like idle.png
        tmp = os.path.join(run.out, "upload", f"{prefix_name}__ref{len(up)}_{os.path.basename(os.path.dirname(r))}_{os.path.basename(r)}")
        os.makedirs(os.path.dirname(tmp), exist_ok=True)
        if run.cfg.get("palette_lock_references", True) and not r.endswith("swatch.png"):
            palette_locked_copy(run, r, tmp)   # the model copies colours from what it is shown
        else:
            shutil.copy(r, tmp)
        up.append(run.server.upload_image(tmp))
    wf = {
        "unet": {"class_type": "UNETLoader", "inputs": {"unet_name": EDIT_FILES["unet"][1], "weight_dtype": "default"}},
        "clip": {"class_type": "CLIPLoader", "inputs": {"clip_name": EDIT_FILES["clip"][1], "type": "flux2", "device": "default"}},
        "vae": {"class_type": "VAELoader", "inputs": {"vae_name": EDIT_FILES["vae"][1]}},
        "pos": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["clip", 0], "text": wf_text}},
        "neg": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["pos", 0]}},
    }
    pos, neg = ["pos", 0], ["neg", 0]
    for i, name in enumerate(up):
        wf[f"load{i}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
        wf[f"scale{i}"] = {"class_type": "ImageScaleToTotalPixels", "inputs": {
            "image": [f"load{i}", 0], "upscale_method": "nearest-exact", "megapixels": 1.0, "resolution_steps": 1}}
        wf[f"enc{i}"] = {"class_type": "VAEEncode", "inputs": {"pixels": [f"scale{i}", 0], "vae": ["vae", 0]}}
        wf[f"rp{i}"] = {"class_type": "ReferenceLatent", "inputs": {"conditioning": pos, "latent": [f"enc{i}", 0]}}
        wf[f"rn{i}"] = {"class_type": "ReferenceLatent", "inputs": {"conditioning": neg, "latent": [f"enc{i}", 0]}}
        pos, neg = [f"rp{i}", 0], [f"rn{i}", 0]
    wf.update({
        "latent": {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
        "sched": {"class_type": "Flux2Scheduler", "inputs": {"steps": int(run.cfg.get("edit_steps", 4)), "width": w, "height": h}},
        "noise": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
        "sampler": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
        "guider": {"class_type": "CFGGuider", "inputs": {"model": ["unet", 0], "positive": pos, "negative": neg, "cfg": 1.0}},
        "sample": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["noise", 0], "guider": ["guider", 0],
                   "sampler": ["sampler", 0], "sigmas": ["sched", 0], "latent_image": ["latent", 0]}},
        "decode": {"class_type": "VAEDecode", "inputs": {"samples": ["sample", 0], "vae": ["vae", 0]}},
        "save": {"class_type": "SaveImage", "inputs": {"images": ["decode", 0],
                 "filename_prefix": f"{run.cfg.get('game', 'game')}-edit/{prefix_name}"}},
    })
    return wf


def palette_locked_copy(run, src, dest, max_side=768):
    """A copy of a reference image with every colour snapped to the game palette (the magenta
    background kept exactly), so the edit model only ever sees palette colours."""
    import numpy as np
    im = Image.open(src).convert("RGB")
    if max(im.size) > max_side:
        k = max_side / max(im.size)
        im = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.NEAREST)
    key, tol = sample_key(im)
    a = np.asarray(im).astype("int32")
    bg = np.sqrt(((a - np.array(key)) ** 2).sum(-1)) < tol
    flat = a.reshape(-1, 3).astype("uint8")
    pal = np.array(run.palette, dtype="uint8")
    lab_p = _oklab(pal)
    out = np.empty_like(flat)
    for i in range(0, len(flat), 65536):
        chunk = _oklab(flat[i:i + 65536])
        out[i:i + 65536] = pal[((chunk[:, None, :] - lab_p[None, :, :]) ** 2).sum(-1).argmin(1)]
    out = out.reshape(a.shape)
    out[bg] = (255, 0, 255)
    Image.fromarray(out.astype("uint8"), "RGB").save(dest)


def wait_image(run, pid, dest):
    deadline = time.time() + run.cfg.get("job_timeout", 900)
    while time.time() < deadline:
        try:
            entry = run.server.get_json(f"/history/{pid}").get(pid)
        except Exception as e:  # ComfyUI busy: try again
            run.log(f"  (ComfyUI didn't answer: {e}; retrying)")
            time.sleep(10)
            continue
        if entry:
            status = (entry.get("status") or {}).get("status_str")
            for out in (entry.get("outputs") or {}).values():
                for img in out.get("images", []):
                    if img.get("type") == "output":
                        os.makedirs(os.path.dirname(dest), exist_ok=True)
                        run.server.download(img["filename"], img.get("subfolder", ""), "output", dest + ".part")
                        os.replace(dest + ".part", dest)
                        return
            raise RuntimeError(f"ComfyUI finished with status {status} and no image: "
                               + json.dumps((entry.get("status") or {}).get("messages", []))[:400])
        time.sleep(1.5)
    raise RuntimeError("timed out waiting for ComfyUI")


# One line per frame, so animations get real movement while the reference keeps the design.
POSES = {
    ("biped", "idle"): ["standing, weight on the left leg", "standing, weight on the right leg, head tilted slightly"],
    ("biped", "walk"): ["mid-stride, left foot forward and right arm forward", "legs passing, body upright",
                        "mid-stride, right foot forward and left arm forward", "legs passing, body slightly lower"],
    ("biped", "run"): ["sprinting, left knee high, arms pumping", "sprinting, both feet off the ground",
                       "sprinting, right knee high, arms pumping", "sprinting, landing on the left foot"],
    ("biped", "attack"): ["winding up, arms pulled back", "lunging forward mid-strike", "follow-through, arms fully extended"],
    ("biped", "pain"): ["flinching backward, head snapped back", "recoiling, hunched over"],
    ("biped", "die"): ["staggering backward, arms flung out", "knees buckling, falling",
                       "crumpling to the ground", "lying still on the ground"],
    ("dog", "idle"): ["standing on all four legs, head low", "standing on all four legs, head raised, ears up"],
    ("dog", "run"): ["galloping, front legs reaching forward, back legs pushing off", "galloping, all four legs tucked under the body",
                     "galloping, front legs landing, back legs stretched behind", "galloping, legs gathering under the body"],
    ("dog", "bite"): ["crouched low, jaws opening", "lunging forward with jaws wide open", "jaws snapped shut, head thrust forward"],
    ("dog", "pain"): ["yelping, head jerked back", "cowering, body twisted"],
    ("dog", "die"): ["staggering sideways", "legs giving way", "collapsing onto its side", "lying still on its side"],
    ("weapon", "idle"): ["at rest, aimed straight ahead into the screen"],
    ("weapon", "fire"): ["recoil just after firing: both hands still firmly gripping the weapon, the weapon and hands "
                         "nudged up a little together, slide pulled back, no muzzle flash (the game adds it)",
                         "settling back down to aim, both hands still gripping the weapon, no muzzle flash"],
    ("weapon", "reload"): ["lowered a little and rolled slightly to one side, the empty magazine dropping out of the grip",
                           "still lowered and rolled slightly, still aimed into the screen, the free hand holding a fresh magazine just below the grip",
                           "still lowered, the fresh magazine pushed in, hand slapping it home",
                           "rising back up, rolling level, the slide pulled back to chamber a round"],
    ("face", "hp"): ["healthy, clean face", "a small cut on the brow and a bruise", "bloody nose, cuts on both cheeks",
                     "heavy bruising, one eye swollen shut, blood down the face", "badly beaten, face covered in blood"],
}
STATE_ALIASES = {"death": "die", "bite": "bite", "melee": "attack", "shoot": "attack", "spit": "attack", "slam": "attack",
                 "walk": "walk", "run": "run", "chase": "run"}


def pose_list(asset, job):
    """Per-frame pose lines for a job, or None to generate the strip in one image."""
    n, state = job["frames"], (job.get("state") or "")
    cat, aid = asset["category"], asset["id"]
    if cat == "ui" and aid.startswith("ui_face"):
        if "_hp_" in aid:
            poses = POSES[("face", "hp")]
        else:
            poses = [x.strip() for x in asset.get("subject", "").split(":")[-1].replace(" and ", ", ").split(",") if x.strip()]
        return poses if len(poses) == n else None
    kind = "dog" if "dog" in aid else "weapon" if cat == "weapons" else "biped" if cat in ("enemies", "bosses") else None
    if not kind:
        return None
    state = STATE_ALIASES.get(state, state)
    poses = POSES.get((kind, state))
    if not poses:
        return None
    if len(poses) != n:   # stretch or trim the cycle to the frame count
        poses = [poses[round(i * (len(poses) - 1) / max(1, n - 1))] for i in range(n)]
    return poses


def single_frame_prompt(job, pose):
    """The job's prompt for one frame: drop the sprite-sheet wording, add this frame's pose."""
    p = job["prompt"]
    showing = ""
    if ", horizontal sprite sheet of" in p:
        p, tail = p.split(", horizontal sprite sheet of", 1)
        if "showing " in tail:
            showing = tail.split("showing ", 1)[1].split(", the exact same")[0]
    plural = any(w in showing for w in ("stages", "frames", "two ", "three ", "four ", "five ", "six ", "looping"))
    lead = f"{showing}, this frame: " if showing and not plural else "this frame: "
    return (f"{p}, single sprite, {lead}{pose}, exactly one of them, alone and centred in the frame, "
            f"nothing else in the image, no second copy, no labels")


def subject_word(asset):
    aid, cat = asset["id"], asset["category"]
    if cat == "ui":
        return "person (one head-and-shoulders portrait)"
    if cat == "weapons":
        return "weapon in the same gloved hands"
    for w in ("dog", "crawler", "bloater", "spitter", "brute", "runner", "shambler", "raider"):
        if w in aid:
            return w
    return "character"


WEAPON_FRAME = ("Edit image 1, a first-person view of the player's hands holding a weapon. Keep the camera, the angle "
                "and the strong foreshortening exactly as in image 1: we look down the weapon from behind, it stays short "
                "and chunky and points straight ahead into the screen, never up at the sky, never upright, never seen "
                "from the side.{guide} Keep the same weapon, gloves, tape, skin, colours and drawing style. Change only "
                "this: {pose}. One pair of hands and one weapon, nothing else, on a plain flat magenta #FF00FF "
                "background. Style: {style}")


def frame_edit_text(asset, job, pose, guide=False):
    """Phrase a frame as an edit of the reference, so the model transforms the subject into the
    pose instead of drawing a second copy beside the reference."""
    if asset["category"] == "weapons" and "hands" in job["prompt"]:
        style = single_frame_prompt(job, pose).split(", single sprite,")[0]
        g = (" Image 2 is a layout sketch of this view: keep its perspective." if guide else "")
        return WEAPON_FRAME.format(guide=g, pose=pose, style=style)
    thing = subject_word(asset)
    style = single_frame_prompt(job, pose).split(", single sprite,")[0]
    return (f"Edit image 1: show the same {thing} in a new pose: {pose}. Keep its design, colours, proportions, "
            f"size and drawing style exactly the same. Only one {thing.split(' (')[0]} in the whole picture, alone "
            f"and centred, nothing else, no copies, no labels, on a plain flat magenta #FF00FF background. Style: {style}")


def palette_ref(run):
    # Off by default: shown the swatch grid, the model copied its layout (grids of small portraits).
    # Palette-locked references and the OKLab lock keep the colours instead.
    rel = run.cfg.get("palette_reference")
    path = os.path.join(run.repo, rel) if rel else None
    return path if path and os.path.exists(path) else None


def weapon_guide(run, asset, size):
    """A rough layout sketch of a first-person weapon seen from behind: short, sharply narrowing
    toward the front sight, arms from the bottom corners. Models copy a drawn composition far
    better than they follow words about perspective."""
    from PIL import ImageDraw
    w, h = size
    long_gun = any(k in asset["id"] for k in ("shotgun", "sawnoff", "rifle", "nailgun", "flamer"))
    im = Image.new("RGB", (w, h), (255, 0, 255))
    d = ImageDraw.Draw(im)
    cx = w // 2
    skin, glove = (196, 152, 122), (30, 28, 32)
    # forearms from the bottom corners toward the grip
    d.polygon([(0, h), (int(w * .18), h), (cx - int(w * .07), int(h * .80)), (cx - int(w * .12), int(h * .70))], fill=skin)
    d.polygon([(w, h), (w - int(w * .18), h), (cx + int(w * .07), int(h * .80)), (cx + int(w * .12), int(h * .70))], fill=skin)
    # the weapon: wide at the grip, narrowing fast toward the far end (it points into the screen)
    top = int(h * (.30 if long_gun else .50))
    base_w, top_w = int(w * (.22 if long_gun else .19)), int(w * (.06 if long_gun else .09))
    d.polygon([(cx - base_w // 2, h), (cx + base_w // 2, h), (cx + top_w // 2, top), (cx - top_w // 2, top)], fill=(58, 58, 64))
    d.polygon([(cx - int(base_w * .42), int(h * .80)), (cx + int(base_w * .42), int(h * .80)),
               (cx + top_w // 2, top), (cx - top_w // 2, top)], fill=(92, 92, 100))          # top of the slide / receiver
    d.rectangle((cx - int(base_w * .30), int(h * .78), cx + int(base_w * .30), int(h * .86)), fill=(40, 40, 46))  # back end
    d.rectangle((cx - int(w * .008), top - int(h * .04), cx + int(w * .008), top), fill=(20, 20, 24))      # front sight
    d.rectangle((cx - int(w * .03), int(h * .76), cx - int(w * .012), int(h * .80)), fill=(20, 20, 24))   # rear sight
    d.rectangle((cx + int(w * .012), int(h * .76), cx + int(w * .03), int(h * .80)), fill=(20, 20, 24))
    # gloved hands wrapped round the grip
    gy = int(h * .80)
    d.polygon([(cx - base_w // 2 - int(w * .04), h), (cx - int(base_w * .30), h), (cx - int(base_w * .36), gy),
               (cx - base_w // 2 - int(w * .02), int(h * .76)), (cx - base_w // 2 - int(w * .07), int(h * .86))], fill=glove)
    d.polygon([(cx + base_w // 2 + int(w * .04), h), (cx + int(base_w * .30), h), (cx + int(base_w * .36), gy),
               (cx + base_w // 2 + int(w * .02), int(h * .76)), (cx + base_w // 2 + int(w * .07), int(h * .86))], fill=glove)
    path = os.path.join(run.out, "guides", asset["id"] + "_guide.png")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    im.save(path)
    return path


def subject_top(path):
    """Top edge (0..1 of the height) of everything that isn't the magenta background."""
    im = Image.open(path).convert("RGB")
    im = im.resize((im.width // 4, im.height // 4))
    px = im.load()
    for y in range(im.height):
        for x in range(im.width):
            r, g, b = px[x, y]
            if not (r > 180 and b > 180 and g < 110):
                return y / im.height
    return 1.0


def weapon_frame_ok(ref, frame, slack=0.12):
    """A first-person weapon frame should not reach much higher than its reference: when it does,
    the model has stood the weapon upright or turned it side-on."""
    return subject_top(frame) >= subject_top(ref) - slack


def weapon_reference(run, asset, hands_ref):
    """A first-person reference of this weapon in the player's hands, made once from the hands
    reference, so every animation shows the same gun at the same angle."""
    path = os.path.join(run.repo, "art-source", "references", asset["id"] + "_ref.png")
    if os.path.exists(path):
        return path
    first = next(j for j in asset["jobs"] if j["type"] == "generate")
    base = first["prompt"].split(", horizontal sprite sheet of")[0]
    text = ("Image 1 shows the player's hands: keep exactly these gloves, tape and skin. Draw a classic 1990s "
            "first-person shooter weapon view, as if the player is looking down the weapon: these hands hold it at the "
            "bottom centre of the screen, arms coming in from the bottom edge. The weapon is seen from directly behind "
            "and slightly above and is strongly foreshortened: we see its back end and top, the sights lined up, the "
            "barrel receding away from the viewer into the distance toward the middle of the screen. It looks short and "
            "chunky because it points straight ahead into the screen. It is NOT pointing up at the sky, NOT standing "
            "upright, NOT seen from the side, no muzzle flash. " + base)
    w, h = gen_size(asset["canvas"], 1, False)
    refs = [hands_ref]
    if run.cfg.get("weapon_guides", True):
        refs.append(weapon_guide(run, asset, (w, h)))
        text = text.replace(" Draw a classic", " Image 2 is a rough layout sketch of this exact view: copy its composition, "
                            "perspective and proportions (the grey shape is the weapon, short and narrowing toward its far "
                            "end because it points into the screen; the dark shapes either side are the gloved hands). Draw a classic", 1)
    wf = edit_prompt(run, text, refs, w, h, job_seed(asset["id"] + ":ref"), asset["id"] + "_ref")
    res = run.server.post_json("/prompt", {"prompt": wf, "client_id": uuid.uuid4().hex})
    wait_image(run, res["prompt_id"], path)
    run.log(f"made reference {asset['id']}_ref")
    return path


def reference_text(asset, n_refs, has_anchor, has_palette):
    parts = [EDIT_PREFIX.get(asset["category"], EDIT_PREFIX["default"])]
    k = 2
    if has_anchor:
        parts.append(EDIT_CHAIN.strip().replace("Image 2", f"Image {k}"))
        k += 1
    if has_palette:
        parts.append(f"Image {k} is the game's colour palette: use only these colours, no others.")
    return " ".join(parts)


def spritely_identity(ref_path, out_path):
    """The character cut from its reference and centred on white 1536x1024, the layout the
    Spritely sheet LoRA was trained on (longer side 0.72 of 1024)."""
    im = Image.open(ref_path).convert("RGB")
    key, tol = sample_key(im)
    import numpy as np
    a = np.asarray(im).astype("int32")
    alpha = (np.sqrt(((a - np.array(key)) ** 2).sum(-1)) >= tol).astype("uint8") * 255
    rgba = im.convert("RGBA")
    rgba.putalpha(Image.fromarray(alpha))
    box = rgba.getchannel("A").getbbox()
    char = rgba.crop(box) if box else rgba
    k = 0.72 * 1024 / max(char.size)
    char = char.resize((max(1, round(char.width * k)), max(1, round(char.height * k))), Image.LANCZOS)
    canvas = Image.new("RGB", (1536, 1024), (255, 255, 255))
    canvas.paste(char, ((1536 - char.width) // 2, (1024 - char.height) // 2), char)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    canvas.save(out_path)
    return out_path


def white_to_key(cell, thresh=48):
    """Turn the white background (only what touches the edges) into magenta, keeping white shirts."""
    from PIL import ImageDraw
    pad = Image.new("RGB", (cell.width + 2, cell.height + 2), (255, 255, 255))
    pad.paste(cell, (1, 1))
    ImageDraw.floodfill(pad, (0, 0), (255, 0, 255), thresh=thresh)
    return pad.crop((1, 1, cell.width + 1, cell.height + 1))


def spritely_job(run, asset, job, refs, dest, spec):
    """One 3x2 Spritely sheet from a skeleton chart, cut into the frames this job needs."""
    tools = os.path.normpath(os.path.join(HERE, run.cfg.get("spritely_dir", "spritely")))
    chart = os.path.join(tools, spec["chart"])
    prompt = open(chart[:-4] + ".txt", encoding="utf-8").read().strip()
    for a, b in spec.get("prompt_replace", {}).items():
        prompt = prompt.replace(a, b)
    ident = spritely_identity(refs[0], os.path.join(run.out, "upload", f"{asset['id']}_spritely_identity.png"))
    sheet = dest + ".sheet.png"
    if not os.path.exists(sheet):
        names = []
        for i, path in enumerate([chart, ident]):
            tmp = os.path.join(run.out, "upload", f"{job['job'].replace(':', '_')}__spritely{i}.png")
            shutil.copy(path, tmp)
            names.append(run.server.upload_image(tmp))
        wf = {
            "clip": {"class_type": "CLIPLoader", "inputs": {"clip_name": QWEN_FILES["clip"][1], "type": "qwen_image", "device": "default"}},
            "vae": {"class_type": "VAELoader", "inputs": {"vae_name": QWEN_FILES["vae"][1]}},
        }
        files = QWEN_2509 if str(run.cfg.get("spritely_model", "2511")) == "2509" else QWEN_FILES
        wf["unet"] = {"class_type": "UNETLoader", "inputs": {"unet_name": files["unet"][1], "weight_dtype": "default"}}
        wf["fast"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["unet", 0], "lora_name": files["lightning"][1], "strength_model": 1.0}}
        wf["spritely"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["fast", 0], "lora_name": SPRITELY_LORA, "strength_model": 1.0}}
        wf["shift"] = {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["spritely", 0], "shift": 3}}
        for i, (name, method) in enumerate(zip(names, ["nearest-exact", "lanczos"])):
            wf[f"load{i}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
            wf[f"scale{i}"] = {"class_type": "ImageScaleToTotalPixels", "inputs": {"image": [f"load{i}", 0], "upscale_method": method, "megapixels": 1.5, "resolution_steps": 1}}
            wf[f"enc{i}"] = {"class_type": "VAEEncode", "inputs": {"pixels": [f"scale{i}", 0], "vae": ["vae", 0]}}
        for tag, txt in (("pos", prompt), ("neg", " ")):
            wf[tag] = {"class_type": "TextEncodeQwenImageEditPlus", "inputs": {"clip": ["clip", 0], "prompt": txt,
                       "image1": ["load0", 0], "image2": ["load1", 0]}}
            wf[tag + "r0"] = {"class_type": "ReferenceLatent", "inputs": {"conditioning": [tag, 0], "latent": ["enc0", 0]}}
            wf[tag + "r1"] = {"class_type": "ReferenceLatent", "inputs": {"conditioning": [tag + "r0", 0], "latent": ["enc1", 0]}}
        wf.update({
            "latent": {"class_type": "EmptySD3LatentImage", "inputs": {"width": 1536, "height": 1024, "batch_size": 1}},
            "sample": {"class_type": "KSampler", "inputs": {"model": ["shift", 0], "positive": ["posr1", 0], "negative": ["negr1", 0],
                       "latent_image": ["latent", 0], "seed": job_seed(job["job"]), "steps": 4, "cfg": 1.0,
                       "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
            "decode": {"class_type": "VAEDecode", "inputs": {"samples": ["sample", 0], "vae": ["vae", 0]}},
            "save": {"class_type": "SaveImage", "inputs": {"images": ["decode", 0], "filename_prefix": f"{run.cfg.get('game', 'game')}-spritely/{job['job'].replace(':', '_')}"}},
        })
        res = run.server.post_json("/prompt", {"prompt": wf, "client_id": uuid.uuid4().hex})
        wait_image(run, res["prompt_id"], sheet)
    sh = Image.open(sheet).convert("RGB")
    cw, ch = sh.width // 3, sh.height // 2
    cells = [sh.crop(((i % 3) * cw, (i // 3) * ch, (i % 3 + 1) * cw, (i // 3 + 1) * ch)) for i in range(6)]
    pick = spec.get("frames") or list(range(job["frames"]))
    fw, fh = gen_size(asset["canvas"], 1, False)
    strip = Image.new("RGB", (fw * len(pick), fh), (255, 0, 255))
    for n, i in enumerate(pick):
        c = white_to_key(cells[i])
        k = fh / c.height
        c = c.resize((max(1, round(c.width * k)), fh), Image.NEAREST)
        strip.paste(c, (n * fw + (fw - c.width) // 2, 0))
    strip.save(dest)
    return {"model": f"qwen-{run.cfg.get('spritely_model', '2511')}+spritely", "chart": spec["chart"], "frames_used": pick}


def generate(run, asset, job, dest):
    if run.server is None:
        run.server = comfy.find_server(run.args.url)
    if not (run.cfg.get("use_references") and job.get("reference")) or job.get("state") in run.cfg.get("no_reference_states", ["flash"]):
        return generate_text(run, asset, job, dest)
    wait_for_edit_models(run)
    refs = [ensure_reference(run, job["reference"])]
    if asset["category"] == "weapons" and "hands" in job["prompt"] and run.cfg.get("weapon_references", True):
        refs = [weapon_reference(run, asset, refs[0])]
    spec = run.cfg.get("spritely", {}).get(job["job"])
    if spec:
        return spritely_job(run, asset, job, refs, dest, spec)
    pal = palette_ref(run)
    guide = None
    if (asset["category"] == "weapons" and "hands" in job["prompt"] and run.cfg.get("weapon_guides", True)
            and run.cfg.get("weapon_references", True)):
        guide = weapon_guide(run, asset, gen_size(asset["canvas"], 1, False))
    poses = pose_list(asset, job) if run.cfg.get("per_frame", True) else None
    if poses and job["frames"] > 1:
        # one image per frame, each from the same references, then joined into the strip raw
        fw, fh = gen_size(asset["canvas"], 1, False)
        seed = job_seed(job["job"])
        text_pre = reference_text(asset, 1, False, bool(pal))
        tiles = []
        for i, pose in enumerate(poses):
            part = dest + f".f{i + 1}.png"
            if not os.path.exists(part):
                text = (frame_edit_text(asset, job, pose, bool(guide)) if run.cfg.get("frame_edit_phrasing", True)
                        else text_pre + " " + single_frame_prompt(job, pose))
                tries = run.cfg.get("weapon_view_retries", 3) if guide else 0
                for t in range(tries + 1):
                    wf = edit_prompt(run, text, refs + ([guide] if guide else []) + ([pal] if pal else []),
                                     fw, fh, seed + 7919 * t, job["job"].replace(":", "_") + f"_f{i + 1}")
                    res = run.server.post_json("/prompt", {"prompt": wf, "client_id": uuid.uuid4().hex})
                    wait_image(run, res["prompt_id"], part)
                    if not guide or weapon_frame_ok(refs[0], part):
                        break
                    run.log(f"  {job['job']} frame {i + 1}: weapon drawn upright, redrawing (try {t + 2})")
                    if t < tries:
                        os.replace(part, part + f".rejected{t + 1}.png")
            tiles.append(Image.open(part).convert("RGB"))
        strip_im = Image.new("RGB", (fw * len(tiles), fh), (255, 0, 255))
        for i, t in enumerate(tiles):
            strip_im.paste(t.resize((fw, fh)), (i * fw, 0))
        strip_im.save(dest)
        run.anchor.setdefault(chain_key(run, asset, job), dest)
        return {"seed": seed, "size": [fw, fh], "frames_generated": len(tiles), "model": ("qwen-image-edit-2511" if edit_model(run) == "qwen" else "flux2-klein-4b"),
                "references": [os.path.basename(r) for r in refs + ([pal] if pal else [])], "poses": poses}
    key = chain_key(run, asset, job)
    if key not in run.anchor and key.startswith("asset:"):
        first = next((j for j in asset["jobs"] if j["type"] == "generate"), None)
        p = first and os.path.join(run.out, "raw", asset["id"], raw_name(first))
        if p and p != dest and os.path.exists(p):
            run.anchor[key] = p
    if run.cfg.get("chain_reference", True) and run.anchor.get(key) and os.path.exists(run.anchor[key]):
        refs.append(run.anchor[key])
    strip = job["frames"] > 1 and "sprite sheet of" in job["prompt"]
    w, h = gen_size(asset["canvas"], job["frames"], strip)
    seed = job_seed(job["job"])
    anchor = len(refs) > 1
    prefix = reference_text(asset, len(refs), anchor, bool(pal))
    if poses and job["frames"] == 1 and guide and not anchor:
        text = frame_edit_text(asset, job, poses[0], True)
        refs = refs + [guide]
    elif poses and job["frames"] == 1:
        text = prefix + " " + single_frame_prompt(job, poses[0])
    else:
        text = prefix + " " + job["prompt"]
    wf = edit_prompt(run, text, refs + ([pal] if pal else []), w, h, seed, job["job"].replace(":", "_"))
    res = run.server.post_json("/prompt", {"prompt": wf, "client_id": uuid.uuid4().hex})
    wait_image(run, res["prompt_id"], dest)
    run.anchor.setdefault(key, dest)
    return {"seed": seed, "size": [w, h], "prompt_id": res["prompt_id"], "model": ("qwen-image-edit-2511" if edit_model(run) == "qwen" else "flux2-klein-4b"),
            "references": [os.path.basename(r) for r in refs + ([pal] if pal else [])]}


# ---------------------------------------------------------------- cleanup
def _oklab(rgb):
    import numpy as np
    c = rgb.astype("float32") / 255.0
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    l = 0.4122214708 * c[..., 0] + 0.5363325363 * c[..., 1] + 0.0514459929 * c[..., 2]
    m = 0.2119034982 * c[..., 0] + 0.6806995451 * c[..., 1] + 0.1073969566 * c[..., 2]
    s_ = 0.0883024619 * c[..., 0] + 0.2817188376 * c[..., 1] + 0.6299787005 * c[..., 2]
    l, m, s_ = np.cbrt(l), np.cbrt(m), np.cbrt(s_)
    return np.stack([0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s_,
                     1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s_,
                     0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s_], axis=-1)


def lock_palette_lab(im, colours, stats=None):
    """Snap every opaque pixel to the perceptually nearest palette colour (OKLab), so warm
    oranges stay warm instead of jumping to a green with a closer RGB value."""
    import numpy as np
    a = np.asarray(im.convert("RGBA")).copy()
    alpha = a[..., 3] >= 128
    pal = np.array(colours, dtype="uint8")
    lab_p = _oklab(pal)
    px = a[..., :3][alpha]
    if len(px):
        lab = _oklab(px)
        d = ((lab[:, None, :] - lab_p[None, :, :]) ** 2).sum(-1)
        idx = d.argmin(1)
        if stats is not None:
            stats.append(float(np.sqrt(d[np.arange(len(idx)), idx]).mean()))
        a[..., :3][alpha] = pal[idx]
    a[..., 3] = np.where(alpha, 255, 0)
    return Image.fromarray(a, "RGBA").copy()


def sample_key(im, default=(255, 0, 255)):
    """The background colour actually painted (edit models drift from pure magenta): the median
    of the border pixels, if it is magenta-ish; otherwise the default."""
    import numpy as np
    a = np.asarray(im.convert("RGB")).astype("int32")
    border = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
    med = np.median(border, axis=0)
    if med[0] > 120 and med[2] > 90 and med[1] < 140:
        spread = np.sqrt(((border - med) ** 2).sum(1))
        return tuple(int(v) for v in med), int(min(110, max(60, np.percentile(spread, 90) * 1.3)))
    return default, 60


def to_canvas(im, canvas, colours, keep_eye=None):
    """Majority-downscale an RGBA image onto the canvas and lock it to the palette."""
    fr = block_downscale(im, tuple(canvas), keep=[keep_eye] if keep_eye else None, keep_share=0.12, keep_dist=130)
    eyes = None
    if keep_eye:
        px = fr.load()
        eyes = [(x, y) for y in range(fr.height) for x in range(fr.width) if px[x, y][:3] == keep_eye and px[x, y][3]]
    fr = lock_palette_lab(fr, colours, FIT) if USE_LAB[0] else lock_palette(fr, colours)
    if eyes:
        px = fr.load()
        for x, y in eyes:
            px[x, y] = (*keep_eye, 255)
    return fr


def center_crop(im, aspect):
    w, h = im.size
    if w / h > aspect:
        nw = round(h * aspect)
        return im.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
    nh = round(w / aspect)
    return im.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))


def place(crops, canvas, anchor, margin, target_h=None):
    """Put cropped figures on canvases at one shared scale (same size in every frame).
    target_h: make the tallest frame this many canvas pixels high (the character's idle height),
    so every animation of a character is drawn at the same size."""
    tw, th = canvas
    inner_w = tw - 2 * margin
    inner_h = th - (margin if anchor == "bottom" else 2 * margin)
    scale = max(max(c.width for c in crops) / inner_w, max(c.height for c in crops) / inner_h)
    if target_h:
        scale = max(max(c.height for c in crops) / min(target_h, inner_h), max(c.width for c in crops) / inner_w)
    cw, ch = math.ceil(tw * scale), math.ceil(th * scale)
    out = []
    for c in crops:
        cv = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        y = ch - c.height if anchor == "bottom" else (ch - c.height) // 2
        cv.paste(c, ((cw - c.width) // 2, y))
        out.append(cv)
    return out


def bottom_crop(im, aspect):
    """Crop to the canvas aspect keeping the bottom edge (first-person weapons rise from it)."""
    w, h = im.size
    if w / h > aspect:
        nw = round(h * aspect)
        return im.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
    nh = round(w / aspect)
    return im.crop((0, h - nh, w, h))


def idle_height(run, asset, job):
    """Height in canvas pixels of the character in its first animation's frames on disk."""
    first = next((j for j in asset["jobs"] if j["type"] == "generate"), None)
    if not first or first is job or not first.get("files"):
        return None
    hs = []
    for rel in first["files"]:
        p = os.path.join(run.repo, rel)
        if os.path.exists(p):
            bb = Image.open(p).convert("RGBA").getchannel("A").getbbox()
            if bb:
                hs.append(bb[3] - bb[1])
    return max(hs) if hs else None


def bbox_crop(im):
    bb = im.getchannel("A").point(lambda a: 255 if a >= 128 else 0).getbbox()
    return im.crop(bb) if bb else im


def process(run, asset, job, raw_path):
    canvas = asset["canvas"]
    n = job["frames"]
    cat = asset["category"]
    keyed = "#FF00FF" in job["prompt"].upper()
    strip = n > 1 and "sprite sheet of" in job["prompt"]
    colours = run.palette if asset.get("glow") else run.pal_noglow
    eye = run.eye if cat in EYE_GLOW else None
    anchor = "bottom" if cat in BOTTOM_ANCHORED else "center"
    margin = 0 if cat in ("weapons", "ui") else 1
    im = Image.open(raw_path).convert("RGBA")
    aspect = canvas[0] / canvas[1]
    frames = []
    del FIT[:]
    USE_LAB[0] = run.cfg.get("palette_match", "oklab") == "oklab"
    if keyed:
        key, tol = sample_key(im) if run.cfg.get("adaptive_key", True) else ((255, 0, 255), 60)
        im = cutout(im, key, tol)
        layer = cat in ("ui", "levels") and canvas[1] >= 160  # full-screen layers keep their composition
        if layer:
            frames = [to_canvas(center_crop(im, aspect), canvas, colours, eye)]
        elif cat == "weapons" and run.cfg.get("consistent_scale", True) and "hands" in job["prompt"]:
            # first-person weapons: keep the whole view, bottom-anchored, at one fixed scale for
            # every animation (cropping to the gun's outline made idle and fire different sizes)
            step = im.width / n
            cells = [im.crop((round(i * step), 0, round((i + 1) * step), im.height)) for i in range(n)]
            frames = [to_canvas(bottom_crop(c, aspect), canvas, colours, eye) for c in cells]
        elif strip:
            runs = find_segments(im.getchannel("A"), n)
            if runs is None:
                step = im.width / n
                runs = [(round(i * step), round((i + 1) * step)) for i in range(n)]
            crops = [bbox_crop(im.crop((x0, 0, x1, im.height))) for x0, x1 in runs]
            th = idle_height(run, asset, job) if cat in ("enemies", "bosses") and run.cfg.get("consistent_scale", True) else None
            frames = [to_canvas(c, canvas, colours, eye) for c in place(crops, canvas, anchor, margin, th)]
        else:
            th = idle_height(run, asset, job) if cat in ("enemies", "bosses") and run.cfg.get("consistent_scale", True) else None
            frames = [to_canvas(place([bbox_crop(im)], canvas, anchor, margin, th)[0], canvas, colours, eye)]
    else:
        if strip:
            step = im.width / n
            parts = [im.crop((round(i * step), 0, round((i + 1) * step), im.height)) for i in range(n)]
            frames = [to_canvas(center_crop(p, aspect), canvas, colours) for p in parts]
        else:
            frames = [to_canvas(center_crop(im, aspect), canvas, colours)]
    if len(frames) < len(job["files"]):  # one image for an animated texture: reuse it
        frames += [frames[-1]] * (len(job["files"]) - len(frames))
    if FIT:
        fit = sum(FIT) / len(FIT)
        job.setdefault("_fit", fit)
        flag = "  <- drifted off the palette, check it" if fit > run.cfg.get("palette_fit_warn", 0.09) else ""
        run.log(f"  palette fit {job['job']}: {fit:.3f}{flag}")
        run.progress["jobs"].setdefault(job["job"], {})["palette_fit"] = round(fit, 4)
    if run.cfg.get("compare"):
        for rel in job["files"]:
            src, bak = os.path.join(run.repo, rel), os.path.join(run.out, "before", rel)
            if os.path.exists(src) and not os.path.exists(bak):
                os.makedirs(os.path.dirname(bak), exist_ok=True)
                shutil.copy(src, bak)
    for fr, rel in zip(frames, job["files"]):
        dest = os.path.join(run.repo, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        fr.save(dest, optimize=True)
    # the raw is the high-res source: art-source/<asset>/<state>-comfy.png
    src_dir = os.path.join(run.repo, "art-source", asset["id"])
    os.makedirs(src_dir, exist_ok=True)
    shutil.copy(raw_path, os.path.join(src_dir, f"{job['state'] or 'main'}-comfy.png"))
    return len(frames)


# ---------------------------------------------------------------- recolours
RECOLOUR_MAPS = {  # palette ramps, dark to light, mapped by position
    "blue": {"b": "k"},
    "yellow": {"b": ["r3", "r4", "r5", "x1"]},
    "hi-vis": {"n5": "r3", "n6": "r4", "n7": "r5", "f3": "r4", "r1": "c0", "r2": "c1", "r3": "c2"},
    "scrubs": {"n5": "k2", "n6": "k3", "n7": "n6", "f3": "k3", "r1": "k1", "r2": "k2", "r3": "k2"},
}


def recolour_map(run, instructions):
    text = instructions.lower()
    key = "blue" if "blue stripe" in text or "blue light" in text else "yellow" if "yellow" in text else \
        "hi-vis" if "hi-vis" in text else "scrubs" if "scrubs" in text else None
    if not key:
        return None
    by_name = dict(zip(run.names, run.palette))
    mapping = {}
    for src, dst in RECOLOUR_MAPS[key].items():
        if len(src) == 1:  # whole ramp
            ramp = [n for n in run.names if n[0] == src]
            targets = dst if isinstance(dst, list) else [n for n in run.names if n[0] == dst]
            for i, n in enumerate(ramp):
                t = targets[min(len(targets) - 1, round(i * (len(targets) - 1) / max(1, len(ramp) - 1)))]
                mapping[by_name[n]] = by_name[t]
        else:
            mapping[by_name[src]] = by_name[dst]
    return mapping


def do_recolour(run, asset, job, jobs_by_name):
    instr = job.get("instructions", "")
    base_id = instr.split("Recolour the finished ", 1)[1].split(" frames", 1)[0]
    base_job = jobs_by_name.get(f"{base_id}:{job['state']}" if job["state"] else base_id)
    if not base_job:
        raise RuntimeError(f"no base job for {job['job']}")
    mapping = recolour_map(run, instr)
    if mapping is None:
        raise RuntimeError("unknown recolour")
    for src_rel, dst_rel in zip(base_job["files"], job["files"]):
        src = os.path.join(run.repo, src_rel)
        if not os.path.exists(src):
            raise RuntimeError(f"base frame missing: {src_rel}")
        im = Image.open(src).convert("RGBA")
        im.putdata([(*mapping.get(p[:3], p[:3]), p[3]) if p[3] else p for p in im.getdata()])
        os.makedirs(os.path.dirname(os.path.join(run.repo, dst_rel)), exist_ok=True)
        im.save(os.path.join(run.repo, dst_rel), optimize=True)


# ---------------------------------------------------------------- stages
def compare_sheet(run, order):
    """Before (top) and after (bottom) frames of every asset in this run, 4x, one block per asset."""
    rows = []
    for asset in dict.fromkeys(a["id"] for a, _ in order):
        a = next(x for x in run.manifest["assets"] if x["id"] == asset)
        rels = [rel for j in a["jobs"] if j["type"] == "generate" and any(j is jj for _, jj in order) for rel in j["files"]]
        before = [os.path.join(run.out, "before", r) for r in rels]
        after = [os.path.join(run.repo, r) for r in rels]
        rows.append((asset, before, after))
    if not rows:
        return
    z, pad = 4, 6
    def strip(paths):
        ims = [Image.open(p).convert("RGBA") if os.path.exists(p) else None for p in paths]
        w = sum((im.width if im else 32) * z + pad for im in ims)
        h = max((im.height if im else 32) * z for im in ims)
        out = Image.new("RGBA", (max(w, 1), h), (40, 38, 44, 255))
        x = 0
        for im in ims:
            if im:
                big = im.resize((im.width * z, im.height * z), Image.NEAREST)
                out.alpha_composite(big, (x, h - big.height))
                x += big.width + pad
            else:
                x += 32 * z + pad
        return out
    blocks = []
    for asset, before, after in rows:
        b, a = strip(before), strip(after)
        blk = Image.new("RGBA", (max(b.width, a.width) + 20, b.height + a.height + 50), (24, 22, 26, 255))
        blk.alpha_composite(b, (10, 10))
        blk.alpha_composite(a, (10, b.height + 40))
        blocks.append(blk)
    W = max(b.width for b in blocks)
    sheet = Image.new("RGBA", (W, sum(b.height for b in blocks)), (24, 22, 26, 255))
    y = 0
    for b in blocks:
        sheet.alpha_composite(b, (0, y))
        y += b.height
    path = os.path.join(run.out, "compare.png")
    sheet.convert("RGB").save(path)
    run.log("Before (top row) and after (bottom row) of each asset: " + path)


def prepare(run):
    if run.cfg.get("prepare") is False:   # a pilot or patch run on top of an earlier full run
        return
    flag = os.path.join(run.out, ".prepared")
    if os.path.exists(flag):
        return
    run.log("Preparing the test clone: removing the repo's own art so only generated art is used")
    removed = 0
    for pattern in ("assets/**/*.png", "assets-hd/**/*.png", "art-source/**/*.png"):
        for p in glob.glob(os.path.join(run.repo, pattern), recursive=True):
            if os.sep + "palette" + os.sep in p or "/palette/" in p.replace("\\", "/"):
                continue
            os.remove(p)
            removed += 1
    for rel in ("art-source/hd-map.json", "assets-hd/index.json"):
        if os.path.exists(os.path.join(run.repo, rel)):
            os.remove(os.path.join(run.repo, rel))
    # art made earlier in testing (kept on request)
    for job_name, src in run.cfg.get("reuse", {}).items():
        aid, _, state = job_name.partition(":")
        dest = os.path.join(run.out, "raw", aid, (state or "main") + ".png")
        if os.path.exists(src) and not os.path.exists(dest):
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copy(src, dest)
            run.log(f"Reusing earlier test render for {job_name}")
    run.log(f"Removed {removed} repo images")
    open(flag, "w").write(time.ctime())


def finalize(run):
    node = shutil.which("node") or run.cfg.get("node", "node")
    for step in (["tools/check-assets.mjs"], ["tools/hd-match.mjs", "--all"], ["tools/build-hd.mjs"]):
        run.log("Running node " + " ".join(step))
        p = subprocess.run([node, *step], cwd=run.repo, capture_output=True, text=True, encoding="utf-8", errors="replace")
        tail = (p.stdout + p.stderr).strip().splitlines()[-6:]
        for line in tail:
            run.log("  " + line[:200])
        if p.returncode:
            run.log(f"  (exit {p.returncode})")
    report(run)


def report(run):
    rep = os.path.join(run.out, "report")
    os.makedirs(rep, exist_ok=True)
    by_cat = {}
    for asset in run.manifest["assets"]:
        for job in asset["jobs"]:
            for rel in job.get("files", []):
                p = os.path.join(run.repo, rel)
                if os.path.exists(p):
                    by_cat.setdefault(asset["category"], []).append(p)
    for cat, files in by_cat.items():
        ims = [Image.open(f).convert("RGBA") for f in files]
        cell = min(128, max(max(i.size) for i in ims))
        cols = max(1, min(16, 2048 // (cell + 4)))
        rows = math.ceil(len(ims) / cols)
        sheet = Image.new("RGBA", (cols * (cell + 4) + 4, rows * (cell + 4) + 4), (43, 42, 51, 255))
        for i, im in enumerate(ims):
            if max(im.size) > cell:
                im.thumbnail((cell, cell), Image.NEAREST)
            else:
                k = max(1, cell // max(im.size))
                im = im.resize((im.width * k, im.height * k), Image.NEAREST)
            sheet.alpha_composite(im, (4 + (i % cols) * (cell + 4), 4 + (i // cols) * (cell + 4)))
        sheet.save(os.path.join(rep, f"{cat}.png"))
    jobs = run.progress["jobs"]
    summary = {
        "finished": time.ctime(),
        "generated": sum(1 for j in jobs.values() if j.get("status") == "done"),
        "failed": {k: v.get("error") for k, v in jobs.items() if v.get("status") == "failed"},
        "skipped_hand_drawn": sum(1 for a in run.manifest["assets"] for j in a["jobs"] if j["type"] == "hand"),
        "minutes_generating": round(sum(j.get("seconds", 0) for j in jobs.values()) / 60, 1),
        "frames_per_category": {k: len(v) for k, v in by_cat.items()},
    }
    hd_report = os.path.join(run.repo, "assets-hd", "report.json")
    if os.path.exists(hd_report):
        summary["hd_report"] = hd_report
    with open(os.path.join(run.out, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1)
    run.log(f"Report: {rep}  Summary: {json.dumps({k: v for k, v in summary.items() if k != 'failed'})}")


BLENDER_PATHS = [r"C:\Program Files\Blender Foundation\Blender 4.2\blender.exe",
                 r"C:\Program Files\Blender Foundation\Blender 4.3\blender.exe",
                 r"C:\Program Files\Blender Foundation\Blender 4.4\blender.exe",
                 r"C:\Program Files\Blender Foundation\Blender 4.5\blender.exe"]


def run_blender(config):
    """Run a sprite-tools Blender script headless on a config; its output goes to the log."""
    import subprocess
    cfg = json.load(open(config, encoding="utf-8"))
    exe = cfg.get("blender") or next((p for p in BLENDER_PATHS if os.path.exists(p)), None)
    if not exe:
        print("Blender not found; set \"blender\" in the config to blender.exe")
        return 1
    script = os.path.normpath(os.path.join(HERE, cfg.get("script", "render_sprites.py")))
    if not script.startswith(HERE):
        print("script must be inside sprite-tools")
        return 1
    print("running", exe, script, flush=True)
    p = subprocess.run([exe, "-b", "--factory-startup", "-P", script, "--", os.path.abspath(config)],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                       timeout=int(cfg.get("timeout", 3600)))
    lines = [l for l in p.stdout.splitlines() if not l.startswith(("Fra:", "Info: Saved"))]
    print("\n".join(lines[-200:]), flush=True)
    return p.returncode


FACEFIX_TEXT = ("Picture 1 is a close crop of a comic book panel. Redraw only the face in the middle of Picture 1 so it "
                "is exactly the same person as the face in Picture 2: the same face shape, eyes, nose, mouth, eyebrows, "
                "hair, stubble, scars and age. Keep everything else in Picture 1 exactly as it is: the head angle, the "
                "expression, the lighting and colours, the clothes, the background and the inked comic drawing style. "
                "No text.")


def run_facefix(config, url):
    """Redraw single faces of comic panels: crop around the face, Qwen 2511 img2img with the
    character's ID card as Picture 2, paste back with a soft oval mask. Each fixed panel is
    saved as a new take, and picks.json is pointed at it."""
    import re
    import types
    from PIL import ImageDraw, ImageFilter
    spec = json.load(open(config, encoding="utf-8"))
    base = os.path.dirname(os.path.abspath(config))
    fix = lambda p: os.path.normpath(os.path.join(base, p))
    work = os.path.join(base, "facefix-work")
    os.makedirs(work, exist_ok=True)
    run = types.SimpleNamespace(cfg={"edit_model": "qwen", "palette_lock_references": False, "game": "comic",
                                     "job_timeout": 900}, out=work, args=types.SimpleNamespace(url=url),
                                log=lambda m: print(time.strftime("%H:%M:%S"), m, flush=True))
    run.server = comfy.find_server(url)
    denoise = float(spec.get("denoise", 0.62))
    by_panel = {}
    for it in spec["items"]:
        by_panel.setdefault(it["panel"], []).append(it)
    picks_path = os.path.join(base, "picks.json")
    picks = json.load(open(picks_path, encoding="utf-8")) if os.path.exists(picks_path) else {}
    for n, (pid, items) in enumerate(by_panel.items(), 1):
        src = fix(items[0]["image"])
        im = Image.open(src).convert("RGB")
        t0 = time.time()
        for k, it in enumerate(items):
            x, y, w, h = it["box"]
            side = max(w, h) * 2.4
            cx, cy = x + w / 2, y + h * .45
            box = [int(max(0, cx - side / 2)), int(max(0, cy - side / 2)),
                   int(min(im.width, cx + side / 2)), int(min(im.height, cy + side / 2))]
            crop = im.crop(box)
            cin = os.path.join(work, f"{pid}_{k}_in.png")
            crop.resize((1024, int(1024 * crop.height / crop.width) // 16 * 16), Image.LANCZOS).save(cin)
            cw, ch = Image.open(cin).size
            wf = edit_prompt_qwen(run, FACEFIX_TEXT, [cin, fix(it["ref"])], cw, ch, 9000 + n * 10 + k, f"facefix_{pid}_{k}")
            wf["init"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["scale0", 0], "vae": ["vae", 0]}}
            wf["sample"]["inputs"]["latent_image"] = ["init", 0]
            wf["sample"]["inputs"]["denoise"] = denoise
            cout = os.path.join(work, f"{pid}_{k}_out.png")
            res = run.server.post_json("/prompt", {"prompt": wf, "client_id": uuid.uuid4().hex})
            wait_image(run, res["prompt_id"], cout)
            new = Image.open(cout).convert("RGB").resize(crop.size, Image.LANCZOS)
            mask = Image.new("L", crop.size, 0)
            fx0, fy0 = (x - box[0]) - w * .35, (y - box[1]) - h * .45
            fx1, fy1 = (x - box[0]) + w * 1.35, (y - box[1]) + h * 1.3
            ImageDraw.Draw(mask).ellipse((fx0, fy0, fx1, fy1), fill=255)
            mask = mask.filter(ImageFilter.GaussianBlur(max(4, w * .08)))
            im.paste(new, box[:2], mask)
        tk = sorted(glob.glob(os.path.join(os.path.dirname(src), "take-*.png")))
        nxt = max(int(re.search(r"take-(\d+)", t).group(1)) for t in tk) + 1
        dest = os.path.join(os.path.dirname(src), f"take-{nxt:02d}.png")
        im.save(dest)
        picks[pid] = nxt
        json.dump(picks, open(picks_path, "w", encoding="utf-8"), indent=1)
        run.log(f"[{n}/{len(by_panel)}] {pid}: {len(items)} face(s) redrawn -> take {nxt} in {time.time() - t0:.0f} s")
    return 0


def run_repaint(config, url):
    """[{"image": png, "refs": [png, ...], "prompt": text, "out": png, "size": [w, h]}, ...]:
    each image is redrawn by Qwen-Image-Edit-2511 with the image as Picture 1."""
    import types
    spec = json.load(open(config, encoding="utf-8"))
    base = os.path.dirname(os.path.abspath(config))
    fix = lambda p: os.path.normpath(os.path.join(base, p))
    out_dir = fix(spec.get("work", "repaint-work"))
    cfg = {"edit_model": "qwen", "palette_lock_references": False, "game": spec.get("game", "rotline"),
           "job_timeout": 900, "qwen_loras": spec.get("loras", [])}
    run = types.SimpleNamespace(cfg=cfg, out=out_dir, args=types.SimpleNamespace(url=url),
                                log=lambda m: print(time.strftime("%H:%M:%S"), m, flush=True))
    os.makedirs(out_dir, exist_ok=True)
    run.server = comfy.find_server(url)
    done = 0
    for i, item in enumerate(spec["items"]):
        dest = fix(item["out"])
        if os.path.exists(dest):
            continue
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        w, h = item.get("size", [1024, 1024])
        t0 = time.time()
        pics = ([fix(item["image"])] if item.get("image") else []) + [fix(r) for r in item.get("refs", [])]
        missing = [p for p in pics if not os.path.exists(p)]
        if missing:
            run.log(f"[{i + 1}/{len(spec['items'])}] skipped {os.path.basename(dest)}: missing {missing}")
            continue
        wf = edit_prompt_qwen(run, item["prompt"], pics,
                              w, h, int(item.get("seed", 1000 + i)), f"repaint_{i}")
        res = run.server.post_json("/prompt", {"prompt": wf, "client_id": uuid.uuid4().hex})
        wait_image(run, res["prompt_id"], dest)
        done += 1
        run.log(f"[{i + 1}/{len(spec['items'])}] {os.path.basename(dest)} in {time.time() - t0:.1f} s")
    run.log(f"repainted {done}")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True)
    ap.add_argument("--url")
    ap.add_argument("--only", nargs="+", help="job names (e.g. prp_crate enm_brute:walk) to run")
    ap.add_argument("--limit", type=int, help="stop after N generations")
    ap.add_argument("--skip-finalize", action="store_true")
    args = ap.parse_args()
    # A comic issue file (comics/<name>/issue.yaml) goes to comic.py: paint the panels that
    # have no art (or a new take of --only), then build the book unless --skip-finalize.
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    # A Lanternfall batch (lanternfall/<name>.lanternfall.json) goes to lanternfall_batch.py: stages
    # of the whole game's art from lanternfall/manifest.json; "only" takes stage names, asset ids,
    # "clean" (rebuild from picks.json without generating) or "review".
    if args.config.endswith(".lanternfall.json"):
        import lanternfall_batch
        argv = ["--config", args.config] + (["--url", args.url] if args.url else [])
        argv += ["--only", *args.only] if args.only else []
        argv += ["--limit", str(args.limit)] if args.limit else []
        sys.exit(lanternfall_batch.main(argv))
    # A model list (downloads/<name>.models.json: [{"dir","file","url","gb"}, ...]) with
    # "only": ["download"] starts a background, resumable download into ComfyUI's models folder.
    if args.config.endswith(".models.json") and args.only == ["download"]:
        import models
        lst = json.load(open(args.config, encoding="utf-8"))
        root = os.path.normpath(os.path.join(HERE, "..", "models"))
        log = args.config[:-len(".models.json")] + ".download.log"
        print("started" if models.start(lst, root, log) else "all files already present", flush=True)
        return
    # A Blender job (<name>.blender.json: {"script": ..., ...}) runs Blender headless on it.
    if args.config.endswith(".blender.json"):
        sys.exit(run_blender(args.config))
    # A face-fix list (<name>.facefix.json, from faces.py plan) redraws single faces.
    if args.config.endswith(".facefix.json"):
        sys.exit(run_facefix(args.config, args.url))
    # A repaint list (<name>.repaint.json) redraws images with Qwen-Image-Edit-2511.
    if args.config.endswith(".repaint.json"):
        sys.exit(run_repaint(args.config, args.url))
    try:
        import audio
    except ImportError:
        audio = None
    if audio and audio.is_audio_config(args.config):
        # A sound list (audio/<project>/audio.yaml) goes to audio.py; "only": ["download"] just
        # starts the model downloads in the background.
        if args.only == ["download"]:
            sys.exit(audio.main(["download", args.config]))
        argv = ["generate" if args.skip_finalize else "all", args.config]
        argv += ["--url", args.url] if args.url else []
        argv += ["--only", *args.only] if args.only else []
        sys.exit(audio.main(argv))
    try:
        import comic
    except ImportError:
        comic = None
    if comic and comic.is_comic_config(args.config):
        if args.only and args.only[0] in ("refine", "build"):   # "only": ["refine", <panel ids>...]
            argv = [args.only[0], args.config] + (["--url", args.url] if args.url and args.only[0] == "refine" else [])
            argv += ["--only", *args.only[1:]] if len(args.only) > 1 else []
            sys.exit(comic.main(argv))
        argv = ["generate" if args.skip_finalize else "all", args.config]
        argv += ["--url", args.url] if args.url else []
        argv += ["--only", *args.only] if args.only else []
        argv += ["--limit", str(args.limit)] if args.limit else []
        sys.exit(comic.main(argv))
    cfg = json.load(open(args.config, encoding="utf-8"))
    base = os.path.dirname(os.path.abspath(args.config))
    for k in ("repo", "out", "workflow"):
        cfg[k] = os.path.normpath(os.path.join(base, cfg[k]))
    cfg["reuse"] = {k: os.path.normpath(os.path.join(base, v)) for k, v in cfg.get("reuse", {}).items()}
    run = Run(cfg, args)
    if args.only == ["download"]:   # just start the model downloads and return
        start_edit_download(run)
        return
    keep_awake(True)
    started = time.time()
    try:
        prepare(run)
        jobs_by_name = {j["job"]: j for a in run.manifest["assets"] for j in a["jobs"]}
        order = [(a, j) for a in run.manifest["assets"] for j in a["jobs"] if j["type"] == "generate"]
        if args.only:
            order = [(a, j) for a, j in order if j["job"] in args.only or a["id"] in args.only]
        total, generated = len(order), 0
        run.log(f"{total} generation jobs to process")
        for i, (asset, job) in enumerate(order, 1):
            rec = run.progress["jobs"].setdefault(job["job"], {})
            raw = os.path.join(run.out, "raw", asset["id"], raw_name(job))
            try:
                if not os.path.exists(raw):
                    if args.limit is not None and generated >= args.limit:
                        continue
                    t0 = time.time()
                    rec.update(generate(run, asset, job, raw))
                    rec["seconds"] = round(time.time() - t0, 1)
                    generated += 1
                    eta = (time.time() - started) / max(1, generated) * (total - i)
                    run.log(f"[{i}/{total}] generated {job['job']} in {rec['seconds']} s (about {eta / 3600:.1f} h left)")
                rec["frames"] = process(run, asset, job, raw)
                rec["status"] = "done"
                rec.pop("error", None)
            except Exception as e:
                rec["status"] = "failed"
                rec["error"] = str(e)[:500]
                run.log(f"[{i}/{total}] FAILED {job['job']}: {e}")
                if os.environ.get("PIPELINE_DEBUG"):
                    traceback.print_exc()
            run.save_progress()
        for asset in run.manifest["assets"]:
            for job in asset["jobs"]:
                if job["type"] != "recolour" or (args.only and job["job"] not in args.only and
                                                 not any(o.split(":")[0] in job.get("instructions", "") for o in args.only)):
                    continue
                try:
                    do_recolour(run, asset, job, jobs_by_name)
                    run.progress["jobs"][job["job"]] = {"status": "done", "type": "recolour"}
                except Exception as e:
                    run.progress["jobs"][job["job"]] = {"status": "failed", "type": "recolour", "error": str(e)}
        run.save_progress()
        if run.cfg.get("compare"):
            compare_sheet(run, order)
        if not args.skip_finalize:
            finalize(run)
        run.log(f"Finished in {(time.time() - started) / 3600:.2f} h")
    finally:
        keep_awake(False)


if __name__ == "__main__":
    main()
