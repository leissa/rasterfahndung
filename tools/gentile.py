#!/usr/bin/env python3
"""Draw objects with a local image model and convert them to .tiles: one at a time, or a whole set from a recipe.

  tools/gentile.py "small stone well" --name well --size 2x2 --of stone,wood   # 4 variants of one object
  tools/gentile.py --from build/gentile/well/well_*.png --name well --size 1x1 --of stone,wood   # convert again only
  tools/gentile.py --recipe assets/tiles/woods.recipe                          # a set -> assets/tiles/woods.tiles
  tools/gentile.py --recipe assets/tiles/woods.recipe --only oak,pine          # look at two of its objects again

The pictures and a preview.png of every variant, picture above and tiles below, go to build/gentile/<name>/.
Look at that, choose, and touch up what came out by hand; it is a starting point.

**A recipe is a .tiles source**, see tools/mktiles.py, with one directive more, which becomes an object or a tile:

  draw <name> WxH [on G] [wall|water|hurts]
      prompt  what to draw, in a few words
      of      the materials it is made of, a list out of MATERIALS below
      seed    of the first variant; default 1.  Another one draws other pictures.
      pick    which variant to take, from 0 on; default 0
      style   round (the default) or fine, which has more detail and suits big things only
      fill    how much of its tiles it may take up, in percent; default 100
      back    the colour to draw it on; default magenta, which is no good for red or purple things: say green for those

Pictures are only drawn when there are none for this prompt, style, size and seed, so changing the rest costs nothing.
The .tiles is overwritten each time: edit the recipe, or stop using it once you draw in the .tiles by hand.

How a picture becomes tiles, and why it is not simply the nearest colours:

  - it is drawn on magenta, which nothing in a landscape is, and everything of that hue goes, the shadow on the ground too.
  - every pixel belongs to the material whose hue is nearest, and a material is a ramp of VIC colours from dark to light.
    The VIC has two greens, so the nearest colour to a dark green is grey or brown at random; the ramp decides it once.
  - what is nearly black stays black, and the silhouette gets a black outline where it lost it.
  - a char cell with too many colours gives up the least missed, gfx.fit_cells.

Fine texture does not survive 12 pixels a tile, terrain least of all: draw that by hand.

It needs sd-cli from stable-diffusion.cpp in the path and three files in --models, by default ~/models/sd:
flux-2-klein-4b-*.gguf, Qwen3-4B-*.gguf and full_encoder_small_decoder.safetensors.
FLUX.2 klein 4B is Apache 2.0; the 9B is not free, so do not use it for this repo.
"""
import argparse
import glob
import itertools
import os
import random
import subprocess
import sys

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import c64gfx as gfx
from sheet2tiles import parse_pair, tiles_source

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "build", "gentile")

STYLES = {
    "round": "chunky 8-bit pixel art icon, a single cartoon {}, thick black outline, simple cel shading with three tones, "
             "on a flat plain {} background",
    "fine": "16-bit pixel art, a single {} for a role-playing game map, seen from the front and slightly above, "
            "black outline, bright highlights on the upper left, dark shadows at the lower right, "
            "on a flat plain {} background, no ground, no shadow on the ground",
}

# Material: its hue in Oklab in degrees, None for no hue at all, and its colours from dark to light.  Black is not in
# there, every material has it for what is nearly black.  Leaves have brown for their dark side because the wood next to
# them has it too, which leaves a char cell with both one colour more.
BLACK, WHITE, RED, CYAN, PURPLE, GREEN, BLUE, YELLOW, ORANGE, BROWN, LIGHT_RED, DARK_GREY, GREY, LIGHT_GREEN, \
    LIGHT_BLUE, LIGHT_GREY = range(16)
MATERIALS = {
    "leaf": (138, [BROWN, GREEN, LIGHT_GREEN]),
    "needle": (145, [BROWN, GREEN, GREEN, LIGHT_GREEN]),     # the same, but darker
    "wood": (58, [BROWN, ORANGE]),
    "stone": (None, [DARK_GREY, GREY, LIGHT_GREY]),
    "white": (None, [GREY, LIGHT_GREY, WHITE]),
    "dark": (None, [DARK_GREY, GREY]),
    "red": (28, [RED, LIGHT_RED]),
    "yellow": (98, [ORANGE, YELLOW]),
    "blue": (258, [BLUE, LIGHT_BLUE]),
    "purple": (318, [PURPLE, LIGHT_RED]),
    "plant": (138, [GREEN, LIGHT_GREEN]),                    # leaves that have no wood next to them
    "sandstone": (72, [BROWN, ORANGE, YELLOW]),
    "bone": (None, [GREY, LIGHT_GREY, WHITE, WHITE]),
    "glow": (225, [BLUE, LIGHT_BLUE, CYAN]),
    "fire": (75, [RED, ORANGE, YELLOW]),
    "black_stone": (None, [BLACK, DARK_GREY, GREY]),
    # For a white background, where white costs a cell nothing.
    "fir": (145, [GREEN]),                                   # under snow: black is its dark side, snow its light one
    "snow": (None, [LIGHT_BLUE, WHITE, WHITE]),
    # Snow and stone have no hue to tell them apart, only that snow is far lighter.
    "snowy_stone": (None, [DARK_GREY, GREY, GREY, LIGHT_GREY, WHITE, WHITE, WHITE, WHITE]),
    "ice": (225, [LIGHT_BLUE, CYAN, WHITE]),
}
NEARLY_BLACK = 0.27         # Oklab lightness
GREYISH = 0.035             # Oklab chroma below which a pixel has no hue worth asking for
PIXELS = 384 * 384          # of a generated picture: more only adds detail that is lost again
PIXEL_ASPECT = 0.94         # a PAL pixel's width against its height
PREVIEW = 5                 # C64 pixels to preview pixels


class Draw:
    """One object to draw: its directive's words, and the indented lines below it."""

    def __init__(self, name, size, tail="", **options):
        self.name, self.size, self.tail = name, size, tail
        self.prompt = options.pop("prompt", "")
        self.of = options.pop("of", "leaf wood").replace(",", " ").split()
        self.seed = int(options.pop("seed", 1))
        self.pick = int(options.pop("pick", 0))
        self.style = options.pop("style", "round")
        self.fill = int(options.pop("fill", 100))
        self.back = options.pop("back", "magenta")
        if options:
            raise SystemExit(f"{name}: unknown {', '.join(options)}")
        for word, known in [(m, MATERIALS) for m in self.of] + [(self.style, STYLES)]:
            if word not in known:
                raise SystemExit(f"{name}: {word!r} is none of {', '.join(known)}")


# -------------------------------------------------------------------------------------------------------------
# pictures
# -------------------------------------------------------------------------------------------------------------

def model_file(folder, pattern):
    found = sorted(glob.glob(os.path.join(folder, pattern)))
    if not found:
        raise SystemExit(f"{folder}: no {pattern} -- see the docstring for the files it needs")
    return found[-1]        # Q8 rather than Q4, if both are there


def generate(d, count, out, models):
    """The paths of `count` pictures of `d`, drawn now unless they are there already."""
    w, h = d.size[0] * 24 * PIXEL_ASPECT, d.size[1] * 16
    width, height = (max(256, round(v * (PIXELS / (w * h)) ** 0.5 / 32) * 32) for v in (w, h))
    prompt = STYLES[d.style].format(d.prompt, d.back)
    os.makedirs(out, exist_ok=True)
    paths = [os.path.join(out, f"{d.name}_{i}.png") for i in range(count)]
    note, made_by = os.path.join(out, d.name + ".txt"), f"seed {d.seed}, {width}x{height}: {prompt}\n"
    if all(map(os.path.exists, paths)) and os.path.exists(note) and open(note).read() == made_by:
        return paths
    for path in glob.glob(os.path.join(out, d.name + "_[0-9]*.png")) + [note]:
        if os.path.exists(path):
            os.remove(path)     # so that a failed run cannot pass off an earlier picture as its own
    print(f"{d.name}: {made_by}", end="", flush=True)
    log = os.path.join(out, d.name + ".log")
    with open(log, "w") as f:
        subprocess.run(["sd-cli", "--diffusion-model", model_file(models, "flux-2-klein-4b-*.gguf"),
                        "--llm", model_file(models, "Qwen3-4B-*.gguf"),
                        "--vae", model_file(models, "full_encoder_small_decoder.safetensors"),
                        "--cfg-scale", "1.0", "--steps", "4", "--sampling-method", "euler",
                        "-W", str(width), "-H", str(height), "-s", str(d.seed), "-b", str(count),
                        "-p", prompt, "--output-begin-idx", "0", "-o", os.path.join(out, d.name + "_%d.png")],
                       stdout=f, stderr=subprocess.STDOUT)
    if not all(map(os.path.exists, paths)):
        raise SystemExit(f"{d.name}: sd-cli did not draw all of it, see {log}")
    with open(note, "w") as f:
        f.write(made_by)
    return paths


# -------------------------------------------------------------------------------------------------------------
# conversion
# -------------------------------------------------------------------------------------------------------------

def shrink(path, size, fill, strict):
    """The object scaled to its tiles, standing on their bottom edge: (Oklab, which pixels it covers).

    What counts as backdrop is anything of its hue, however dark, for the sake of shadows.  Red is close to that hue, so an
    object with red in it needs it `strict`.
    """
    lab = gfx.oklab(np.asarray(Image.open(path).convert("RGB"), dtype=np.uint8))
    edge = np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]])
    key = np.median(edge, axis=0)[1:]
    chroma = np.linalg.norm(lab[..., 1:], axis=-1)
    alike = lab[..., 1:] @ key / np.maximum(chroma * np.linalg.norm(key), 1e-9)
    opaque = ~((alike > 0.95) & (chroma > 0.05) if strict else (alike > 0.8) & (chroma > 0.02))

    # A row or column counts from 1% on, so that a speck in the backdrop does not widen the crop.
    rows, cols = np.flatnonzero(opaque.mean(1) > 0.01), np.flatnonzero(opaque.mean(0) > 0.01)
    w, h = size[0] * gfx.MC_PER_TILE, size[1] * gfx.ROWS_PER_TILE
    out, covered = np.zeros((h, w, 3)), np.zeros((h, w), dtype=bool)
    if not len(rows) or not len(cols):
        return out, covered
    y0, y1, x0, x1 = rows[0], rows[-1] + 1, cols[0], cols[-1] + 1
    aspect = w * 2 * PIXEL_ASPECT / h
    crop_w = max(x1 - x0, (y1 - y0) * aspect) * 100 / fill
    crop_h = crop_w / aspect
    left, top = (x0 + x1 - crop_w) / 2, y1 - crop_h
    if fill < 100:              # not standing on the edge then, but with half the room it has below it
        top += (crop_h - (y1 - y0)) / 2
    ys = np.clip(np.round(top + np.arange(h + 1) * crop_h / h).astype(int), 0, lab.shape[0])
    xs = np.clip(np.round(left + np.arange(w + 1) * crop_w / w).astype(int), 0, lab.shape[1])
    for r in range(h):
        for c in range(w):
            box = (slice(ys[r], ys[r + 1]), slice(xs[c], xs[c + 1]))
            inside = opaque[box]
            if inside.size and inside.mean() >= 0.5:
                # The median, because the mean of an outline and what it surrounds is a colour that is in neither.
                out[r, c], covered[r, c] = np.median(lab[box][inside], axis=0), True
    return out, covered


def paint(lab, covered, materials):
    """Every pixel's VIC colour, -1 where the object is not."""
    light, chroma = lab[..., 0], np.linalg.norm(lab[..., 1:], axis=-1)
    hue = np.degrees(np.arctan2(lab[..., 2], lab[..., 1]))
    cost = []
    for name in materials:
        if MATERIALS[name][0] is None:
            cost.append(np.where(chroma < GREYISH, 0, 40 + chroma * 400))
        else:
            cost.append(np.abs((hue - MATERIALS[name][0] + 180) % 360 - 180) + np.where(chroma < GREYISH, 45, 0))
    owner = np.argmin(cost, axis=0)

    out = np.where(covered, BLACK, -1)
    lit = covered & (light >= NEARLY_BLACK)
    for i, name in enumerate(materials):
        mine, ramp = lit & (owner == i), np.array(MATERIALS[name][1])
        if mine.any():
            lo, hi = np.percentile(light[mine], (3, 97))
            level = (light - lo) / max(hi - lo, 0.12) * len(ramp)
            out[mine] = ramp[np.clip(level.astype(int), 0, len(ramp) - 1)][mine]
    return out


def neighbours(a, fill, diagonal=False):
    """The pixels around every pixel, as (4 or 8, h, w)."""
    p = np.pad(a, 1, constant_values=fill)
    steps = [(0, 1), (0, -1), (1, 0), (-1, 0)] + [(1, 1), (1, -1), (-1, 1), (-1, -1)] * diagonal
    h, w = a.shape
    return np.stack([p[1 + dy:1 + dy + h, 1 + dx:1 + dx + w] for dy, dx in steps])


def tidy(idx):
    """Give pixels that have no neighbour of their colour that of the pixels around them, and close the outline."""
    out = idx.copy()
    alone = (idx >= 0) & ~(neighbours(idx, -2, diagonal=True) == idx).any(0)
    around = neighbours(idx, -1)
    for r, c in np.argwhere(alone):
        near = [v for v in around[:, r, c].tolist() if v >= 0]
        if near:
            out[r, c] = max(near, key=near.count)
    # The picture's own edges count as outside, or a crown cut off by its tiles would have no outline there.
    out[(idx >= 0) & (neighbours(idx, -1) < 0).any(0)] = BLACK
    return out


def convert(path, d, bg):
    out, _ = gfx.fit_cells(tidy(paint(*shrink(path, d.size, d.fill, "red" in d.of and d.back == "magenta"), d.of)), bg)
    return out


# -------------------------------------------------------------------------------------------------------------
# preview, and the two ways to call it
# -------------------------------------------------------------------------------------------------------------

def preview(rows, bg, path):
    """One row per object: every variant's picture, and below it its tiles as they look on the ground's colour."""
    field = tuple(int(v) for v in gfx.PALETTE[bg])
    images = []
    for d, pictures, art in rows:
        w, h = d.size[0] * 24 * PREVIEW, d.size[1] * 16 * PREVIEW
        cell = max(w, 160) + 10
        strip = Image.new("RGB", (cell * len(art), 2 * h + 40), field)
        pen = ImageDraw.Draw(strip)
        for i, (picture, idx) in enumerate(zip(pictures, art)):
            name = f"{d.name} {i}" + (" *" if i == d.pick and len(rows) > 1 else "")
            pen.text((i * cell + 4, 2), name, fill="black", font_size=14)
            im = Image.open(picture).convert("RGB")
            im.thumbnail((w, h))
            strip.paste(im, (i * cell + (w - im.width) // 2, 22))
            tiles = gfx.PALETTE[np.where(idx < 0, bg, idx)].astype(np.uint8)
            strip.paste(Image.fromarray(tiles).resize((w, h), Image.NEAREST), (i * cell, h + 30))
        images.append(strip)
    sheet = Image.new("RGB", (max(i.width for i in images), sum(i.height for i in images)), field)
    y = 0
    for i in images:
        sheet.paste(i, (0, y))
        y += i.height
    sheet.save(path)


def read_recipe(path):
    """The recipe as a list of .tiles lines and Draws, its palette as {colour: character}, and its background."""
    parts, palette, section, background = [], {}, None, None
    lines = open(path).read().splitlines()
    n = 0
    while n < len(lines):
        line = lines[n]
        n += 1
        word = line.split()
        if word[:1] == ["draw"] and not line[0].isspace():
            if len(word) < 3 or "x" not in word[2]:
                raise SystemExit(f"{path}:{n}: draw takes a name and a WxH size")
            options = {}
            while n < len(lines) and lines[n].strip() and lines[n][0].isspace():
                key, _, value = lines[n].strip().partition(" ")
                options[key] = value.strip()
                n += 1
            parts.append(Draw(word[1], parse_pair(word[2]), " ".join(word[3:]), **options))
            continue
        if word and not line.startswith("#"):
            if not line[0].isspace():
                section = word[0]
                background = word[1] if section == "background" else background
            elif section == "palette":
                palette[gfx.COLOR_NAMES.index(word[1])] = word[0]
        parts.append(line)
    if background not in palette.values():
        raise SystemExit(f"{path}: needs a palette and a background out of it")
    return parts, palette, next(c for c, ch in palette.items() if ch == background)


def ground_art(parts, palette, name):
    """The 16x12 pixels of a recipe's `ground NAME`, or None if it is drawn some other way."""
    index = {char: color for color, char in palette.items()}
    lines = "\n".join(p for p in parts if isinstance(p, str)).split("\n")
    for i, line in enumerate(lines):
        if line.split()[:2] == ["ground", name]:
            rows = [row.strip() for row in lines[i + 1:i + 1 + gfx.ROWS_PER_TILE]]
            if all(len(row) == gfx.MC_PER_TILE for row in rows):
                return np.array([[index.get(c, -1) for c in row] for row in rows])
    return None


def fit_ground(art, ground, bg):
    """Leave room for the colours of the ground that show around an object standing `on` it: they are in its char cells too."""
    h, w = art.shape
    whole = np.where(art < 0, np.tile(ground, (h // gfx.ROWS_PER_TILE, w // gfx.MC_PER_TILE)), art)
    near = ((gfx.PALETTE_LAB[:, None, :] - gfx.PALETTE_LAB[None, :, :]) ** 2).sum(-1)
    out = art.copy()
    for y in range(0, h, gfx.ROWS_PER_CHAR):
        for x in range(0, w, gfx.MC_PER_CHAR):
            cell = np.s_[y:y + gfx.ROWS_PER_CHAR, x:x + gfx.MC_PER_CHAR]
            seen = set(np.unique(whole[cell][art[cell] < 0]).tolist()) - {bg}
            used, count = np.unique(art[cell][art[cell] >= 0], return_counts=True)
            own = [c for c in used.tolist() if c != bg and c not in seen]
            if len(seen) + len(own) <= 3 or len(seen) > 3:
                continue
            kept = min(([*seen, bg, *k] for k in itertools.combinations(own, 3 - len(seen))),
                       key=lambda k: (near[used][:, k].min(1) * count).sum())
            for c in set(own) - set(kept):
                out[cell][art[cell] == c] = kept[near[c, kept].argmin()]
    return out


def run_recipe(a):
    name = os.path.splitext(os.path.basename(a.recipe))[0]
    parts, palette, bg = read_recipe(a.recipe)
    draws = [p for p in parts if isinstance(p, Draw)]
    only = a.only.split(",") if a.only else [d.name for d in draws]
    if set(only) - {d.name for d in draws}:
        raise SystemExit(f"{a.recipe}: draws no {', '.join(set(only) - {d.name for d in draws})}")
    out = os.path.join(OUT, name)
    lines, rows = [f"# Generated by tools/gentile.py from {os.path.basename(a.recipe)}, and overwritten by it."], []
    for part in parts:
        if not isinstance(part, Draw):
            lines.append(part)
            continue
        if a.only and part.name not in only:
            continue
        pictures = generate(part, max(a.count, part.pick + 1), out, a.models)
        art = [convert(p, part, bg) for p in pictures]
        tail = part.tail.split()
        ground = ground_art(parts, palette, tail[tail.index("on") + 1]) if "on" in tail else None
        if ground is not None:
            art = [fit_ground(x, ground, bg) for x in art]
        rows.append((part, pictures, art))
        missing = {int(v) for v in np.unique(art[part.pick]) if v >= 0} - set(palette)
        if missing:
            raise SystemExit(f"{a.recipe}: {part.name} needs {', '.join(gfx.COLOR_NAMES[c] for c in missing)} in the palette")
        w, h = part.size
        lines += [f"object {part.name} {w}x{h} {part.tail}".rstrip(), f"    # {part.prompt}"]
        lines += ["    " + "".join("_" if v < 0 else palette[v] for v in row) for row in art[part.pick].tolist()]
    os.makedirs(out, exist_ok=True)
    sheet = os.path.join(out, "preview.png")
    preview(rows, bg, sheet)
    print(f"{os.path.relpath(sheet)}: {len(rows)} objects, every variant; * is the one picked")
    if a.only:
        return
    target = os.path.splitext(a.recipe)[0] + ".tiles"
    with open(target, "w") as f:
        f.write("\n".join(lines) + "\n")
    print(f"{os.path.relpath(target)}: tools/mktiles.py compiles it, tools/c64area.py import-tiles makes it a tileset")


def run_single(a):
    d = Draw(a.name, parse_pair(a.size), prompt=a.prompt or "", of=a.of, style=a.style, fill=a.fill, back=a.back,
             seed=random.randrange(2 ** 31) if a.seed is None else a.seed)
    out = os.path.join(OUT, a.name)
    pictures = a.pictures or generate(d, a.count, out, a.models)
    art = [convert(p, d, a.bg) for p in pictures]
    os.makedirs(out, exist_ok=True)
    for picture, idx in zip(pictures, art):
        # Without a ground to stand on, what is not the object is the background.
        text, used = tiles_source([(d.name, *d.size, np.where(idx < 0, a.bg, idx))], a.bg,
                                  "tools/gentile.py", os.path.basename(picture))
        target = os.path.join(out, os.path.splitext(os.path.basename(picture))[0] + ".tiles")
        with open(target, "w") as f:
            f.write(text)
        print(f"{os.path.relpath(target)}: {used} colours")
    sheet = os.path.join(out, "preview.png")
    preview([(d, pictures, art)], a.bg, sheet)
    print(f"{os.path.relpath(sheet)}: {len(art)} variants")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("prompt", nargs="?", help="one object, e.g. 'small stone well'")
    p.add_argument("--recipe", help="draw a whole set instead, and write the .tiles next to the recipe")
    p.add_argument("--from", dest="pictures", nargs="+", metavar="PNG", help="convert these instead of generating")
    p.add_argument("--only", help="with --recipe: just preview these objects, comma separated, and write no .tiles")
    p.add_argument("-n", "--count", type=int, default=4, help="variants of each object")
    p.add_argument("--name", help="the object's name, and the directory's")
    p.add_argument("--size", default="2x2", help="in tiles, WxH")
    p.add_argument("--of", default="leaf,wood", help=f"what it is made of: {', '.join(MATERIALS)}")
    p.add_argument("--style", default="round", choices=STYLES)
    p.add_argument("--fill", type=int, default=100, help="how much of its tiles it may take up, in percent")
    p.add_argument("--back", default="magenta", help="the colour to draw it on")
    p.add_argument("--seed", type=int, default=None, help="default: a random one")
    p.add_argument("--bg", type=int, default=GREEN, help="palette index of the shared %%00; default green")
    p.add_argument("--models", default=os.path.expanduser("~/models/sd"), help="where the model files are")
    a = p.parse_args()
    if sum(map(bool, (a.prompt, a.recipe, a.pictures))) != 1:
        p.error("give a prompt, --from or --recipe")
    if not a.recipe and not a.name:
        p.error("one object needs a --name")
    gfx.configure()
    run_recipe(a) if a.recipe else run_single(a)


if __name__ == "__main__":
    main()
