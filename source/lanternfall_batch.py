"""Lanternfall full-game art batch for a local ComfyUI.

Reads lanternfall/manifest.json (written by the game's tools/art_manifest.py) and makes every
asset in stages, unattended and resumable:

  heroes       one front-facing idle sprite per character (MOSS-Image + pixel-art LoRA)
  walk         a 6x4 sheet per character from its chosen hero: down/left/right/up rows of
               3 walk + 2 attack + 1 hurt frames (Qwen-Image-Edit-2511 + 32x48 4-walk LoRA)
  poses        party battle poses: cast, knocked out, victory (Qwen-Image-Edit-2511 edits)
  monsters     one battle sprite per monster, facing right (MOSS + pixel-art LoRA)
  backgrounds  640x480 battle scenes (plain MOSS)
  props        map icons, chests, lamps, trees, signs ... (MOSS + pixel-art LoRA)
  tiles        pilot tiles, shown tiled 3x3 in the review so seams are easy to judge

Each asset gets several takes. Every take is scored (cut-off heads, stray pieces, a broken
walk grid) and the best one is picked; put {"asset id": take number} in picks.json to choose
another, then run "clean" to rebuild without generating. Later stages build on the picked
hero, so review heroes before running walk and poses.

Run through the queue (ComfyUI open):
  {"cmd": "pipeline", "config": "lanternfall/lanternfall.lanternfall.json", "only": ["heroes"]}
or with "Make Lanternfall art.bat". "only" takes stage names, asset ids, "clean" or "review";
"limit" stops after that many new images.

Output (in the config's "out" folder):
  raw/<id>/take-NN.png    every generated image (the high-res sources; never deleted)
  takes/<id>/take-NN.png  every take cleaned, for the review sheets
  assets/<file>           the picked take, game-ready, at the path the game will load
  review/<stage>-NN.png   contact sheets: every take, the pick framed in gold, scores
  batch.log, progress.json, summary.json, picks-auto.json
"""
import argparse, hashlib, json, os, re, shutil, subprocess, sys, time, traceback, uuid
from collections import Counter

import numpy as np
from PIL import Image, ImageDraw, ImageOps

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import comfy  # noqa: E402

STAGES = ["heroes", "walk", "poses", "monsters", "backgrounds", "props", "tiles", "frames", "cards", "buildings", "items"]
QWEN = {"unet": "qwen_image_edit_2511_int8_convrot.safetensors", "clip": "qwen_2.5_vl_7b_fp8_scaled.safetensors",
        "vae": "qwen_image_vae.safetensors", "lightning": "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors"}
WALK_PROMPT = ("Create a pixel art spritesheet of the character in Picture 1. Keep the character's appearance exactly "
               "the same. 6 columns and 4 rows on a plain white background. Row 1 faces down, row 2 faces left, row 3 "
               "faces right, row 4 faces up (back view). Each row has 3 walking frames, 2 arm-swing attack frames and "
               "1 hurt frame.")
WALK_ROWS, WALK_COLS = ["down", "left", "right", "up"], ["walk1", "walk2", "walk3", "attack1", "attack2", "hurt"]
BG = (40, 34, 58)
TAKE = re.compile(r"^take-\d\d\.png$")


def keep_awake(on=True):
    if os.name == "nt":
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | (0x00000001 if on else 0))


def hexrgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def seed_for(aid, take):
    return int(hashlib.sha1(f"{aid}:{take}".encode()).hexdigest()[:8], 16) % 2_000_000_000


# ---------------------------------------------------------------- image helpers
def actual_key(im, key):
    """The background colour the model really painted: the median of the image border when it is
    close to the requested key (models paint 'magenta' anywhere from #FF00FF to a pink)."""
    a = np.asarray(im.convert("RGB")).astype(np.int32)
    border = np.concatenate([a[:4].reshape(-1, 3), a[-4:].reshape(-1, 3), a[:, :4].reshape(-1, 3), a[:, -4:].reshape(-1, 3)])
    med = np.median(border, 0).astype(np.int32)
    want = np.array(hexrgb(key))
    return med if np.abs(med - want).sum() < 260 else want


def key_mask(im, key, tol=150):
    """True where the pixel is subject (not the flat key background)."""
    a = np.asarray(im.convert("RGB")).astype(np.int32)
    k = actual_key(im, key)
    near = np.abs(a - k).sum(-1) < tol
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    dom = {"#00FF00": (g > 140) & (g > r + 60) & (g > b + 60), "#FF00FF": (r > 140) & (b > 140) & (r > g + 70) & (b > g + 70),
           "#00FFFF": (g > 140) & (b > 140) & (g > r + 70) & (b > r + 70)}.get(key.upper(), np.zeros_like(near))
    return ~(near | dom)


def white_mask(im, thresh=60):
    """Subject mask for a white-background image: flood the white that touches the edges."""
    pad = Image.new("RGB", (im.width + 2, im.height + 2), (255, 255, 255))
    pad.paste(im.convert("RGB"), (1, 1))
    ImageDraw.floodfill(pad, (0, 0), (255, 0, 255), thresh=thresh)
    a = np.asarray(pad.crop((1, 1, im.width + 1, im.height + 1))).astype(np.int32)
    return ~((a[..., 0] == 255) & (a[..., 1] == 0) & (a[..., 2] == 255))


def components(mask, scale=4):
    """Sizes of connected subject blobs (on a downscaled mask, 4-connected), largest first."""
    m = mask[::scale, ::scale].copy()
    h, w = m.shape
    seen = np.zeros_like(m, dtype=bool)
    sizes = []
    for y0 in range(h):
        for x0 in range(w):
            if m[y0, x0] and not seen[y0, x0]:
                stack, n = [(y0, x0)], 0
                seen[y0, x0] = True
                while stack:
                    y, x = stack.pop()
                    n += 1
                    for yy, xx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
                        if 0 <= yy < h and 0 <= xx < w and m[yy, xx] and not seen[yy, xx]:
                            seen[yy, xx] = True
                            stack.append((yy, xx))
                sizes.append(n)
    return sorted(sizes, reverse=True)


def sprite_score(raw, key):
    """1.0 = one clean subject inside the frame. Cut-off edges and stray pieces cost points."""
    im = Image.open(raw)
    m = key_mask(im, key)
    if m.sum() < 0.01 * m.size:
        return 0.0, "empty"
    ys, xs = np.where(m)
    edge = 3
    touch = [n for n, hit in (("top", ys.min() <= edge), ("left", xs.min() <= edge), ("right", xs.max() >= m.shape[1] - 1 - edge)) if hit]
    comps = components(m)
    share = comps[0] / max(1, sum(comps))
    score = share - 0.45 * len(touch)
    note = f"main {share:.0%}" + (f", cut at {'/'.join(touch)}" if touch else "")
    return round(max(0.0, score), 3), note


def grid_score(raw):
    """Share of the 24 walk cells holding one figure clear of the cell borders."""
    im = Image.open(raw).convert("RGB")
    m = white_mask(im)   # the looser flood is right for judging the grid, just not for cleaning
    cw, ch = im.width // 6, im.height // 4
    ok = 0
    for r in range(4):
        for c in range(6):
            cell = m[r * ch:(r + 1) * ch, c * cw:(c + 1) * cw]
            if cell.sum() < 0.03 * cell.size:
                continue
            border = cell[:2].any() or cell[-2:].any() or cell[:, :2].any() or cell[:, -2:].any()
            ok += 0 if border else 1
    return round(ok / 24, 3), f"{ok}/24 cells clean"


def cut_rgba(raw, key=None):
    im = Image.open(raw).convert("RGB")
    m = key_mask(im, key) if key else white_mask(im)
    rgba = im.convert("RGBA")
    rgba.putalpha(Image.fromarray((m * 255).astype(np.uint8)))
    box = rgba.getchannel("A").getbbox()
    return rgba.crop(box) if box else rgba


def place(rgba, size, frac, bg):
    w, h = size
    k = frac * h / rgba.height
    if rgba.width * k > frac * w:
        k = frac * w / rgba.width
    c = rgba.resize((max(1, round(rgba.width * k)), max(1, round(rgba.height * k))), Image.LANCZOS)
    cv = Image.new("RGB", size, bg)
    cv.paste(c, ((w - c.width) // 2, (h - c.height) // 2), c)
    return cv


WALK_BG_THRESH = 22   # the 4-walk LoRA paints pure white; a loose flood also ate white and silver hair


def downscale_cell(cell, f=4):
    """k-centroid style 4x reduction of one walk cell on white, then edge-fringe removal."""
    m = white_mask(cell, WALK_BG_THRESH)
    a = np.asarray(cell.convert("RGB")).astype(np.int32)
    h, w = m.shape[0] // f, m.shape[1] // f
    out = np.zeros((h, w, 4), np.uint8)
    for y in range(h):
        for x in range(w):
            mm = m[y * f:(y + 1) * f, x * f:(x + 1) * f]
            if mm.sum() < (f * f) // 2:
                continue
            px = a[y * f:(y + 1) * f, x * f:(x + 1) * f][mm]
            q = [tuple(v // 24) for v in px]
            mode = Counter(q).most_common(1)[0][0]
            sel = px[[t == mode for t in q]]
            out[y, x, :3] = sel.mean(0).astype(np.uint8)
            out[y, x, 3] = 255
    # near-white pixels on the silhouette edge are leftover background, not part of the sprite
    alpha = out[..., 3] > 0
    for _ in range(1):
        edge = alpha & ~(np.pad(alpha, 1)[2:, 1:-1] & np.pad(alpha, 1)[:-2, 1:-1] & np.pad(alpha, 1)[1:-1, 2:] & np.pad(alpha, 1)[1:-1, :-2])
        white = (out[..., :3].min(-1) > 242)
        kill = edge & white
        out[kill] = 0
        alpha = out[..., 3] > 0
    return Image.fromarray(out, "RGBA")


def make_seamless(im):
    """Blend the image with itself shifted by half: the edges come from the shifted copy, whose
    middle is continuous, so the result wraps without a seam."""
    a = np.asarray(im).astype(np.float32)
    h, w = a.shape[:2]
    sh = np.roll(np.roll(a, h // 2, 0), w // 2, 1)
    y = 1 - np.abs(np.linspace(-1, 1, h))[:, None]
    x = 1 - np.abs(np.linspace(-1, 1, w))[None, :]
    m = np.clip(np.minimum(y, x) * 2.5, 0, 1)[..., None]
    return Image.fromarray((a * m + sh * (1 - m)).astype(np.uint8))


# ---------------------------------------------------------------- the run
class Run:
    def __init__(self, config, url):
        self.config = os.path.abspath(config)
        self.base = os.path.dirname(self.config)
        self.cfg = json.load(open(self.config, encoding="utf-8"))
        self.manifest = json.load(open(os.path.join(self.base, self.cfg.get("manifest", "manifest.json")), encoding="utf-8"))
        self.assets = {a["id"]: a for a in self.manifest["assets"]}
        self.out = os.path.join(self.base, self.cfg.get("out", "batch"))
        os.makedirs(self.out, exist_ok=True)
        self.url = url
        self.server = None
        self.moss = json.load(open(os.path.join(self.base, self.cfg.get("moss_workflow", "moss-sprite-lora_api.json")), encoding="utf-8"))
        self.generated = 0
        self.limit = None
        self.started = time.time()
        self.times = []
        mp = os.path.join(self.base, "picks.json")
        self.manual = json.load(open(mp, encoding="utf-8")) if os.path.exists(mp) else {}
        ap = os.path.join(self.out, "picks-auto.json")
        self.auto = json.load(open(ap, encoding="utf-8")) if os.path.exists(ap) else {}
        self.summary = {}
        self.force = False   # "clean": re-clean every take even if it looks up to date

    def log(self, msg):
        line = time.strftime("%H:%M:%S ") + msg
        print(line, flush=True)
        with open(os.path.join(self.out, "batch.log"), "a", encoding="utf-8") as f:
            f.write(line + "\n")

    def p(self, *parts):
        return os.path.join(self.out, *parts)

    def pick(self, aid):
        return int(self.manual.get(aid) or self.auto.get(aid) or 0)

    def raw(self, aid, take):
        return self.p("raw", aid, f"take-{take:02d}.png")

    def picked_raw(self, aid):
        t = self.pick(aid)
        return self.raw(aid, t) if t and os.path.exists(self.raw(aid, t)) else None

    # ---------------------------------------------------------- ComfyUI
    def connect(self):
        if self.server is None:
            self.server = comfy.find_server(self.url)
            self.log(f"ComfyUI at {self.server.url}")
        return self.server

    def submit(self, wf, dest):
        s = self.connect()
        res = s.post_json("/prompt", {"prompt": wf, "client_id": uuid.uuid4().hex})
        pid = res["prompt_id"]
        deadline = time.time() + self.cfg.get("job_timeout", 900)
        while time.time() < deadline:
            try:
                entry = s.get_json(f"/history/{pid}").get(pid)
            except Exception as e:
                self.log(f"  (ComfyUI didn't answer: {e}; retrying)")
                time.sleep(10)
                continue
            if entry:
                for out in (entry.get("outputs") or {}).values():
                    for img in out.get("images", []):
                        if img.get("type") == "output":
                            os.makedirs(os.path.dirname(dest), exist_ok=True)
                            s.download(img["filename"], img.get("subfolder", ""), "output", dest + ".part")
                            os.replace(dest + ".part", dest)
                            return
                status = (entry.get("status") or {})
                raise RuntimeError(f"ComfyUI finished ({status.get('status_str')}) with no image: "
                                   + json.dumps(status.get("messages", []))[:500])
            time.sleep(1.5)
        raise RuntimeError("timed out waiting for ComfyUI")

    def upload(self, path):
        return self.connect().upload_image(path)

    def wf_moss(self, a, take):
        wf = json.loads(json.dumps(self.moss))
        lora = self.cfg.get("pixel_lora", "pixel-art-moss-image-sft-epoch-10.safetensors")
        strength = float(self.cfg.get("pixel_lora_strength", 0.8)) if a.get("model", "moss_pixel") == "moss_pixel" else 0.0
        wf["lora"]["inputs"].update({"lora_name": lora, "strength_model": strength})
        wf["positive"]["inputs"]["text"] = a["prompt"]
        wf["negative"]["inputs"]["text"] = a.get("negative") or self.manifest.get("negative", "")
        w, h = a.get("gen", [1024, 1024])
        wf["latent"]["inputs"].update({"width": w // 16 * 16, "height": h // 16 * 16, "batch_size": 1})
        wf["sample"]["inputs"]["seed"] = seed_for(a["id"], take)
        wf["save"]["inputs"]["filename_prefix"] = f"lanternfall/{a['id']}"
        return wf

    def wf_qwen(self, a, take, image, prompt, size, loras):
        wf = {"clip": {"class_type": "CLIPLoader", "inputs": {"clip_name": QWEN["clip"], "type": "qwen_image", "device": "default"}},
              "vae": {"class_type": "VAELoader", "inputs": {"vae_name": QWEN["vae"]}},
              "unet": {"class_type": "UNETLoader", "inputs": {"unet_name": QWEN["unet"], "weight_dtype": "default"}}}
        m = ["unet", 0]
        for i, (n, s) in enumerate(loras):
            wf[f"lora{i}"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": m, "lora_name": n, "strength_model": s}}
            m = [f"lora{i}", 0]
        wf["shift"] = {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": m, "shift": 3.1}}
        wf["cfgnorm"] = {"class_type": "CFGNorm", "inputs": {"model": ["shift", 0], "strength": 1.0}}
        wf["fast"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["cfgnorm", 0], "lora_name": QWEN["lightning"], "strength_model": 1.0}}
        wf["load0"] = {"class_type": "LoadImage", "inputs": {"image": image}}
        w, h = size
        wf["scale0"] = {"class_type": "ImageScaleToTotalPixels", "inputs": {"image": ["load0", 0], "upscale_method": "nearest-exact",
                        "megapixels": round(w * h / 1e6, 2), "resolution_steps": 1}}
        for tag, text in (("pos", prompt), ("neg", "")):
            wf[tag] = {"class_type": "TextEncodeQwenImageEditPlus", "inputs": {"clip": ["clip", 0], "vae": ["vae", 0], "prompt": text, "image1": ["scale0", 0]}}
            wf[tag + "m"] = {"class_type": "FluxKontextMultiReferenceLatentMethod", "inputs": {"conditioning": [tag, 0], "reference_latents_method": "index_timestep_zero"}}
        wf.update({
            "latent": {"class_type": "EmptySD3LatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
            "sample": {"class_type": "KSampler", "inputs": {"model": ["fast", 0], "positive": ["posm", 0], "negative": ["negm", 0],
                       "latent_image": ["latent", 0], "seed": seed_for(a["id"], take), "steps": 4, "cfg": 1.0,
                       "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
            "decode": {"class_type": "VAEDecode", "inputs": {"samples": ["sample", 0], "vae": ["vae", 0]}},
            "save": {"class_type": "SaveImage", "inputs": {"images": ["decode", 0], "filename_prefix": f"lanternfall/{a['id']}"}}})
        return wf

    def ref_upload(self, a, size, frac, bg, tag):
        """The chosen hero, cut from its key and placed on a fresh canvas, uploaded to ComfyUI."""
        hero = self.assets[a["ref"]]
        src = self.picked_raw(hero["id"])
        path = self.p("upload", f"{a['ref']}_{tag}.png")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        place(cut_rgba(src, hero["key"]), size, frac, bg).save(path)
        return self.upload(path)

    # ---------------------------------------------------------- per asset
    def ready(self, a):
        if a.get("ref") and not self.picked_raw(a["ref"]):
            return f"needs {a['ref']} first (run its heroes stage)"
        return None

    def generate(self, a):
        """Make the missing takes. Returns how many new images were made."""
        made = 0
        if a["kind"] == "anim":
            for fi, prompt in enumerate(a["frames"], start=2):
                for take in range(1, int(a.get("takes", 2)) + 1):
                    dest = self.p("raw", a["id"], f"f{fi}-take-{take:02d}.png")
                    if os.path.exists(dest):
                        continue
                    if self.limit is not None and self.generated >= self.limit:
                        return made
                    t0 = time.time()
                    img = self.ref_upload(a, (1024, 1024), 0.70, hexrgb(a["key"]), "key1024")
                    self.submit(self.wf_qwen({"id": f"{a['id']}:f{fi}"}, take, img, prompt, (1024, 1024), []), dest)
                    dt = time.time() - t0
                    self.times.append(dt)
                    self.generated += 1
                    made += 1
                    self.log(f"  {a['id']} frame {fi} take {take} in {dt:.0f} s")
            return made
        for take in range(1, int(a.get("takes", 2)) + 1):
            dest = self.raw(a["id"], take)
            if os.path.exists(dest):
                continue
            if self.limit is not None and self.generated >= self.limit:
                return made
            t0 = time.time()
            kind = a["kind"]
            if kind == "walk4":
                img = self.ref_upload(a, (768, 768), 0.80, (255, 255, 255), "white768")
                wf = self.wf_qwen(a, take, img, WALK_PROMPT, (768, 768), [(self.cfg.get("walk_lora", "pixel_4walk_32x48_qwen_image_edit_2511_v1.safetensors"), 1.0)])
            elif kind == "pose":
                img = self.ref_upload(a, (1024, 1024), 0.70, hexrgb(a["key"]), "key1024")
                wf = self.wf_qwen(a, take, img, a["prompt"], (1024, 1024), [])
            elif kind == "repaint":   # Qwen edit of a given picture (e.g. the world map layout), kept edge to edge
                img = self.upload(os.path.join(self.base, a["ref_image"]))
                wf = self.wf_qwen(a, take, img, a["prompt"], tuple(a.get("gen", [1024, 1024])), [])
            else:
                wf = self.wf_moss(a, take)
            self.submit(wf, dest)
            dt = time.time() - t0
            self.times.append(dt)
            self.generated += 1
            made += 1
            self.log(f"  {a['id']} take {take} in {dt:.0f} s")
        return made

    def score(self, a, raw):
        if a["kind"] == "walk4":
            return grid_score(raw)
        if a["kind"] in ("background", "tile", "illustration", "repaint"):
            return 1.0, ""
        return sprite_score(raw, a["key"])

    def clean(self, a, raw, dest):
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        kind = a["kind"]
        if kind == "walk4":
            im = Image.open(raw).convert("RGB")
            cw, ch = im.width // 6, im.height // 4
            fw, fh = a.get("size", [32, 48])
            sheet = Image.new("RGBA", (fw * 6, fh * 4), (0, 0, 0, 0))
            for r in range(4):
                for c in range(6):
                    cell = downscale_cell(im.crop((c * cw, r * ch, (c + 1) * cw, (r + 1) * ch)), max(1, cw // fw))
                    cell = cell.resize((fw, fh), Image.NEAREST) if cell.size != (fw, fh) else cell
                    sheet.alpha_composite(cell, (c * fw, r * fh))
            sheet.save(dest)
            # the in-game standing sprite: facing down, middle walk frame (drawn natively at 32x48)
            sheet.crop((fw, 0, 2 * fw, fh)).save(os.path.join(os.path.dirname(dest), os.path.basename(dest)[:-4] + "-idle.png"))
            json.dump({"frameWidth": fw, "frameHeight": fh, "rows": WALK_ROWS, "cols": WALK_COLS, "idle": [0, 1]},
                      open(dest[:-4] + ".json", "w"), indent=1)
        elif kind in ("background", "illustration", "repaint"):
            Image.open(raw).convert("RGB").resize(tuple(a["size"]), Image.BOX).save(dest)
        elif kind == "tile":
            make_seamless(Image.open(raw).convert("RGB")).resize(tuple(a["size"]), Image.BOX).save(dest)
        else:
            w, h = a["size"]
            anchor = "center" if a["id"].startswith("loc_") else "bottom"
            k = actual_key(Image.open(raw), a["key"])
            key = "#%02X%02X%02X" % tuple(int(v) for v in k)
            r = subprocess.run([sys.executable, os.path.join(HERE, "pixel_clean.py"), "clean", raw, "--out", dest,
                                "--size", str(w), str(h), "--key", key, "--anchor", anchor, "--tolerance", "160"],
                               capture_output=True, text=True)
            if r.returncode or not os.path.exists(dest):
                raise RuntimeError(f"pixel_clean failed for {a['id']}: {(r.stderr or r.stdout)[-400:]}")

    def finish_anim(self, a):
        """Pick the best take of each extra frame, then cut frame 1 (the picked sprite itself) and the
        extra frames at one shared scale, so the sprite keeps its size between frames."""
        import pixel_clean
        d = self.p("raw", a["id"])
        if not os.path.isdir(d):
            return
        ref = self.assets[a["ref"]]
        # frame 1 is the picked sprite on the same canvas the edits started from (same scale and place),
        # so the sprite doesn't jump in size between frame 1 and the edited frames
        first = self.p("upload", f"{a['ref']}_frame1.png")
        os.makedirs(os.path.dirname(first), exist_ok=True)
        place(cut_rgba(self.picked_raw(a["ref"]), ref["key"]), (1024, 1024), 0.70, hexrgb(a["key"])).save(first)
        frames, scores = [first], {}
        for fi in range(2, len(a["frames"]) + 2):
            takes = sorted(int(f[8:10]) for f in os.listdir(d) if re.match(rf"^f{fi}-take-\d\d\.png$", f))
            if not takes:
                return
            sc = {t: sprite_score(os.path.join(d, f"f{fi}-take-{t:02d}.png"), a["key"]) for t in takes}
            best = int(self.manual.get(f"{a['id']}:f{fi}") or max(takes, key=lambda t: (sc[t][0], -t)))
            scores[f"f{fi}"] = {"pick": best, "scores": {str(t): v for t, v in sc.items()}}
            frames.append(os.path.join(d, f"f{fi}-take-{best:02d}.png"))
        crops = [cut_rgba(f, a["key"]) for f in frames]
        tw, th = a["size"]
        scale = max(max(c.width for c in crops) / (tw - 2), max(c.height for c in crops) / (th - 1))
        cw, ch = max(1, int(tw * scale + 0.999)), max(1, int(th * scale + 0.999))
        sheet = Image.new("RGBA", (tw * len(crops), th), (0, 0, 0, 0))
        for i, c in enumerate(crops):
            canvas = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
            canvas.paste(c, ((cw - c.width) // 2, ch - c.height))
            fr = pixel_clean.block_downscale(canvas, (tw, th))
            sheet.alpha_composite(fr.convert("RGBA"), (i * tw, 0))
        tdest = self.p("takes", a["id"], "take-01.png")
        os.makedirs(os.path.dirname(tdest), exist_ok=True)
        sheet.save(tdest)
        dest = self.p("assets", a["file"])
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        sheet.save(dest)
        json.dump({"frameWidth": tw, "frameHeight": th, "frames": len(crops)}, open(dest[:-4] + ".json", "w"), indent=1)
        # a looping preview to judge the motion
        big = [sheet.crop((i * tw, 0, (i + 1) * tw, th)).resize((tw * 4, th * 4), Image.NEAREST) for i in range(len(crops))]
        gif = [Image.alpha_composite(Image.new("RGBA", b.size, BG + (255,)), b).convert("P", palette=Image.ADAPTIVE) for b in big]
        os.makedirs(self.p("review", "anim"), exist_ok=True)
        gif[0].save(self.p("review", "anim", f"{a['id']}.gif"), save_all=True, append_images=gif[1:] + gif[-2:0:-1], duration=150, loop=0)
        self.auto[a["id"]] = 1
        self.summary[a["id"]] = {"stage": a["stage"], "pick": 1, "manual": False, "frames": scores, "file": a["file"],
                                 "scores": {"1": [min((v["scores"][str(v["pick"])][0] for v in scores.values()), default=1.0), "frames"]}}
        self.log(f"  {a['id']}: {len(crops)} frames, picks " + ", ".join(f"{k} take {v['pick']}" for k, v in scores.items()))

    def finish(self, a):
        """Score every take, pick, clean all takes for review and the pick into assets/."""
        if a["kind"] == "anim":
            return self.finish_anim(a)
        takes = sorted(int(f[5:7]) for f in os.listdir(self.p("raw", a["id"])) if TAKE.match(f)) \
            if os.path.isdir(self.p("raw", a["id"])) else []
        if not takes:
            return
        scores = {}
        for t in takes:
            raw = self.raw(a["id"], t)
            scores[t] = self.score(a, raw)
            tdest = self.p("takes", a["id"], f"take-{t:02d}.png")
            if self.force or not os.path.exists(tdest) or os.path.getmtime(tdest) < os.path.getmtime(raw):
                try:
                    self.clean(a, raw, tdest)
                except Exception as e:
                    self.log(f"  ! cleaning {a['id']} take {t}: {e}")
        best = max(takes, key=lambda t: (scores[t][0], -t))
        self.auto[a["id"]] = best
        pick = self.pick(a["id"])
        src = self.p("takes", a["id"], f"take-{pick:02d}.png")
        if os.path.exists(src):
            dest = self.p("assets", a["file"])
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copy(src, dest)
            if a["kind"] == "walk4":
                for extra, name in ((src[:-4] + ".json", dest[:-4] + ".json"), (src[:-4] + "-idle.png", os.path.join(os.path.dirname(dest), "idle.png"))):
                    if os.path.exists(extra):
                        shutil.copy(extra, name)
        flag = "" if scores[pick][0] >= 0.75 else "  << check"
        self.summary[a["id"]] = {"stage": a["stage"], "pick": pick, "manual": a["id"] in self.manual,
                                 "scores": {str(t): s for t, s in scores.items()}, "file": a["file"]}
        self.log(f"  {a['id']}: pick take {pick} ({scores[pick][1] or 'ok'}){' [your pick]' if a['id'] in self.manual else ''}{flag}")

    def save_state(self, stage=None, done=0, total=0):
        json.dump(self.auto, open(self.p("picks-auto.json"), "w"), indent=1)
        old = {}
        sp = self.p("summary.json")
        if os.path.exists(sp):
            old = json.load(open(sp, encoding="utf-8")).get("assets", {})
        old.update(self.summary)
        json.dump({"updated": time.strftime("%Y-%m-%d %H:%M:%S"), "assets": old}, open(sp, "w"), indent=1)
        avg = sum(self.times[-20:]) / max(1, len(self.times[-20:])) if self.times else None
        json.dump({"stage": stage, "done": done, "total": total, "generated_this_run": self.generated,
                   "avg_seconds_per_image": round(avg, 1) if avg else None}, open(self.p("progress.json"), "w"), indent=1)

    # ---------------------------------------------------------- review sheets
    def review(self, stage, ids):
        from PIL import ImageFont
        font = ImageFont.load_default()
        ids = [i for i in ids if os.path.isdir(self.p("takes", i))]
        if not ids:
            return
        per = 10
        for page in range(0, len(ids), per):
            rows = []
            for aid in ids[page:page + per]:
                a = self.assets[aid]
                cells = []
                for f in sorted(os.listdir(self.p("takes", aid))):
                    if not TAKE.match(f):
                        continue
                    t = int(f[5:7])
                    im = Image.open(self.p("takes", aid, f)).convert("RGBA")
                    if a["kind"] == "tile":
                        tl = Image.new("RGBA", (im.width * 3, im.height * 3))
                        for y in range(3):
                            for x in range(3):
                                tl.paste(im, (x * im.width, y * im.height))
                        im = tl
                    s = max(1, min(6, 220 // max(im.size)))
                    if a["kind"] in ("background", "repaint"):
                        im = im.resize((320, round(320 * im.height / im.width)), Image.BOX)
                    elif a["kind"] == "illustration":
                        im = im.resize((im.width * 2, im.height * 2), Image.NEAREST)
                    else:
                        im = im.resize((im.width * s, im.height * s), Image.NEAREST)
                    rp = self.raw(aid, t) if os.path.exists(self.raw(aid, t)) else self.picked_raw(a.get("ref", ""))
                    raw = Image.open(rp).convert("RGB") if rp else Image.new("RGB", (160, 160), BG)
                    raw.thumbnail((160, 160))
                    cv = Image.new("RGBA", (raw.width + im.width + 18, max(raw.height, im.height) + 22), BG + (255,))
                    cv.paste(raw, (4, 18))
                    cv.alpha_composite(im, (raw.width + 12, 18))
                    d = ImageDraw.Draw(cv)
                    sc = self.summary.get(aid, {}).get("scores", {}).get(str(t))
                    d.text((4, 3), f"take {t}" + (f"  {sc[0]:.2f} {sc[1]}" if sc else ""), fill=(230, 230, 230), font=font)
                    if t == self.pick(aid):
                        d.rectangle([0, 0, cv.width - 1, cv.height - 1], outline=(232, 194, 74), width=3)
                    cells.append(cv)
                if not cells:
                    continue
                label = f"{aid}  ->  assets/{a['file']}"
                w = sum(c.width + 8 for c in cells) + 8
                h = max(c.height for c in cells) + 26
                row = Image.new("RGBA", (w, h), (24, 20, 34, 255))
                ImageDraw.Draw(row).text((8, 6), label, fill=(255, 220, 120), font=font)
                x = 8
                for c in cells:
                    row.alpha_composite(c, (x, 22))
                    x += c.width + 8
                rows.append(row)
            if not rows:
                continue
            W, H = max(r.width for r in rows), sum(r.height for r in rows)
            sheet = Image.new("RGB", (W, H), (24, 20, 34))
            y = 0
            for r in rows:
                sheet.paste(r, (0, y), r)
                y += r.height
            os.makedirs(self.p("review"), exist_ok=True)
            out = self.p("review", f"{stage}-{page // per + 1:02d}.png")
            sheet.save(out)
        self.log(f"Review sheets for {stage}: {self.p('review')}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Lanternfall art batch")
    ap.add_argument("--config", required=True)
    ap.add_argument("--url")
    ap.add_argument("--only", nargs="+", help="stage names, asset ids, 'clean' (no generating) or 'review'")
    ap.add_argument("--limit", type=int, help="stop after N new images")
    args = ap.parse_args(argv)
    run = Run(args.config, args.url)
    run.limit = args.limit
    only = args.only or []
    run.force = "clean" in only
    no_gen = "clean" in only or "review" in only
    stages = [s for s in STAGES if s in only] or ([] if any(o in run.assets for o in only) else STAGES)
    ids = [o for o in only if o in run.assets]
    unknown = [o for o in only if o not in run.assets and o not in STAGES and o not in ("clean", "review")]
    if unknown:
        run.log("Unknown names (not a stage or asset id): " + ", ".join(unknown))
        return 2
    todo = []
    for st in STAGES:
        if st in stages or any(run.assets[i]["stage"] == st for i in ids):
            todo.append((st, [a for a in run.manifest["assets"] if a["stage"] == st and (not ids or a["id"] in ids or st in stages)]))
    total = sum(len(l) for _, l in todo)
    run.log(f"Lanternfall batch: {total} assets in {', '.join(s for s, _ in todo)}" + (" (no generating)" if no_gen else "")
            + (f", limit {run.limit} images" if run.limit else ""))
    keep_awake(True)
    failed = {}
    try:
        done = 0
        for st, assets in todo:
            run.log(f"== {st}: {len(assets)} assets")
            for a in assets:
                done += 1
                why = run.ready(a)
                if why:
                    run.log(f"  {a['id']}: skipped, {why}")
                    continue
                try:
                    if not no_gen:
                        run.generate(a)
                    run.finish(a)
                except Exception as e:
                    failed[a["id"]] = str(e)[:300]
                    run.log(f"  ! {a['id']} failed: {e}")
                    run.log(traceback.format_exc(limit=3))
                run.save_state(st, done, total)
                if run.limit is not None and run.generated >= run.limit:
                    break
            run.review(st, [a["id"] for a in assets])
            if run.limit is not None and run.generated >= run.limit:
                run.log(f"Stopped at the limit of {run.limit} new images.")
                break
    finally:
        keep_awake(False)
        run.save_state()
    mins = (time.time() - run.started) / 60
    run.log(f"Finished: {run.generated} new images in {mins:.1f} min, {len(failed)} failed."
            + (" Failed: " + ", ".join(failed) if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
