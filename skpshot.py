#!/usr/bin/env python3
"""skpshot: save a web page screenshot as Chrome's own drawing commands instead of pixels.

  skpshot.py capture URL OUT.shot [--size 1280x900] [--keep DIR]   open URL in headless Chrome and save it
  skpshot.py save CAPTURE_DIR OUT.shot                               save an existing capture (from capture.mjs)
  skpshot.py view IN.shot OUT.png                                    draw a .shot back into a picture
  skpshot.py compare A.png B.png                                     how many pixels are the same
"""
import argparse, glob, json, os, re, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(HERE, 'lib')
sys.path.insert(0, LIB)


def step(script, *args, quiet=False):
    r = subprocess.run([sys.executable, os.path.join(LIB, script), *map(str, args)], capture_output=True, text=True)
    out = '\n'.join(l for l in (r.stdout + r.stderr).splitlines() if 'Deprecat' not in l and 'timestamp' not in l)
    if r.returncode:
        sys.exit(f'{script} failed:\n{out}')
    if out and not quiet:
        print(out)


def ensure_fontpath():
    exe = os.path.join(LIB, 'fontpath')
    if not os.path.exists(exe):
        subprocess.run(['swiftc', '-O', os.path.join(LIB, 'fontpath.swift'), '-o', exe], check=True)


def layer_files(d):
    return sorted(glob.glob(os.path.join(d, 'layer_*.skp')), key=lambda f: int(re.findall(r'\d+', os.path.basename(f))[-1]))


def make_layout(cap, skp_dir):
    """Where each layer file goes on screen, in paint order, and which layers are fully opaque."""
    import skia, numpy as np
    from PIL import Image
    W, H = Image.open(os.path.join(cap, 'screenshot.png')).size
    layers = [l for l in json.load(open(os.path.join(cap, 'layers.json'))) if l['draws'] and l['w'] > 0 and l['h'] > 0]
    files = layer_files(skp_dir)
    if len(files) != len(layers):
        print(f'  note: {len(files)} layer files but {len(layers)} drawing layers; matching by size')
    out, opaque, li = [], {}, 0
    for f in files:
        name = os.path.basename(f)[:-4]
        pic = skia.Picture.MakeFromData(skia.Data.MakeFromFileName(f)); c = pic.cullRect()
        w, h = int(round(c.right())), int(round(c.bottom()))
        while li < len(layers) and (abs(layers[li]['w'] - w) > 1 or abs(layers[li]['h'] - h) > 1):
            li += 1
        if li >= len(layers):
            print(f'  {name}: no matching layer -> dropped'); continue
        L = layers[li]; li += 1
        t = L.get('transform') or [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
        if L['invisible'] or abs(t[0] * t[5] - t[1] * t[4]) < 1e-6:
            print(f'  {name}: hidden (zero size on screen) -> dropped'); continue
        if abs(t[0] - 1) > 1e-6 or abs(t[5] - 1) > 1e-6 or t[1] or t[4]:
            print(f'  {name}: warning: scaled or rotated layer; only its position is kept')
        x, y = int(round(t[12] + L['x'])), int(round(t[13] + L['y']))
        out.append([name, x, y])
        surf = skia.Surface(max(w, 1), max(h, 1)); cv = surf.getCanvas(); cv.clear(skia.ColorTRANSPARENT); cv.drawPicture(pic)
        a = surf.makeImageSnapshot().toarray(colorType=skia.kRGBA_8888_ColorType)[..., 3]
        if a.size and a.min() == 255:
            opaque[name] = [x, y, x + w, y + h]
    return {'viewport': [W, H], 'layers': out, 'opaque': opaque}


def save(cap, out_shot):
    ensure_fontpath()
    with tempfile.TemporaryDirectory() as t:
        if os.environ.get('SKPSHOT_WORK'): t = os.environ['SKPSHOT_WORK']; os.makedirs(t, exist_ok=True)   # keep the steps for debugging
        d = lambda n: os.path.join(t, n)
        print('1/7 fonts: keep installed fonts by name, cut web fonts down'); step('pack_fonts.py', os.path.join(cap, 'skp'), d('fonts'), os.path.join(cap, 'chars.txt'))
        print('2/7 images: shrink to the pixels they cover on screen'); step('shrink_images.py', d('fonts'), d('shrunk'), quiet=True)
        step('unpack_skp.py', d('shrunk'), d('full'), quiet=True)
        print('3/7 layers: place them on screen'); lay = make_layout(cap, d('full'))
        json.dump(lay, open(d('layout.json'), 'w'))
        print('4/7 keep only what can be seen'); step('crop_visible.py', d('full'), d('visible'), d('layout.json'))
        step('pack_fonts.py', d('visible'), d('visible2'), os.path.join(cap, 'chars.txt'), quiet=True)
        print('5/7 fonts by ID (one shared table)'); step('idify.py', d('visible2'), d('ided'), quiet=True)
        print('6/7 compact the drawing commands'); step('skpcompact.py', 'compact', d('ided'), d('compact'), quiet=True)
        print('7/7 write the .shot file'); step('shotpack.py', 'pack', d('compact'), out_shot, quiet=True)
    print(f'{out_shot}: {os.path.getsize(out_shot):,} bytes (Chrome\'s PNG screenshot: {os.path.getsize(os.path.join(cap, "screenshot.png")):,} bytes)')


def view(shot, out_png):
    ensure_fontpath()
    with tempfile.TemporaryDirectory() as t:
        d = lambda n: os.path.join(t, n)
        step('shotpack.py', 'unpack', shot, d('compact'), quiet=True)
        step('skpcompact.py', 'expand', d('compact'), d('expanded'), quiet=True)
        step('unpack_skp.py', d('expanded'), d('full'), quiet=True)
        step('render.py', d('full'), out_png)
    print(f'wrote {out_png}')


def compare(a, b):
    import numpy as np
    from PIL import Image
    A = np.asarray(Image.open(a).convert('RGB')).astype(int); B = np.asarray(Image.open(b).convert('RGB')).astype(int)
    h, w = min(A.shape[0], B.shape[0]), min(A.shape[1], B.shape[1])
    dd = np.abs(A[:h, :w] - B[:h, :w]).max(2)
    print(f'same pixels: {100 * (dd == 0).mean():.2f}%   differ by 24 or less (out of 255): {100 * (dd <= 24).mean():.2f}%')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = p.add_subparsers(dest='cmd', required=True)
    c = sp.add_parser('capture'); c.add_argument('url'); c.add_argument('out'); c.add_argument('--size', default='1280x900'); c.add_argument('--keep')
    s = sp.add_parser('save'); s.add_argument('capture_dir'); s.add_argument('out')
    v = sp.add_parser('view'); v.add_argument('shot'); v.add_argument('out')
    m = sp.add_parser('compare'); m.add_argument('a'); m.add_argument('b')
    a = p.parse_args()
    if a.cmd == 'capture':
        w, h = a.size.lower().split('x')
        cap = a.keep or tempfile.mkdtemp(prefix='skpshot-capture-')
        subprocess.run(['node', os.path.join(HERE, 'capture.mjs'), a.url, cap, w, h], check=True)
        save(cap, a.out)
        if not a.keep: shutil.rmtree(cap)
    elif a.cmd == 'save': save(a.capture_dir, a.out)
    elif a.cmd == 'view': view(a.shot, a.out)
    else: compare(a.a, a.b)


if __name__ == '__main__':
    main()
