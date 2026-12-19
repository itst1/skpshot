"""Usage: shrink_images.py SRC_DIR DST_DIR
Shrink every image inside a Chrome SKP to the number of pixels it actually
covers on screen, and fix the drawing commands so they still point at the
right part of the (now smaller) image.

SKP layout used here:  'read' op stream | 'fact' | 'tpfc' typefaces | 'aray' buffer
  ...inside 'aray':  'pnt ' paints, 'pth ' paths, 'blob' text, 'imag' images
  image record    :  u32 flags, u32 length, encoded bytes (padded to 4) [+ mipmap bytes]
  op header       :  u32 (op << 24 | size)   (size 0xFFFFFF -> next u32 is the size)
  DRAW_IMAGE_RECT2 (73): paint, image index, src rect, dst rect, sampling, constraint
"""
import sys, os, io, glob, json, math, struct
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from skpfonts import parse
from PIL import Image

SAVE, SAVE_LAYER, RESTORE, CONCAT44, SET_M44, IMAGE_RECT2 = 30, 52, 28, 68, 71, 73
OTHER_IMAGE_OPS = {55, 56, 61, 66, 72, 74, 75}   # lattice / atlas / image-set ops: leave their images alone

def mul(a, b):  # 4x4 column-major
    return [sum(a[r + 4 * k] * b[k + 4 * c] for k in range(4)) for c in range(4) for r in range(4)]
I4 = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]

def ops(stream):
    j = 0
    while j < len(stream):
        h = struct.unpack_from('<I', stream, j)[0]; op, sz = h >> 24, h & 0xFFFFFF
        body = j + 4
        if sz == 0xFFFFFF: sz = struct.unpack_from('<I', stream, j + 4)[0]; body = j + 8
        yield op, j, body, sz
        j += sz

def shrink(path_in, path_out, report):
    b = bytearray(open(path_in, 'rb').read())
    if b[29:33] != b'daer':
        open(path_out, 'wb').write(b); return
    n = struct.unpack_from('<I', b, 33)[0]; o0 = 37; stream = b[o0:o0 + n]

    # 1) walk the commands, tracking the transform, to see how big each image is drawn
    uses = {}; m = I4; stack = []; bad = set()
    for op, j, body, sz in ops(stream):
        if op in (SAVE, SAVE_LAYER): stack.append(m)
        elif op == RESTORE: m = stack.pop() if stack else I4
        elif op == CONCAT44: m = mul(m, list(struct.unpack_from('<16f', stream, body)))
        elif op == SET_M44: m = list(struct.unpack_from('<16f', stream, body))
        elif op == IMAGE_RECT2:
            idx = struct.unpack_from('<I', stream, body + 4)[0]
            src = struct.unpack_from('<4f', stream, body + 8); dst = struct.unpack_from('<4f', stream, body + 24)
            sx, sy = math.hypot(m[0], m[1]), math.hypot(m[4], m[5])
            uses.setdefault(idx, []).append((j, body, src, ((dst[2] - dst[0]) * sx, (dst[3] - dst[1]) * sy)))
        elif op in OTHER_IMAGE_OPS:
            bad.add('all')

    # 2) find the images
    _, _, _, aray = parse(b) if b.find(b'cfpt', 0, 1 << 20) >= 0 else (0, 0, 0, None)
    if aray is None:
        aray = b.find(b'yara', o0 + n)
    assert b[aray:aray + 4] == b'yara'
    im = b.find(b'gami', aray)
    if im < 0:
        open(path_out, 'wb').write(b); return
    count = struct.unpack_from('<I', b, im + 4)[0]; p = im + 8; recs = []
    for k in range(count):
        flags, ln = struct.unpack_from('<II', b, p); data = bytes(b[p + 8:p + 8 + ln])
        end = p + 8 + ((ln + 3) & ~3)
        if flags & 1:                                    # mipmaps follow
            ml = struct.unpack_from('<I', b, end)[0]; end += 4 + ((ml + 3) & ~3)
        recs.append(dict(start=p, end=end, flags=flags, data=data)); p = end

    # 3) shrink each image to the pixels it covers, rescale the src rects of its commands
    new_recs = []
    for k, r in enumerate(recs):
        data = r['data']; out = data
        try:
            img = Image.open(io.BytesIO(data)); W, H = img.size; fmt = img.format
        except Exception:
            new_recs.append(r); continue
        if k in uses and 'all' not in bad and not (r['flags'] & 1):
            need_w = max(W * dw / max(s[2] - s[0], 1e-6) for _, _, s, (dw, dh) in uses[k])
            need_h = max(H * dh / max(s[3] - s[1], 1e-6) for _, _, s, (dw, dh) in uses[k])
            tw, th = min(W, math.ceil(need_w)), min(H, math.ceil(need_h))
            if tw * th < W * H * 0.9:
                small = img.convert('RGBA' if 'A' in img.getbands() or img.mode == 'P' else 'RGB').resize((tw, th), Image.LANCZOS)
                buf = io.BytesIO()
                if fmt == 'JPEG': small.convert('RGB').save(buf, 'JPEG', quality=90)
                else: small.save(buf, 'PNG', optimize=True)
                if len(buf.getvalue()) < len(data):
                    out = buf.getvalue(); fx, fy = tw / W, th / H
                    for j, body, s, _ in uses[k]:
                        struct.pack_into('<4f', stream, body + 8, s[0] * fx, s[1] * fy, s[2] * fx, s[3] * fy)
                    report.append(f"{os.path.basename(path_in)} image {k}: {W}x{H} -> {tw}x{th} ({len(data):,} B -> {len(out):,} B)")
        if out is data:
            report.append(f"{os.path.basename(path_in)} image {k}: {W}x{H} kept (already shown at this size, or smaller would not save bytes)")
        rec = struct.pack('<II', r['flags'], len(out)) + out + b'\0' * (((len(out) + 3) & ~3) - len(out))
        new_recs.append(dict(raw=rec))

    # 4) rebuild: new op stream, new image records, fixed 'aray' size
    b[o0:o0 + n] = stream
    body = b''.join(r['raw'] if 'raw' in r else bytes(b[r['start']:r['end']]) for r in new_recs)
    old_len = recs[-1]['end'] - recs[0]['start']
    nb = b[:recs[0]['start']] + body + b[recs[-1]['end']:]
    old_aray = struct.unpack_from('<I', nb, aray + 4)[0]
    struct.pack_into('<I', nb, aray + 4, old_aray + len(body) - old_len)
    open(path_out, 'wb').write(nb)

src_dir, out_dir = sys.argv[1:3]
os.makedirs(out_dir, exist_ok=True); report = []
for f in sorted(glob.glob(os.path.join(src_dir, '*.skp'))):
    shrink(f, os.path.join(out_dir, os.path.basename(f)), report)
print('\n'.join(report))
