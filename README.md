# skpshot

**Save a web page screenshot as Chrome's own drawing commands instead of pixels.**

[日本語](README.ja.md)

A normal screenshot stores every pixel. But the browser drew that page from a short list of
commands: *fill this rectangle*, *draw these glyphs with this font*, *draw this image here*.
skpshot records that list (Chrome's Skia picture, `.skp`), throws away everything you cannot see,
squeezes it, and writes one small `.shot` file. Viewing it replays the commands with Skia.

![Chrome screenshot vs. the same page drawn back from a .shot file](docs/compare.png)

*Left: Chrome's own PNG screenshot (143 KB). Right: drawn back from [`examples/demo.shot`](examples/demo.shot) (16.8 KB).
The page is [`examples/demo.html`](examples/demo.html).*

> This is an experiment, not a finished screenshot tool. It works on macOS with Chrome, and it is
> good at pages that are mostly text and flat colour. Read [Limits](#limits) before using it.

## Results

1280-px-wide window, first screen only. "Same pixels" compares the drawn-back picture with Chrome's
own screenshot of the same moment.

| Page | PNG | Lossless WebP | `.shot` | Same pixels | Off by ≤ 24 / 255 |
|---|---:|---:|---:|---:|---:|
| `examples/demo.html` | 143 KB | 84 KB | **16.8 KB** | 86.1 % | 99.99 % |
| A Japanese Wikipedia article | 229 KB | 96 KB | **16.9 KB** | 96.0 % | 99.90 % |
| python.org | 152 KB | 106 KB | **88 KB** | 72.8 % | 98.65 % |
| An MDN docs page | 159 KB | 51 KB | 108 KB ✗ | 98.8 % | 99.94 % |

Text-heavy pages that use fonts already on the Mac become 5–10× smaller than lossless WebP.
Pages that bring their own web fonts carry a cut-down copy of each font, and can end up *bigger*
than WebP (the MDN row). The differences are mostly anti-aliasing at the edges of text and gradients.

## How it works

1. **Capture** – `capture.mjs` starts headless Chrome with `--enable-gpu-benchmarking`, opens the page,
   and asks Chrome (over the DevTools protocol) to write each compositor layer as an `.skp` file
   (`chrome.gpuBenchmarking.printToSkPicture`). It also saves Chrome's own screenshot, the layer
   positions (`LayerTree`), and every character on the page.
2. **Fonts** – a font that is installed on this Mac is stored by name only. A web font is cut down to the
   glyphs that were actually drawn (fontTools subsetter, glyph ids kept). All layers share one font table.
3. **Images** – each image is shrunk to the number of screen pixels it covers, then stored as lossless
   WebP when that is smaller.
4. **Only what you can see** – commands that draw outside the window, or under an opaque layer above,
   are dropped.
5. **Compact** – identical paints are merged, glyph positions that the font can recompute are dropped,
   coordinates are rounded to a 1/64-px grid (paths 1/1024 px), simple transforms are shortened, and a
   group of shapes is turned into a small image when that is smaller.
6. **Pack** – all layers' data are regrouped by kind (all commands together, all text together, …) and
   compressed once with xz (or brotli if the `brotli` command is installed and wins).

Viewing reverses steps 6 → 2 and draws every layer with skia-python.

## Install

macOS, Google Chrome, Node.js 22+, Python 3.11+, and Xcode command line tools (for `swiftc`).

```bash
git clone https://github.com/itst1/skpshot.git
```

```bash
cd skpshot && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

The first run compiles a tiny Swift helper (`lib/fontpath`) that finds installed fonts by PostScript name.

## Use

```bash
.venv/bin/python skpshot.py capture https://example.com page.shot
```

```bash
.venv/bin/python skpshot.py view page.shot page.png
```

| Command | What it does |
|---|---|
| `capture URL OUT.shot [--size 1280x900] [--keep DIR]` | Open the page in headless Chrome and save it. `--keep` keeps the raw capture. |
| `save CAPTURE_DIR OUT.shot` | Save a capture made earlier with `node capture.mjs URL DIR [W H]`. |
| `view IN.shot OUT.png` | Draw a `.shot` back into a PNG. |
| `compare A.png B.png` | Percentage of identical pixels. |

Set `CHROME=/path/to/chrome` to use another Chrome build, and `WAIT_MS` (default 6000) to wait longer
for a page to settle.

## Limits

- **Same machine.** Installed fonts are stored by name, so the `.shot` must be viewed on a Mac that has
  the same fonts.
- **Chrome only**, and only what Chrome draws itself: the browser frame, the cursor, other apps and video
  are not captured.
- **Skia version.** Chrome writes picture format 110; skia-python 144.1 reads 109. skpshot rewrites the
  number, which works for the parts used here but may break with future Chrome versions.
- Scaled or rotated compositor layers keep only their position (a warning is printed).
- Not pixel-exact: anti-aliasing and gradient dithering can differ slightly.

## License

MIT.
