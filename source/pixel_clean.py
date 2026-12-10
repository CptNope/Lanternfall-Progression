#!/usr/bin/env python3
"""Deterministic sprite cleanup: the same input always gives the same sprite.

Subcommands:
  info     size, colour count, alpha, and estimated fake-pixel scale of images
  palette  build a palette strip from reference images
  clean    cutout -> crop -> block-majority downscale -> palette lock -> PNG
  grid     stitch images into one grid (golden reference sheet / contact sheet)
  slice    animation strip -> N frames at one shared scale, cleaned like `clean`
  pack     frames -> fixed-cell sprite sheet + JSON for Phaser load.spritesheet

Needs Pillow. YAML art bibles need PyYAML.
"""
import argparse
import glob
import json
import math
import os
import sys
from collections import Counter

try:
    from PIL import Image, ImageDraw
except ImportError:
    raise SystemExit("pixel_clean.py needs Pillow: pip install pillow")


def expand(patterns):
    out = []
    for p in patterns:
        hits = sorted(glob.glob(p))
        out.extend(hits if hits else [p])
    missing = [p for p in out if not os.path.exists(p)]
    if missing:
        raise SystemExit("Not found: " + ", ".join(missing))
    return out


def load_bible(path):
    if not path:
        return {}
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if path.endswith(".json"):
        return json.loads(text)
    try:
        import yaml
    except ImportError:
        raise SystemExit("Reading a YAML art bible needs PyYAML: pip install pyyaml (or use a .json bible)")
    return yaml.safe_load(text) or {}


def resolve(path, bible_path):
    if not path or os.path.isabs(path) or os.path.exists(path) or not bible_path:
        return path
    root = os.path.dirname(os.path.dirname(os.path.abspath(bible_path)))
    alt = os.path.join(root, path)
    return alt if os.path.exists(alt) else path


def pixels(im):
    """Pixel list across Pillow versions (getdata is deprecated in newer Pillow)."""
    get = getattr(im, "get_flattened_data", None)
    return list(get() if get else im.getdata())


def parse_keep(text):
    return [hex_to_rgb(h.strip()) for h in text.split(",")] if text else None


def hex_to_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


# ---------------------------------------------------------------- info
def run_lengths_scale(img):
    """Estimate the fake-pixel size: the GCD-ish mode of horizontal run lengths."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    px = rgb.load()
    runs = Counter()
    step = max(1, h // 64)
    for y in range(0, h, step):
        run = 1
        for x in range(1, w):
            if px[x, y] == px[x - 1, y]:
                run += 1
            else:
                if run > 1:
                    runs[run] += 1
                run = 1
    if not runs:
        return 1
    best, best_score = 1, 0
    for s in range(2, 33):
        score = sum(c for r, c in runs.items() if r % s == 0) * s
        if score > best_score * 1.15:
            best, best_score = s, score
    return best


def cmd_info(args):
    for p in expand(args.images):
        im = Image.open(p)
        rgba = im.convert("RGBA")
        bbox = rgba.getchannel("A").getbbox()
        colors = rgba.getcolors(1 << 24)
        n = len([c for c in colors if c[1][3] > 0]) if colors else "many"
        print(f"{p}: {im.size[0]}x{im.size[1]} mode {im.mode}, opaque colours {n}, "
              f"alpha bbox {bbox}, est. pixel scale {run_lengths_scale(im)}")


# ---------------------------------------------------------------- palette
def cmd_palette(args):
    pixels_ = []
    for p in expand(args.images):
        im = cutout(Image.open(p), hex_to_rgb(args.key) if args.key else None, args.tolerance)
        if max(im.size) > 256:
            im.thumbnail((256, 256), Image.NEAREST)
        pixels_.extend(px[:3] for px in pixels(im) if px[3] >= 128)
    if not pixels_:
        raise SystemExit("No opaque pixels found.")
    strip = Image.new("RGB", (len(pixels_), 1))
    strip.putdata(pixels_)
    q = strip.quantize(colors=args.colors, method=Image.Quantize.MAXCOVERAGE, dither=Image.Dither.NONE)
    pal = q.getpalette()[: 3 * args.colors]
    counts = Counter(pixels(q))
    floor = args.min_share * len(pixels_)
    colors = [tuple(pal[3 * i:3 * i + 3]) for i, n in counts.items() if n >= floor]
    colors.sort(key=lambda c: 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2])
    out = Image.new("RGB", (len(colors), 1))
    out.putdata(colors)
    out.save(args.out)
    if args.hex:
        print(",".join("#%02x%02x%02x" % c for c in colors))
    print(f"Palette of {len(colors)} colours -> {args.out}")


def load_palette(path):
    im = Image.open(path).convert("RGB")
    colors = []
    for c in pixels(im):
        if c not in colors:
            colors.append(c)
    if len(colors) > 256:
        raise SystemExit(f"Palette {path} has {len(colors)} colours; max 256.")
    return colors


# ---------------------------------------------------------------- clean
def cutout(im, key=None, tolerance=60, spill=40):
    im = im.convert("RGBA")
    alpha = im.getchannel("A")
    if key is None and alpha.getextrema()[0] < 255:
        return im
    if key is None:
        # guess the key from the four corners when they agree
        w, h = im.size
        corners = [im.getpixel(xy)[:3] for xy in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))]
        if max(max(abs(a - b) for a, b in zip(corners[0], c)) for c in corners) > 24:
            return im
        key = corners[0]
    kr, kg, kb = key
    hi = [i for i, v in enumerate(key) if v >= 200]
    lo = [i for i, v in enumerate(key) if v <= 55]
    primary = hi and lo and len(hi) + len(lo) == 3   # green, magenta, blue ... keys

    def is_bg(px):
        if abs(px[0] - kr) + abs(px[1] - kg) + abs(px[2] - kb) <= tolerance:
            return True
        # anti-aliased fringe: the key's channels still clearly dominate
        return primary and min(px[i] for i in hi) - max(px[i] for i in lo) > spill

    data = [(r, g, b, 0) if is_bg((r, g, b)) else (r, g, b, a) for r, g, b, a in pixels(im)]
    im.putdata(data)
    return im


def fit_box(im, size, anchor, margin):
    """Crop to the subject and place it on a canvas with the target's aspect."""
    bbox = im.getchannel("A").point(lambda a: 255 if a >= 128 else 0).getbbox()
    if bbox:
        im = im.crop(bbox)
    tw, th = size
    inner_w = tw - 2 * margin
    inner_h = th - (margin if anchor == "bottom" else 2 * margin)
    scale = max(im.width / inner_w, im.height / inner_h)
    cw, ch = math.ceil(tw * scale), math.ceil(th * scale)
    canvas = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    x = (cw - im.width) // 2
    # bottom-anchored sprites (billboards, characters) stand on the bottom edge
    y = (ch - im.height) if anchor == "bottom" else (ch - im.height) // 2
    canvas.paste(im, (x, max(0, y)))
    return canvas


def block_downscale(im, size, alpha_cut=0.5, keep=None, keep_share=0.12, keep_dist=110):
    """Each output pixel = majority colour of its block (no blending, no new colours).

    keep: colours that must survive the shrink (glowing eyes, sparks). A block where
    at least keep_share of the opaque pixels are near one of them takes that colour.
    """
    tw, th = size
    w, h = im.size
    src = im.load()
    out = Image.new("RGBA", size, (0, 0, 0, 0))
    dst = out.load()
    for oy in range(th):
        y0, y1 = oy * h // th, max(oy * h // th + 1, (oy + 1) * h // th)
        for ox in range(tw):
            x0, x1 = ox * w // tw, max(ox * w // tw + 1, (ox + 1) * w // tw)
            counts = Counter()
            total = opaque = 0
            for y in range(y0, y1):
                for x in range(x0, x1):
                    r, g, b, a = src[x, y]
                    total += 1
                    if a >= 128:
                        opaque += 1
                        counts[(r >> 2, g >> 2, b >> 2)] += 1
            if total and opaque / total >= alpha_cut and counts:
                if keep:
                    best = None
                    for kc in keep:
                        n = sum(c for (r, g, b), c in counts.items()
                                if abs((r << 2) - kc[0]) + abs((g << 2) - kc[1]) + abs((b << 2) - kc[2]) <= keep_dist)
                        if n >= keep_share * opaque and (best is None or n > best[0]):
                            best = (n, kc)
                    if best:
                        dst[ox, oy] = (*best[1], 255)
                        continue
                r, g, b = counts.most_common(1)[0][0]
                dst[ox, oy] = (r << 2 | r >> 4, g << 2 | g >> 4, b << 2 | b >> 4, 255)
    return out


def lock_palette(im, colors):
    pal_img = Image.new("P", (1, 1))
    flat = [v for c in colors for v in c]
    pal_img.putpalette(flat + flat[:3] * (256 - len(colors)))
    alpha = im.getchannel("A").point(lambda a: 255 if a >= 128 else 0)
    q = im.convert("RGB").quantize(palette=pal_img, dither=Image.Dither.NONE).convert("RGBA")
    q.putalpha(alpha)
    return q


def cmd_clean(args):
    bible = load_bible(args.bible)
    size = tuple(args.size or bible.get("sprite_size") or [48, 48])
    anchor = args.anchor or bible.get("anchor", "bottom")
    key = args.key or bible.get("key_color")
    palette_path = resolve(args.palette or bible.get("palette"), args.bible)
    colors = load_palette(palette_path) if (palette_path and os.path.exists(palette_path) and not args.no_pixel) else None
    if not args.no_pixel and not colors:
        print(f"Warning: no palette at {palette_path!r}; colours are not locked.", file=sys.stderr)

    inputs = expand(args.images)
    if len(inputs) > 1 and not os.path.isdir(args.out) and not args.out.endswith(("/", os.sep)):
        raise SystemExit("With several inputs, --out must be a directory.")
    for p in inputs:
        im = cutout(Image.open(p), hex_to_rgb(key) if key else None, args.tolerance)
        im = fit_box(im, size, anchor, args.margin)
        if args.no_pixel:
            alpha = im.getchannel("A")
            im = im.resize(size, Image.LANCZOS)
            im.putalpha(alpha.resize(size, Image.LANCZOS))
        else:
            im = block_downscale(im, size, keep=parse_keep(args.keep), keep_share=args.keep_share, keep_dist=args.keep_dist)
            if colors:
                im = lock_palette(im, colors)
        dest = os.path.join(args.out, os.path.splitext(os.path.basename(p))[0] + ".png") \
            if (len(inputs) > 1 or os.path.isdir(args.out)) else args.out
        os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
        im.save(dest, optimize=True)
        msg = f"{p} -> {dest} ({size[0]}x{size[1]}"
        if colors:
            msg += f", {len([c for c in im.getcolors(1 << 16) if c[1][3]])} colours"
        print(msg + ")")
        if args.preview:
            prev = os.path.splitext(dest)[0] + f".x{args.preview}.png"
            im.resize((size[0] * args.preview, size[1] * args.preview), Image.NEAREST).save(prev)


# ---------------------------------------------------------------- slice
def find_segments(alpha, n):
    """Columns holding the subject, split into n figures at the widest empty gaps."""
    w, h = alpha.size
    px = alpha.load()
    occ = [sum(1 for y in range(0, h, 2) if px[x, y] >= 128) for x in range(w)]
    thresh = max(1, max(occ) * 0.02)
    cols = [x for x in range(w) if occ[x] > thresh]
    if not cols:
        return None
    runs, start, prev = [], cols[0], cols[0]
    for x in cols[1:]:
        if x != prev + 1:
            runs.append((start, prev + 1)); start = x
        prev = x
    runs.append((start, prev + 1))
    # merge runs separated by tiny gaps until n remain
    while len(runs) > n:
        gaps = [(runs[i + 1][0] - runs[i][1], i) for i in range(len(runs) - 1)]
        _, i = min(gaps)
        runs[i:i + 2] = [(runs[i][0], runs[i + 1][1])]
    return runs if len(runs) == n else None


def cmd_slice(args):
    bible = load_bible(args.bible)
    size = tuple(args.size or bible.get("sprite_size") or [64, 64])
    key = args.key or bible.get("key_color")
    palette_path = resolve(args.palette or bible.get("palette"), args.bible)
    colors = load_palette(palette_path) if palette_path and os.path.exists(palette_path) else None
    im = cutout(Image.open(args.strip), hex_to_rgb(key) if key else None, args.tolerance)
    alpha = im.getchannel("A")
    runs = find_segments(alpha, args.frames)
    if runs is None:
        print(f"Couldn't find {args.frames} separate figures; slicing into equal widths.", file=sys.stderr)
        step = im.width / args.frames
        runs = [(round(i * step), round((i + 1) * step)) for i in range(args.frames)]
    crops = []
    for x0, x1 in runs:
        c = im.crop((x0, 0, x1, im.height))
        bb = c.getchannel("A").point(lambda a: 255 if a >= 128 else 0).getbbox()
        crops.append(c.crop(bb) if bb else c)
    # one scale for every frame, so the character doesn't change size between frames
    tw, th = size
    inner_w, inner_h = tw - 2 * args.margin, th - args.margin
    scale = max(max(c.width for c in crops) / inner_w, max(c.height for c in crops) / inner_h)
    cw, ch = math.ceil(tw * scale), math.ceil(th * scale)
    os.makedirs(args.out, exist_ok=True)
    for i, c in enumerate(crops, 1):
        canvas = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        canvas.paste(c, ((cw - c.width) // 2, ch - c.height))
        fr = block_downscale(canvas, size, keep=parse_keep(args.keep), keep_share=args.keep_share, keep_dist=args.keep_dist)
        if colors:
            fr = lock_palette(fr, colors)
        dest = os.path.join(args.out, f"{args.name}_f{i}.png")
        fr.save(dest, optimize=True)
        if args.preview:
            fr.resize((tw * args.preview, th * args.preview), Image.NEAREST).save(os.path.splitext(dest)[0] + f".x{args.preview}.png")
        print(f"frame {i}: columns {runs[i-1][0]}-{runs[i-1][1]} -> {dest}")


# ---------------------------------------------------------------- grid / pack
def cmd_grid(args):
    files = expand(args.images)
    ims = [Image.open(p).convert("RGBA") for p in files]
    cell = args.cell or max(max(i.size) for i in ims)
    cols = args.cols or math.ceil(math.sqrt(len(ims)))
    rows = math.ceil(len(ims) / cols)
    label_h = 14 if args.label else 0
    bg = (0, 0, 0, 0) if args.transparent else (128, 128, 128, 255)
    sheet = Image.new("RGBA", (cols * cell, rows * (cell + label_h)), bg)
    draw = ImageDraw.Draw(sheet)
    for i, (p, im) in enumerate(zip(files, ims)):
        im = im.copy()
        if max(im.size) > cell:
            im.thumbnail((cell, cell), Image.LANCZOS)
        elif max(im.size) * 2 <= cell:
            k = cell // max(im.size)
            im = im.resize((im.width * k, im.height * k), Image.NEAREST)
        cx, cy = (i % cols) * cell, (i // cols) * (cell + label_h)
        sheet.alpha_composite(im, (cx + (cell - im.width) // 2, cy + (cell - im.height) // 2))
        if args.label:
            draw.text((cx + 3, cy + cell + 1), f"{i}: {os.path.basename(p)[:28]}", fill=(255, 255, 255, 255))
    sheet.save(args.out)
    print(f"{len(ims)} images -> {args.out} ({cols}x{rows}, cell {cell}px)")


def cmd_pack(args):
    files = expand(args.images)
    ims = [Image.open(p).convert("RGBA") for p in files]
    fw = max(i.width for i in ims)
    fh = max(i.height for i in ims)
    cols = args.cols or len(ims)
    rows = math.ceil(len(ims) / cols)
    sheet = Image.new("RGBA", (cols * fw, rows * fh), (0, 0, 0, 0))
    for i, im in enumerate(ims):
        x, y = (i % cols) * fw, (i // cols) * fh
        sheet.paste(im, (x + (fw - im.width) // 2, y + fh - im.height))
    sheet.save(args.out, optimize=True)
    meta = {"image": os.path.basename(args.out), "frameWidth": fw, "frameHeight": fh,
            "frames": len(ims), "columns": cols, "sources": [os.path.basename(f) for f in files]}
    with open(os.path.splitext(args.out)[0] + ".json", "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
    print(f"{len(ims)} frames -> {args.out} ({fw}x{fh} cells). Phaser: "
          f"this.load.spritesheet(key, '{os.path.basename(args.out)}', {{ frameWidth: {fw}, frameHeight: {fh} }})")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    i = sub.add_parser("info"); i.add_argument("images", nargs="+"); i.set_defaults(fn=cmd_info)

    pa = sub.add_parser("palette")
    pa.add_argument("images", nargs="+")
    pa.add_argument("--colors", type=int, default=24)
    pa.add_argument("--out", default="art/palette.png")
    pa.add_argument("--hex", action="store_true", help="also print hex list")
    pa.add_argument("--key", help="background colour to ignore (default: alpha, else corners)")
    pa.add_argument("--tolerance", type=int, default=60)
    pa.add_argument("--min-share", type=float, default=0.005, help="drop colours covering less than this share")
    pa.set_defaults(fn=cmd_palette)

    c = sub.add_parser("clean")
    c.add_argument("images", nargs="+")
    c.add_argument("--out", required=True, help="file (one input) or directory")
    c.add_argument("--bible", help="art bible for size, palette, anchor, key colour")
    c.add_argument("--size", type=int, nargs=2, metavar=("W", "H"))
    c.add_argument("--palette")
    c.add_argument("--anchor", choices=["bottom", "center"])
    c.add_argument("--key", help="background colour to remove, e.g. '#00ff00' (default: alpha, else corners)")
    c.add_argument("--tolerance", type=int, default=60, help="key colour distance (sum of RGB diffs)")
    c.add_argument("--margin", type=int, default=1, help="empty pixels around the subject")
    c.add_argument("--no-pixel", action="store_true", help="painted style: cutout + smooth resize only")
    c.add_argument("--keep", help="comma-separated hex colours that must survive the shrink, e.g. glowing eyes")
    c.add_argument("--keep-share", type=float, default=0.12, help="share of a block that keeps a --keep colour")
    c.add_argument("--keep-dist", type=int, default=110, help="how close (sum of RGB differences) a pixel must be to a --keep colour")
    c.add_argument("--preview", type=int, help="also write an N× nearest-neighbour preview")
    c.set_defaults(fn=cmd_clean)

    g = sub.add_parser("grid")
    g.add_argument("images", nargs="+")
    g.add_argument("--out", required=True)
    g.add_argument("--cols", type=int)
    g.add_argument("--cell", type=int, help="cell size in px (default: largest image)")
    g.add_argument("--label", action="store_true", help="index + filename under each cell")
    g.add_argument("--transparent", action="store_true")
    g.set_defaults(fn=cmd_grid)

    sl = sub.add_parser("slice")
    sl.add_argument("strip")
    sl.add_argument("--frames", type=int, required=True)
    sl.add_argument("--name", required=True, help="output base name, frames become <name>_f1.png ...")
    sl.add_argument("--out", required=True, help="directory")
    sl.add_argument("--bible")
    sl.add_argument("--size", type=int, nargs=2, metavar=("W", "H"))
    sl.add_argument("--palette")
    sl.add_argument("--key")
    sl.add_argument("--tolerance", type=int, default=60)
    sl.add_argument("--margin", type=int, default=1)
    sl.add_argument("--keep", help="comma-separated hex colours that must survive the shrink, e.g. glowing eyes")
    sl.add_argument("--keep-share", type=float, default=0.12, help="share of a block that keeps a --keep colour")
    sl.add_argument("--keep-dist", type=int, default=110, help="how close (sum of RGB differences) a pixel must be to a --keep colour")
    sl.add_argument("--preview", type=int)
    sl.set_defaults(fn=cmd_slice)

    k = sub.add_parser("pack")
    k.add_argument("images", nargs="+")
    k.add_argument("--out", required=True)
    k.add_argument("--cols", type=int, help="frames per row (default: all in one row)")
    k.set_defaults(fn=cmd_pack)

    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
