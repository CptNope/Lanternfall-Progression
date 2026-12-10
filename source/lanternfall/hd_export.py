"""Lanternfall full-resolution art pack.

For every asset with a picked take, cut the ORIGINAL high-resolution render (batch/raw) instead of the
pixel-art reduction, and save it as WebP at 4x the game size into batch/assets/hd/<same path>.webp, on a
canvas of exactly 4x the pixel asset's size so it lines up with it. Writes batch/assets/hd/index.json.
Animation strips are left out (the game uses the HD still with a gentle bob instead).
Run from sprite-tools:  python lanternfall/hd_export.py
"""
import json, os, sys, time
import numpy as np
from PIL import Image, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from lanternfall_batch import actual_key, key_mask, white_mask, make_seamless, WALK_BG_THRESH, TAKE  # noqa

F = 4
B = os.path.join(HERE, "batch")
OUT = os.path.join(B, "assets", "hd")
man = json.load(open(os.path.join(HERE, "manifest.json"), encoding="utf-8"))["assets"]
picks = {}
for f in ("picks-auto.json", "picks.json"):
    p = os.path.join(B if f.startswith("picks-auto") else HERE, f)
    if os.path.exists(p):
        picks.update(json.load(open(p)))


def raw_of(aid):
    d = os.path.join(B, "raw", aid)
    if not os.path.isdir(d):
        return None
    takes = sorted(int(f[5:7]) for f in os.listdir(d) if TAKE.match(f))
    if not takes:
        return None
    t = picks.get(aid, takes[0])
    t = t if t in takes else takes[0]
    return os.path.join(d, f"take-{t:02d}.png")


def despill(rgba, key):
    """Pull the key colour out of the soft edge, so no green/magenta halo shows at full resolution."""
    a = np.asarray(rgba).astype(np.float32)
    al = a[..., 3] > 0
    edge = np.asarray(Image.fromarray((~al * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(7))) > 0
    band = edge & al
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    kr, kg, kb = key
    if kg > 200 and kr < 80:          # green key
        g[band] = np.minimum(g[band], np.maximum(r[band], b[band]))
    else:                              # magenta key
        m = np.maximum(np.minimum(r[band], b[band]) - g[band], 0)
        r[band] -= m * 0.85; b[band] -= m * 0.85
    # soften the 1-px edge a little
    alpha = Image.fromarray(a[..., 3].astype(np.uint8)).filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(0.6))
    a[..., 3] = np.asarray(alpha)
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8), "RGBA")


def cut(raw, keyhex):
    im = Image.open(raw).convert("RGB")
    k = actual_key(im, keyhex)
    kh = "#%02X%02X%02X" % tuple(int(v) for v in k)
    m = key_mask(im, kh)
    rgba = im.convert("RGBA"); rgba.putalpha(Image.fromarray((m * 255).astype(np.uint8)))
    rgba = despill(rgba, tuple(int(v) for v in k))
    box = rgba.getchannel("A").getbbox()
    return rgba.crop(box) if box else rgba


def fit(rgba, size, anchor="bottom"):
    W, H = size
    k = min(W / rgba.width, H / rgba.height)
    c = rgba.resize((max(1, round(rgba.width * k)), max(1, round(rgba.height * k))), Image.LANCZOS)
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    out.paste(c, ((W - c.width) // 2, (H - c.height) // 2 if anchor == "center" else H - c.height), c)
    return out


def walk(raw):
    im = Image.open(raw).convert("RGB")
    cw, ch = im.width // 6, im.height // 4
    fw, fh = 32 * F, 48 * F
    sheet = Image.new("RGBA", (fw * 6, fh * 4), (0, 0, 0, 0))
    for r in range(4):
        for c in range(6):
            cell = im.crop((c * cw, r * ch, (c + 1) * cw, (r + 1) * ch))
            m = white_mask(cell, thresh=WALK_BG_THRESH)
            a = cell.convert("RGBA"); a.putalpha(Image.fromarray((m * 255).astype(np.uint8)))
            a = a.filter(ImageFilter.SMOOTH) if False else a
            if a.size != (fw, fh):
                a = a.resize((fw, fh), Image.LANCZOS)
            sheet.alpha_composite(a, (c * fw, r * fh))
    return sheet


# several entries can write the same file (redos): like the pixel pack, the last one with a render wins
last = {}
for a in man:
    if a["kind"] != "anim" and raw_of(a["id"]):
        last[a["file"]] = a
LIMIT = float(sys.argv[1]) if len(sys.argv) > 1 else 1e9   # seconds; run again to carry on
done, skipped, t0 = [], 0, time.time()
for a in last.values():
    kind = a["kind"]
    raw = raw_of(a["id"])
    dest = os.path.join(OUT, a["file"][:-4] + ".webp")
    if os.path.exists(dest) and os.path.getmtime(dest) > os.path.getmtime(raw):
        done.append(a["file"]); continue
    if time.time() - t0 > LIMIT:
        skipped += 1; continue
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    try:
        w, h = a.get("size", [32, 32])
        if kind == "walk4":
            img = walk(raw)
        elif kind in ("background", "illustration", "repaint"):
            im = Image.open(raw).convert("RGB")
            k = min(F, im.width / w, im.height / h)
            img = im.resize((round(w * k), round(h * k)), Image.LANCZOS)
        elif kind == "tile":
            img = make_seamless(Image.open(raw).convert("RGB")).resize((w * F, h * F), Image.LANCZOS)
        else:
            img = fit(cut(raw, a.get("key", "#00FF00")), (w * F, h * F), "center" if a["id"].startswith(("loc", "locf", "locg")) else "bottom")
        img.save(dest, "WEBP", quality=88, method=4)
        done.append(a["file"])
    except Exception as e:
        print("  !", a["id"], e)
    if len(done) % 50 == 0:
        print(f"{len(done)} done, {time.time() - t0:.0f} s", flush=True)
json.dump(sorted(set(done)), open(os.path.join(OUT, "index.json"), "w"))
mb = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(OUT) for f in fs) / 1e6
print(f"HD pack: {len(set(done))} of {len(last)} pictures, {mb:.1f} MB, {skipped} still to do, {time.time() - t0:.0f} s")
