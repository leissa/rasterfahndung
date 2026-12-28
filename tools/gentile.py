#!/usr/bin/env python3
"""Draw an object with a local image model and convert it to .tiles, several variants at a time.

It cuts the object out of its flat backdrop, shrinks it, stretches its contrast and hands it to tools/sheet2tiles.py's
quantizer.
Everything goes to build/gentile/<name>/: the pictures as generated, one .tiles per variant, and preview.png with each
picture next to what became of it.
Expect a starting point to be touched up by hand, not a finished tile.
Things with a few big shapes work, a well or a rock; fine texture does not survive 12 pixels a tile, so ask for big
leaves, or draw it by hand.  The same goes for terrain, which this does not do at all.

  tools/gentile.py "round leafy bush" --name bush                       # 4 variants of 2x2 tiles
  tools/gentile.py "small stone well" --name well --size 2x2 --colors 0,5,11,12,15
  tools/gentile.py --from build/gentile/bush/*_[0-9].png --name bush --size 1x1   # convert again, without the model

The backdrop becomes the shared %00, --bg, and so does what the object has in that colour.
--colors matters most: name the few palette indices the object should be made of.
The same --seed draws the same pictures again; every run prints the one it used.

It needs sd-cli from stable-diffusion.cpp in the path and three files in --models, by default ~/models/sd:
flux-2-klein-4b-*.gguf, Qwen3-4B-*.gguf and full_encoder_small_decoder.safetensors.
FLUX.2 klein 4B is Apache 2.0; the 9B is not free, so do not use it for this repo.
"""
import argparse
import glob
import os
import random
import subprocess
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import c64gfx as gfx
from sheet2tiles import parse_pair, quantize, tiles_source

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# The backdrop's colour for the prompt, in VIC order.
WORDS = ["black", "white", "dark red", "cyan", "purple", "green", "dark blue", "pale yellow",
         "orange", "dark brown", "salmon pink", "dark grey", "medium grey", "light green", "light blue", "light grey"]
LUMINANCE = np.array([0.299, 0.587, 0.114])
BACKDROP_DISTANCE = 0.06    # in Oklab: how far from the backdrop a pixel has to be to belong to the object


def model_file(folder, pattern):
    found = sorted(glob.glob(os.path.join(folder, pattern)))
    if not found:
        raise SystemExit(f"{folder}: no {pattern} -- see the docstring for the files it needs")
    return found[-1]        # Q8 rather than Q4, if both are there


def generate(a, size, out):
    """Run the model and return the pictures' paths."""
    w, h = size
    # The model wants multiples of 16 and about 400k pixels, whatever the shape.
    scale = (a.pixels / (w * 24 * h * 16)) ** 0.5
    width, height = (max(256, round(v * scale / 16) * 16) for v in (w * 24, h * 16))
    # Naming the palette in the prompt was tried: the model then draws polished balls in those colours rather than the
    # object.  Let it draw naturally, and leave the colours to stretch() and the quantizer.
    prompt = (f"16-bit pixel art, top-down view, a single {a.prompt} with bright highlights and dark shadows "
              f"on a flat plain {WORDS[a.bg]} background")
    seed = random.randrange(2 ** 31) if a.seed is None else a.seed
    print(f"seed {seed}, {width}x{height}: {prompt}", flush=True)
    paths = [os.path.join(out, f"{a.name}_{i}.png") for i in range(a.count)]
    for path in paths:
        if os.path.exists(path):
            os.remove(path)     # so that a failed run cannot pass off an earlier picture as its own
    subprocess.run(["sd-cli", "--diffusion-model", model_file(a.models, "flux-2-klein-4b-*.gguf"),
                    "--llm", model_file(a.models, "Qwen3-4B-*.gguf"),
                    "--vae", model_file(a.models, "full_encoder_small_decoder.safetensors"),
                    "--cfg-scale", "1.0", "--steps", "4", "--sampling-method", "euler",
                    "-W", str(width), "-H", str(height), "-s", str(seed), "-b", str(a.count),
                    "-p", prompt, "--output-begin-idx", "0", "-o", os.path.join(out, f"{a.name}_%d.png")], check=True)
    missing = [p for p in paths if not os.path.exists(p)]
    if missing:
        raise SystemExit(f"sd-cli did not write {', '.join(missing)}")
    return paths


def cut_out(rgb, aspect):
    """Crop to the object, widened to the aspect ratio, and say which pixels are its backdrop."""
    edge = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]])
    backdrop = np.median(edge, axis=0)
    lab = gfx.oklab(rgb)
    away = np.sqrt(((lab - gfx.oklab(backdrop[None, None, :])) ** 2).sum(-1)) > BACKDROP_DISTANCE
    # A row or column counts from 1% on, so that a speck in the backdrop does not widen the crop.
    rows = np.flatnonzero(away.mean(1) > 0.01)
    cols = np.flatnonzero(away.mean(0) > 0.01)
    if not len(rows) or not len(cols):
        return rgb, away
    y0, y1, x0, x1 = rows[0], rows[-1] + 1, cols[0], cols[-1] + 1
    w, h = max(x1 - x0, (y1 - y0) * aspect), max(y1 - y0, (x1 - x0) / aspect)
    w, h = round(w * 1.04), round(h * 1.04)
    left, top = round((x0 + x1 - w) / 2), round((y0 + y1 - h) / 2)
    # The crop may reach past the picture; what is out there is backdrop.
    out = np.broadcast_to(backdrop, (h, w, 3)).astype(np.uint8).copy()
    mask = np.zeros((h, w), dtype=bool)
    sy, sx = slice(max(0, top), min(rgb.shape[0], top + h)), slice(max(0, left), min(rgb.shape[1], left + w))
    dy, dx = slice(sy.start - top, sy.stop - top), slice(sx.start - left, sx.stop - left)
    out[dy, dx], mask[dy, dx] = rgb[sy, sx], away[sy, sx]
    return out, mask


def stretch(rgb, mask, colors, amount):
    """Spread the object's lightness over the range its colours have, leaving the hue alone."""
    if not mask.any() or amount == 0:
        return rgb.astype(np.float64)
    luma = rgb @ LUMINANCE
    lo, hi = np.percentile(luma[mask], (5, 97))
    levels = gfx.PALETTE[colors] @ LUMINANCE
    wanted = levels.min() + (luma - lo) / max(hi - lo, 1) * (levels.max() - levels.min())
    return np.clip(rgb + amount * (wanted - luma)[..., None], 0, 255)


def convert(path, size, colors, a):
    """One picture as (crop, palette indices)."""
    w, h = size
    rgb = np.asarray(Image.open(path).convert("RGB"), dtype=np.uint8)
    crop, mask = cut_out(rgb, w * 24 / (h * 16))
    target = (w * gfx.MC_PER_TILE, h * gfx.ROWS_PER_TILE)
    small = np.asarray(Image.fromarray(crop).resize(target, Image.BOX), dtype=np.uint8)
    inside = np.asarray(Image.fromarray(mask.astype(np.uint8) * 255).resize(target, Image.BOX)) >= 128
    # Only now, because shrinking averages the small highlights away.
    art = stretch(small, inside, colors, a.contrast)
    art[~inside] = gfx.PALETTE[a.bg]
    return crop, quantize(art.astype(np.uint8), np.ones(inside.shape, dtype=bool), a.bg, colors)


def preview(results, size, bg, path, zoom=6):
    """One row per variant: the crop, and the tiles at the same size with some ground around them."""
    w, h = size[0] * 24 * zoom, size[1] * 16 * zoom
    gap = 4 * zoom
    sheet = Image.new("RGB", (2 * w + 3 * gap, len(results) * (h + gap) + gap), tuple(int(v) for v in gfx.PALETTE[bg]))
    for i, (crop, idx) in enumerate(results):
        y = gap + i * (h + gap)
        sheet.paste(Image.fromarray(crop).resize((w, h), Image.BOX), (gap, y))
        sheet.paste(Image.fromarray(gfx.PALETTE[idx].astype(np.uint8)).resize((w, h), Image.NEAREST), (2 * gap + w, y))
    sheet.save(path)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("prompt", nargs="?", help="the object, e.g. 'round leafy bush'")
    p.add_argument("--from", dest="pictures", nargs="+", metavar="PNG", help="convert these instead of generating")
    p.add_argument("--name", required=True, help="the block's name, and the directory's")
    p.add_argument("--size", default="2x2", help="in tiles, WxH")
    p.add_argument("-n", "--count", type=int, default=4, help="variants to generate")
    p.add_argument("--seed", type=int, default=None, help="default: a random one")
    p.add_argument("--bg", type=int, default=5, help="palette index of the shared %%00; 5 is green")
    p.add_argument("--colors", default="0,5,11,13", help="palette indices the object may use")
    p.add_argument("--contrast", type=float, default=0.5, help="0 leaves the lightness as generated, 1 spreads it fully")
    p.add_argument("--chroma", type=float, default=1.0,
                   help="weight of hue against lightness when matching colours; below 1 grey stone gets green specks")
    p.add_argument("--pixels", type=int, default=768 * 512, help="size of the generated picture")
    p.add_argument("--models", default=os.path.expanduser("~/models/sd"), help="where the model files are")
    a = p.parse_args()
    if bool(a.prompt) == bool(a.pictures):
        p.error("give either a prompt or --from")

    gfx.configure(chroma=a.chroma)
    size = parse_pair(a.size)
    colors = sorted({int(v, 0) for v in a.colors.split(",")} | {a.bg})
    if len(colors) < 3 or not all(0 <= c < 16 for c in colors):
        p.error("--colors needs at least three palette indices, 0-15, counting --bg")
    out = os.path.join(ROOT, "build", "gentile", a.name)
    os.makedirs(out, exist_ok=True)

    pictures = a.pictures or generate(a, size, out)
    results = []
    for path in pictures:
        crop, idx = convert(path, size, colors, a)
        results.append((crop, idx))
        stem = os.path.splitext(os.path.basename(path))[0]
        text, used = tiles_source([(a.name, *size, idx)], a.bg, "tools/gentile.py", os.path.basename(path))
        target = os.path.join(out, stem + ".tiles")
        with open(target, "w") as f:
            f.write(text)
        print(f"{os.path.relpath(target)}: {used} colours")
    sheet = os.path.join(out, "preview.png")
    preview(results, size, a.bg, sheet)
    print(f"{os.path.relpath(sheet)}: {len(results)} variants, the picture left and its tiles right")


if __name__ == "__main__":
    main()
