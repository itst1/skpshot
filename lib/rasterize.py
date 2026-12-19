"""Turn shapes (paths) into images when an image of the pixels they cover on screen is smaller.
Consecutive DRAW_PATH ops are handled as one group (e.g. the letters of a logo).
For each group: cost as shape = its path data after our packing (int16 steps), compressed;
cost as image = lossless WebP of exactly the screen pixels + the extra ops.
The image is drawn with no transform at whole-pixel positions, so it lands on the same pixels."""
import sys, os, io, struct, zlib
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from skpparts import split, u32, parse_paints
import skia
from PIL import Image

DRAW_PATH, SAVE, RESTORE, SAVE_LAYER, CONCAT44, SET_M44, DRAW_IMAGE_RECT2 = 14, 30, 28, 52, 68, 71, 73
CLIPS = {1, 2, 3, 4}                      # these end with an 'offset to restore' into the op stream

def cp(m):
    return skia.Matrix.Concat(skia.Matrix(), m)

def tag_at(s, tag): return next((p for t, p in s['tags'] if t == tag), None)
def tag_end(s, p): return min([q for _, q in s['tags'] if q > p] + [s['aray'][1]])

def read_paths(b, s):
    p = tag_at(s, 'pth ')
    if p is None: return [], None
    i = p + 12; out = []
    for _ in range(u32(b, p + 4)):
        st = i; hdr = u32(b, i)
        if hdr >> 28 == 1:                     # Skia stores a rounded rectangle as: header, 12 floats, start index
            i += 4 + 48 + 4
            out.append(dict(raw=b[st:i], hdr=hdr, rrect=struct.unpack_from('<12f', b, st + 4), start=u32(b, st + 52),
                            pts=np.zeros((0, 2), np.float32), con=np.zeros(0, np.float32), vb=b''))
            continue
        hdr, npt, ncon, nvb = struct.unpack_from('<4I', b, i); i += 16
        pts = np.frombuffer(b, np.float32, 2 * npt, i).reshape(-1, 2); i += 8 * npt
        con = np.frombuffer(b, np.float32, ncon, i); i += 4 * ncon
        vb = b[i:i + nvb]; i += nvb + (-nvb % 4)
        out.append(dict(raw=b[st:i], hdr=hdr, pts=pts, con=con, vb=vb))
    assert i == tag_end(s, p)
    return out, p

def to_skpath(d):
    if 'rrect' in d:
        v = d['rrect']; rr = skia.RRect()
        rr.setRectRadii(skia.Rect(*v[:4]), [skia.Point(v[4 + 2 * k], v[5 + 2 * k]) for k in range(4)])
        P = skia.Path(); P.addRRect(rr, skia.PathDirection((d['hdr'] >> 24) & 1), d['start'])
        P.setFillType(skia.PathFillType((d['hdr'] >> 8) & 3)); return P
    P = skia.Path(); k = 0; ci = 0; pts = [tuple(map(float, x)) for x in d['pts']]
    for v in d['vb']:
        if v == 0: P.moveTo(*pts[k]); k += 1
        elif v == 1: P.lineTo(*pts[k]); k += 1
        elif v == 2: P.quadTo(*pts[k], *pts[k + 1]); k += 2
        elif v == 3: P.conicTo(*pts[k], *pts[k + 1], float(d['con'][ci])); k += 2; ci += 1
        elif v == 4: P.cubicTo(*pts[k], *pts[k + 1], *pts[k + 2]); k += 3
        elif v == 5: P.close()
        else: raise ValueError(v)
    assert k == len(pts)
    P.setFillType(skia.PathFillType((d['hdr'] >> 8) & 3))
    return P

def to_paint(pb):
    w, miter, r, g, bl, a = struct.unpack_from('<6f', pb, 0); pk = u32(pb, 24)
    if (pk >> 24) & 2: return None                                   # has shaders/effects: leave as shape
    p = skia.Paint()
    p.setAntiAlias(bool(pk & 1)); p.setDither(bool(pk & 2))
    p.setBlendMode(skia.BlendMode((pk >> 8) & 0xFF))
    p.setStrokeCap(skia.Paint.Cap((pk >> 16) & 3)); p.setStrokeJoin(skia.Paint.Join((pk >> 18) & 3))
    p.setStyle(skia.Paint.Style((pk >> 20) & 3)); p.setStrokeWidth(w); p.setStrokeMiter(miter)
    p.setColor4f(skia.Color4f(r, g, bl, a))
    return p

def packed_path(d):
    """the shape as our packing stores it: header, points as int16 steps of 1/1024, weights, verbs"""
    if 'rrect' in d: return d['raw']
    Q = np.round(d['pts'].astype(np.float64) * 1024).astype(np.int64).reshape(-1)
    D = Q - np.concatenate([[0, 0], Q[:-2]]) if len(Q) else Q
    D = np.clip(D, -32768, 32767).astype(np.int16)
    return struct.pack('<4I', d['hdr'], len(d['pts']), len(d['con']), len(d['vb'])) + D.tobytes() + d['con'].tobytes() + d['vb']

def op_list(b, s):
    o0, o1 = s['ops']; st = b[o0:o1]; j = 0; out = []
    while j < len(st):
        h = u32(st, j); op, sz = h >> 24, h & 0xFFFFFF; assert sz != 0xFFFFFF
        out.append((op, j, bytes(st[j:j + sz]))); j += sz
    return out

def rasterize(b, webp_size, log=print):
    s = split(b); paths, pp = read_paths(b, s)
    if not paths: return b
    pnt = tag_at(s, 'pnt '); paints = parse_paints(b[pnt + 8:tag_end(s, pnt)], u32(b, pnt + 4))
    cull = struct.unpack_from('<4f', b, 12); W, H = int(np.ceil(cull[2])), int(np.ceil(cull[3]))
    L = op_list(b, s)
    # matrix in effect before each op
    stack = [skia.Matrix()]; mats = []; flat = True
    for op, j, raw in L:
        mats.append(cp(stack[-1]))
        if op in (SAVE, SAVE_LAYER): stack.append(cp(stack[-1]))
        elif op == RESTORE: stack.pop()
        elif op in (CONCAT44, SET_M44):
            m = struct.unpack_from('<16f', raw, 4)          # column-major 4x4
            if (m[2], m[6], m[8], m[9], m[10], m[11], m[14]) != (0, 0, 0, 0, 1, 0, 0): flat = False
            M = skia.Matrix.MakeAll(m[0], m[4], m[12], m[1], m[5], m[13], m[3], m[7], m[15])
            stack[-1] = skia.Matrix.Concat(stack[-1], M) if op == CONCAT44 else M
    if not flat: return b                                    # 3D moves: leave shapes alone
    # groups of consecutive DRAW_PATH ops
    groups = []; k = 0
    while k < len(L):
        if L[k][0] == DRAW_PATH:
            g = [k]
            while k + 1 < len(L) and L[k + 1][0] == DRAW_PATH: k += 1; g.append(k)
            groups.append(g)
        k += 1
    uses = {}
    for op, j, raw in L:
        if op == DRAW_PATH: pi = u32(raw, 8); uses[pi] = uses.get(pi, 0) + 1
    new_images = []; replace = {}
    for g in groups:
        items = [(u32(L[k][2], 4), u32(L[k][2], 8)) for k in g]           # (paint no., path no.)
        sk = [to_paint(paints[pa - 1]) for pa, ph in items]
        if any(x is None for x in sk) or any(uses[ph] > 1 for pa, ph in items): continue
        surf = skia.Surface(W, H); cv = surf.getCanvas(); cv.clear(skia.ColorTRANSPARENT)
        cv.setMatrix(mats[g[0]])
        for (pa, ph), paint in zip(items, sk): cv.drawPath(to_skpath(paths[ph - 1]), paint)
        px = surf.makeImageSnapshot().toarray(colorType=skia.kRGBA_8888_ColorType, alphaType=skia.kUnpremul_AlphaType)
        ys, xs = np.nonzero(px[..., 3])
        if not len(xs): continue
        x0, y0, x1, y1 = xs.min(), ys.min(), xs.max() + 1, ys.max() + 1
        buf = io.BytesIO(); Image.fromarray(px[y0:y1, x0:x1], 'RGBA').save(buf, 'PNG'); png = buf.getvalue()
        img_cost = webp_size(png) + 8 + (4 + 12 + 64 + 4) - 12 * len(g)
        raw_paths = b''.join(packed_path(paths[ph - 1]) for pa, ph in items)
        shape_cost = len(zlib.compress(raw_paths, 9))
        pts = sum(len(paths[ph - 1]['pts']) for pa, ph in items)
        choice = img_cost < shape_cost
        log(f"  {len(g)} shapes ({pts} points) {x1 - x0}x{y1 - y0}px on screen: as shapes ~{shape_cost:,} B / as image ~{img_cost:,} B -> {'image' if choice else 'shapes'}")
        if choice:
            replace[g[0]] = (len(new_images), (x0, y0, x1, y1), g); new_images.append(png)
    if not replace: return b
    # ---- rewrite ----
    n_paints = len(paints); img_paint = n_paints + 1
    plain = struct.pack('<6fI', 0, 4, 0, 0, 0, 1, 3 << 8)          # no AA, src-over, alpha 1
    q = tag_at(s, 'imag'); n_img = u32(b, q + 4) if q is not None else 0
    gone = set(k for r in replace.values() for k in r[2])
    removed_paths = set(u32(L[k][2], 8) for k in gone)
    keep_paths = [i for i in range(1, len(paths) + 1) if i not in removed_paths]
    path_map = {old: new + 1 for new, old in enumerate(keep_paths)}
    out = []; pos_map = {}; at = 0
    for k, (op, j, raw) in enumerate(L):
        pos_map[j] = at
        if k in gone and k not in replace: continue
        if k in replace:
            idx, (x0, y0, x1, y1), g = replace[k]
            ident = struct.pack('<16f', *[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1])
            body = (struct.pack('<II', img_paint, n_img + idx) + struct.pack('<4f', 0, 0, x1 - x0, y1 - y0)
                    + struct.pack('<4f', x0, y0, x1, y1) + struct.pack('<4I', 0, 0, 0, 0) + struct.pack('<I', 1))
            seq = [struct.pack('<I', SAVE << 24 | 4), struct.pack('<I', SET_M44 << 24 | 68) + ident,
                   struct.pack('<I', DRAW_IMAGE_RECT2 << 24 | (4 + len(body))) + body, struct.pack('<I', RESTORE << 24 | 4)]
            raw = b''.join(seq)
        elif op == DRAW_PATH:
            raw = raw[:8] + struct.pack('<I', path_map[u32(raw, 8)]) + raw[12:]
        out.append(raw); at += len(raw)
    pos_map[len(b[s['ops'][0]:s['ops'][1]])] = at
    stream = bytearray(b''.join(out)); j = 0
    while j < len(stream):                                           # fix 'offset to restore' of clips
        h = u32(stream, j); op, sz = h >> 24, h & 0xFFFFFF
        if op in CLIPS:
            v = u32(stream, j + sz - 4)
            if v: struct.pack_into('<I', stream, j + sz - 4, pos_map[v])
        j += sz
    o0, o1 = s['ops']
    b = b[:33] + struct.pack('<I', len(stream)) + bytes(stream) + b[o1:]
    # paints: add the plain paint
    s = split(b); p = tag_at(s, 'pnt '); e = tag_end(s, p)
    b = _repl(b, s, p + 4, e, struct.pack('<I', n_paints + 1) + b[p + 8:e] + plain)
    # paths: drop the ones now drawn as images
    s = split(b); p = tag_at(s, 'pth '); e = tag_end(s, p)
    body = b''.join(paths[i - 1]['raw'] for i in keep_paths)
    b = _repl(b, s, p + 4, e, struct.pack('<II', len(keep_paths), len(keep_paths)) + body)
    # images: append (create the section if there was none)
    s = split(b); q = tag_at(s, 'imag')
    recs = b''.join(struct.pack('<II', 0, len(x)) + x + b'\0' * (-len(x) % 4) for x in new_images)
    if q is None:
        e = s['aray'][1]; b = _repl(b, s, e, e, b'gami' + struct.pack('<I', len(new_images)) + recs)
    else:
        e = tag_end(s, q); b = _repl(b, s, q + 4, e, struct.pack('<I', n_img + len(new_images)) + b[q + 8:e] + recs)
    return b

def _repl(b, s, a, z, new):
    out = bytearray(b[:a] + new + b[z:])
    k = s['aray'][0]; struct.pack_into('<I', out, k + 4, u32(out, k + 4) + len(new) - (z - a))
    return bytes(out)
