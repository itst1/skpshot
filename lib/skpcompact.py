"""Make a fonts-by-ID SKP smaller, and undo it.
  compact: (1) merge identical paints  (2) drop glyph positions the font can predict
           (3) store coordinates as 16-bit numbers on a fine grid (lossy: grid of 1/16 px or finer)
  expand:  undoes (2) and (3) and gives back an SKP that Skia can read (fonts still by ID).
Usage: skpcompact.py compact|expand SRC_DIR DST_DIR"""
import sys, os, glob, json, struct, shutil, collections
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from skpparts import split, ops, u32, parse_paints, parse_blob, write_blob, PAINT_FIRST, SAVE_LAYER

F32 = np.float32
fonts = {}

def tag_at(s, tag):
    return next((p for t, p in s['tags'] if t == tag), None)

def tag_end(s, p):
    return min([q for _, q in s['tags'] if q > p] + [s['aray'][1]])

def replace_in_aray(b, s, a, z, new):
    """replace b[a:z] (inside the 'aray' section) and fix the section's size"""
    out = bytearray(b[:a] + new + b[z:])
    k = s['aray'][0]; struct.pack_into('<I', out, k + 4, u32(out, k + 4) + len(new) - (z - a))
    return bytes(out)

def font_ids(b):
    k = b.find(b'sdif', 0, 1 << 20); n = u32(b, k + 4); return list(b[k + 8:k + 8 + n])

# ---------- (1) paints ----------
def paint_slots(b, s):
    o0, o1 = s['ops']
    for op, j, body, sz in ops(b[o0:o1]):
        if op in PAINT_FIRST: yield o0 + body
        elif op == SAVE_LAYER:
            fl = u32(b, o0 + body)
            if fl & 2: yield o0 + body + 4 + (16 if fl & 1 else 0)

def merge_paints(b):
    s = split(b); p = tag_at(s, 'pnt ')
    if p is None: return b, (0, 0)
    n = u32(b, p + 4); end = tag_end(s, p)
    paints = parse_paints(b[p + 8:end], n)
    uniq, index, remap = [], {}, [0]
    for x in paints:
        if x not in index: uniq.append(x); index[x] = len(uniq)
        remap.append(index[x])
    b = bytearray(b)
    for a in paint_slots(b, s):
        i = u32(b, a); assert i <= n, (i, n)
        struct.pack_into('<I', b, a, remap[i])
    return replace_in_aray(bytes(b), s, p + 4, end, struct.pack('<I', len(uniq)) + b''.join(uniq)), (n, len(uniq))

# ---------- (2) glyph positions ----------
_tf = {}
def face(fid):
    import skia, base64
    from tfload import typeface
    e = fonts[f"F{fid}"]
    if 'data' not in e: return typeface(e['ps'])
    if fid not in _tf: _tf[fid] = skia.Typeface.MakeFromData(skia.Data.MakeWithCopy(base64.b64decode(e['data'])))
    return _tf[fid]

def widths(run, ids):
    import skia
    from tfload import typeface
    fl = (run['font']['packed'] >> 4) & 0xFFF
    f = skia.Font(face(ids[run['font']['tf'] - 1]), run['font']['size'])
    f.setSubpixel(bool(fl & 4)); f.setLinearMetrics(bool(fl & 8))
    # Chrome (HarfBuzz) keeps advances in 16.16 fixed point: cut to 1/65536
    return [F32(np.floor(x * 65536) / 65536) for x in f.getWidths(list(run['glyphs']))]

def pack_pos(pos, w):
    """first x, then only the glyphs whose x differs from 'previous x + width' (exact, float32)"""
    pos = [F32(x) for x in pos]; cur = pos[0]; exc = []
    for j in range(1, len(pos)):
        nxt = F32(cur + w[j - 1])
        if nxt != pos[j]: exc.append((j, pos[j])); nxt = pos[j]
        cur = nxt
    return struct.pack('<fH', pos[0], len(exc)) + b''.join(struct.pack('<Hf', j, v) for j, v in exc), len(exc)

def unpack_pos(data, n, w):
    x0, k = struct.unpack_from('<fH', data, 0)
    exc = dict(struct.unpack_from('<Hf', data, 6 + 6 * i) for i in range(k))
    pos = [F32(x0)]
    for j in range(1, n): pos.append(F32(exc[j]) if j in exc else F32(pos[-1] + w[j - 1]))
    return [float(x) for x in pos]

def map_blobs(b, fn, bounds_in=True, bounds_fn=None):
    s = split(b); p = tag_at(s, 'blob')
    if p is None: return b
    ids = font_ids(b); end = tag_end(s, p); i = p + 8; out = []
    for _ in range(u32(b, p + 4)):
        blob, i = parse_blob(b, i, bounds_in)
        for r in blob['runs']: fn(r, ids)
        if bounds_fn: blob['bounds'] = bounds_fn(blob, ids)
        out.append(write_blob(blob))
    assert i == end, (i, end)
    return replace_in_aray(b, s, p + 8, end, b''.join(out))

stats = {}
def drop_positions(r, ids):
    if r['kind'] != 1 or len(r['glyphs']) < 2: return
    data, nexc = pack_pos(r['pos'], widths(r, ids))
    stats['glyphs'] = stats.get('glyphs', 0) + len(r['glyphs']); stats['kept'] = stats.get('kept', 0) + 1 + nexc
    r['kind'] |= 0x40; r['pos_bytes'] = data

def font_of(r, ids):
    """the full skia Font of a run (size, scale, skew, flags, edging, hinting)"""
    import skia
    from tfload import typeface
    f = r['font']; pk = f['packed']; fl = (pk >> 4) & 0xFFF
    ft = skia.Font(face(ids[f['tf'] - 1]), f['size'], f.get('scaleX', 1.0), f.get('skewX', 0.0))
    ft.setForceAutoHinting(bool(fl & 1)); ft.setEmbeddedBitmaps(bool(fl & 2)); ft.setSubpixel(bool(fl & 4))
    ft.setLinearMetrics(bool(fl & 8)); ft.setEmbolden(bool(fl & 16)); ft.setBaselineSnap(bool(fl & 32))
    ft.setEdging(skia.Font.Edging((pk >> 2) & 3)); ft.setHinting(skia.FontHinting(pk & 3))
    return ft

def make_bounds(blob, ids):
    """rebuild the box around a text blob the same way Skia does when the blob is made"""
    import skia
    bb = skia.TextBlobBuilder()
    for r in blob['runs']:
        assert r['kind'] == 1 and not r['ext']
        bb.allocRunPosH(font_of(r, ids), list(r['glyphs']), [x + r['off'][0] for x in r['pos']], r['off'][1])
    k = bb.make().bounds()
    return struct.pack('<4f', k.left(), k.top(), k.right(), k.bottom())

def check_bounds(blob, ids):
    """used when saving: the box is dropped and rebuilt from the glyphs when viewing. It is only used to
    skip text outside the screen, so a box rebuilt from a web font cut down to the used characters
    (whose overall size changes a little) still works; count those cases"""
    if make_bounds(blob, ids) != blob['bounds']: stats['bounds_differ'] = stats.get('bounds_differ', 0) + 1
    return b''

def restore_positions(r, ids):
    if not r['kind'] & 0x40: return
    r['kind'] &= ~0x40; r['pos'] = unpack_pos(r['pos_bytes'], len(r['glyphs']), widths(r, ids))

# ---------- (3) coordinates as 16-bit ----------
# Coordinates are taken OUT of the op stream and the path section and stored together as int16
# on a grid of 1/2^k px (k up to 6, chosen per file so the biggest value still fits).
# text origins (45) and moves (68) are left exact: rounding them shifts whole lines of text
OP_COORDS = {3: (0, 4), 4: (0, 12), 12: (4, 4), 21: (4, 4), 22: (4, 12), 73: (24, 4)}

def op_hole(op, b, body):
    """(offset in body, number of floats) of the coordinates of one op, or None"""
    if op in OP_COORDS: return OP_COORDS[op]
    if op == SAVE_LAYER and u32(b, body) & 1: return (4, 4)
    return None

def rebuild(b, take):
    """Walk ops and paths. take=True: cut the coordinates out (returns new bytes, [op floats, path floats]).
    take=False: b is a cut file; 'take' is replaced by the floats to put back."""
    o0 = 33 + 4; n_ops = u32(b, 33); stream = b[o0:o0 + n_ops]
    put = None if take is True else [list(x) for x in take]
    got = [[], []]; out = []; j = 0
    while j < len(stream):
        h = u32(stream, j); op, sz = h >> 24, h & 0xFFFFFF
        assert sz != 0xFFFFFF
        body = stream[j + 4:j + sz]; hole = op_hole(op, body, 0)
        if hole:
            off, n = hole
            if take is True:
                got[0] += struct.unpack_from(f'<{n}f', body, off); body = body[:off] + body[off + 4 * n:]
            else:
                vals = [put[0].pop(0) for _ in range(n)]
                body = body[:off] + struct.pack(f'<{n}f', *vals) + body[off:]
        out.append(struct.pack('<I', op << 24 | (len(body) + 4)) + body); j += sz
    ops_new = b''.join(out)
    b2 = b[:33] + struct.pack('<I', len(ops_new)) + ops_new + b[o0 + n_ops:]
    s = split(b2); p = tag_at(s, 'pth ')
    if p is not None:
        i = p + 12; parts = [b2[p:p + 12]]                      # tag, count, count again
        for _ in range(u32(b2, p + 4)):
            if u32(b2, i) >> 28 == 1:                            # rounded rectangle: kept as it is
                parts.append(b2[i:i + 56]); i += 56; continue
            hdr, npt, ncon, nvb = struct.unpack_from('<4I', b2, i); parts.append(b2[i:i + 16]); i += 16
            if take is True:
                got[1] += struct.unpack_from(f'<{2 * npt}f', b2, i); i += 8 * npt
            else:
                vals = [put[1].pop(0) for _ in range(2 * npt)]
                parts.append(struct.pack(f'<{2 * npt}f', *vals))
            rest = 4 * ncon + nvb + (-nvb % 4); parts.append(b2[i:i + rest]); i += rest
        assert i == tag_end(s, p), 'path layout'
        b2 = replace_in_aray(b2, s, p, i, b''.join(parts))
    return b2, got

SENT = -32768
OPS_MAX_SH = int(os.environ.get('OPS_SH', 6))                   # finest grid for op coordinates: 1/2^6 = 1/64 px
PATH_SH = int(os.environ.get('PATH_SH', 10))                     # path points: grid of 1/1024, stored as the step from the point before

def quantize(b):
    b, (opv, pathv) = rebuild(b, True)
    out = b''; info = []
    v = np.array(opv, np.float64)                                # ops: absolute, grid 1/2^sh px
    ok = np.isfinite(v) & (np.abs(v) < 2048)
    m = max(np.abs(v[ok]).max() if ok.any() else 1, 1)
    sh = int(min(OPS_MAX_SH, np.floor(np.log2(32767 / m))))
    q = np.full(len(v), SENT, np.int16); q[ok] = np.round(v[ok] * 2 ** sh).astype(np.int16)
    extra = v[~ok].astype(np.float32)
    out += struct.pack('<bII', sh, len(q), len(extra)) + q.tobytes() + extra.tobytes()
    info.append((len(q), f'1/{2 ** sh}px'))
    Q = np.round(np.array(pathv, np.float64) * 2 ** PATH_SH).astype(np.int64)   # paths: steps
    prev = np.concatenate([[0, 0], Q[:-2]]) if len(Q) else Q
    D = Q - prev; ok = np.abs(D) < 32767
    d = np.where(ok, D, SENT).astype(np.int16); extra = Q[~ok].astype(np.int32)
    out += struct.pack('<bII', PATH_SH, len(d), len(extra)) + d.tobytes() + extra.tobytes()
    info.append((len(d), f'1/{2 ** PATH_SH}px, step'))
    sec = b'mnuq' + struct.pack('<I', len(out)) + out + b'\0' * (-len(out) % 4)
    e = split(b)['aray'][1]
    return b[:e] + sec + b[e:], info

def unquantize(b):
    e = split(b)['aray'][1]
    assert b[e:e + 4] == b'mnuq'; n = u32(b, e + 4); data = b[e + 8:e + 8 + n]
    b = b[:e] + b[e + 8 + n + (-n % 4):]
    sh, cnt, ne = struct.unpack_from('<bII', data, 0); i = 9
    q = np.frombuffer(data, np.int16, cnt, i); i += 2 * cnt
    extra = list(np.frombuffer(data, np.float32, ne, i)); i += 4 * ne
    opv = [float(extra.pop(0)) if x == SENT else float(F32(int(x) / 2 ** sh)) for x in q]
    psh, cnt, ne = struct.unpack_from('<bII', data, i); i += 9
    d = np.frombuffer(data, np.int16, cnt, i); i += 2 * cnt
    extra = list(np.frombuffer(data, np.int32, ne, i)); Q = []
    for k, x in enumerate(d):
        Q.append(int(extra.pop(0)) if x == SENT else (Q[k - 2] if k >= 2 else 0) + int(x))
    pathv = [float(F32(x / 2 ** psh)) for x in Q]
    return rebuild(b, [opv, pathv])[0]

# ---------- (4) short moves ----------
# A 4x4 matrix (16 floats, column-major) that only moves / scales / turns in 2D is stored with
# only the numbers that matter. The op code says which form it is; expand() rebuilds the matrix.
MOVE_OPS = {68: 0xE0, 71: 0xF0}          # CONCAT44, SET_M44 -> base code of the short forms
SHORT = {1: (12, 13), 2: (0, 5, 12, 13), 3: (0, 1, 4, 5, 12, 13)}   # translate / scale / 2D affine
ID44 = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]

def move_form(m):
    for kind in (1, 2, 3):
        keep = SHORT[kind]
        if all(m[i] == ID44[i] for i in range(16) if i not in keep): return kind
    return 0

def map_ops(b, fn):
    o0 = 37; n = u32(b, 33); stream = b[o0:o0 + n]; out = []; j = 0
    while j < len(stream):
        h = u32(stream, j); op, sz = h >> 24, h & 0xFFFFFF; assert sz != 0xFFFFFF
        op, body = fn(op, stream[j + 4:j + sz])
        out.append(struct.pack('<I', op << 24 | (len(body) + 4)) + body); j += sz
    new = b''.join(out)
    return b[:33] + struct.pack('<I', len(new)) + new + b[o0 + n:]

move_stats = collections.Counter()
def shorten_move(op, body):
    if op not in MOVE_OPS: return op, body
    m = struct.unpack('<16f', body); kind = move_form(m)
    move_stats[kind] += 1
    if not kind: return op, body
    return MOVE_OPS[op] + kind, struct.pack(f'<{len(SHORT[kind])}f', *[m[i] for i in SHORT[kind]])

def restore_move(op, body):
    for base_op, code in MOVE_OPS.items():
        if code < op <= code + 3:
            keep = SHORT[op - code]; m = list(map(float, ID44))
            for i, v in zip(keep, struct.unpack(f'<{len(keep)}f', body)): m[i] = v
            return base_op, struct.pack('<16f', *m)
    return op, body

# ---------- (5) images as WebP ----------
# Skia turns PNG and WebP pixels into "colour x alpha" values with different rounding, so a plain
# lossless WebP can come out 1 step off on half-transparent pixels. For those pixels we pick, per
# channel, a colour value whose WebP result equals what the PNG gives. Kept only if every pixel matches.
_webp_table = None
def webp_premul_table():
    """T[a][c] = value Skia gives for colour c at alpha a when reading a WebP"""
    global _webp_table
    if _webp_table is None:
        import io, skia
        from PIL import Image
        c, al = np.meshgrid(np.arange(256), np.arange(256))
        im = np.stack([c, c, c, al], -1).astype(np.uint8)
        buf = io.BytesIO(); Image.fromarray(im, 'RGBA').save(buf, 'WEBP', lossless=True, quality=100, exact=True)
        _webp_table = skia.Image.MakeFromEncoded(skia.Data(buf.getvalue())).toarray(
            colorType=skia.kRGBA_8888_ColorType, alphaType=skia.kPremul_AlphaType)[..., 0].astype(int)
    return _webp_table

def skia_premul(data):
    import skia
    return skia.Image.MakeFromEncoded(skia.Data(data)).toarray(
        colorType=skia.kRGBA_8888_ColorType, alphaType=skia.kPremul_AlphaType).astype(int)

def to_webp(data):
    import io
    from PIL import Image
    target = skia_premul(data)                      # what Skia shows for the PNG
    src = np.asarray(Image.open(io.BytesIO(data)).convert('RGBA')).astype(int).copy()
    T = webp_premul_table()
    for y, x in zip(*np.nonzero(target[..., 3] < 255)):
        al = target[y, x, 3]
        for ch in range(3):
            if T[al, src[y, x, ch]] != target[y, x, ch]:
                hit = np.nonzero(T[al] == target[y, x, ch])[0]
                if len(hit): src[y, x, ch] = hit[np.argmin(np.abs(hit - src[y, x, ch]))]
    best = None
    for exact in (False, True):     # exact=False lets WebP drop the hidden colour of fully transparent pixels
        buf = io.BytesIO(); Image.fromarray(src.astype(np.uint8), 'RGBA').save(buf, 'WEBP', lossless=True, quality=100, method=6, exact=exact)
        w = buf.getvalue()
        if np.array_equal(skia_premul(w), target) and (best is None or len(w) < len(best)): best = w
    return best

def webp_images(b):
    s = split(b); p = tag_at(s, 'imag')
    if p is None: return b, []
    end = tag_end(s, p); i = p + 8; parts = []; log = []
    for _ in range(u32(b, p + 4)):
        flags, ln = struct.unpack_from('<II', b, i); assert not flags & 1, 'mipmaps'
        data = b[i + 8:i + 8 + ln]; i += 8 + ln + (-ln % 4)
        if data[:4] == b'\x89PNG':
            w = to_webp(data)
            log.append((len(data), len(w) if w else 'kept as PNG'))
            if w and len(w) < len(data): data = w
        parts.append(struct.pack('<II', flags, len(data)) + data + b'\0' * (-len(data) % 4))
    assert i == end
    return replace_in_aray(b, s, p + 8, end, b''.join(parts)), log

# ---------- (6) small text containers ----------
# The blob section is rewritten in a short form: one table of font settings per file, and per
# text run only what cannot be worked out (font no., glyph count, glyphs, positions).
def varint(n):
    out = b''
    while True:
        out += bytes([n & 0x7F | (0x80 if n > 0x7F else 0)]); n >>= 7
        if not n: return out

def read_varint(b, i):
    n = sh = 0
    while True:
        v = b[i]; i += 1; n |= (v & 0x7F) << sh; sh += 7
        if not v & 0x80: return n, i

def pack_blobs(b):
    s = split(b); p = tag_at(s, 'blob')
    if p is None: return b
    end = tag_end(s, p); i = p + 8; blobs = []
    for _ in range(u32(b, p + 4)):
        blob, i = parse_blob(b, i, False); blobs.append(blob)
    assert i == end
    table = []
    for bl in blobs:
        for r in bl['runs']:
            if r['font']['raw'] not in table: table.append(r['font']['raw'])
    assert len(table) < 256
    out = [bytes([len(table)])] + [bytes([len(f)]) + f for f in table]
    for bl in blobs:
        out.append(varint(len(bl['runs'])))
        for r in bl['runs']:
            assert not r['ext'] and r['kind'] & 0x3F == 1, 'only horizontal runs'
            has_off = r['off'] != (0.0, 0.0)
            # first x is almost always 0: then flag 0x20 and leave those 4 bytes out
            if r['kind'] & 0x40: pos = r['pos_bytes']
            else: pos = struct.pack(f'<{len(r["pos"])}f', *r['pos'])
            zero = pos[:4] == b'\0\0\0\0'
            if zero: pos = pos[4:]
            out.append(bytes([table.index(r['font']['raw']), r['kind'] | (0x80 if has_off else 0) | (0x20 if zero else 0)]))
            out.append(varint(len(r['glyphs'])))
            if has_off: out.append(struct.pack('<2f', *r['off']))
            out.append(struct.pack(f'<{len(r["glyphs"])}H', *r['glyphs']))
            if r['kind'] & 0x40: out.append(varint(len(pos)) + pos)
            else: out.append(pos)
    data = b''.join(out); data += b'\0' * (-len(data) % 4)
    return replace_in_aray(b, s, p + 8, end, data)

def unpack_blobs(b):
    from skpparts import parse_font
    s = split(b); p = tag_at(s, 'blob')
    if p is None: return b
    end = tag_end(s, p); i = p + 8
    nt = b[i]; i += 1; table = []
    for _ in range(nt):
        ln = b[i]; table.append(parse_font(b[i + 1:i + 1 + ln], 0)[0]); i += 1 + ln
    out = []
    for _ in range(u32(b, p + 4)):
        nr, i = read_varint(b, i); runs = []
        for _ in range(nr):
            fi, kind = b[i], b[i + 1]; i += 2
            n, i = read_varint(b, i)
            off = (0.0, 0.0)
            if kind & 0x80: off = struct.unpack_from('<2f', b, i); i += 8
            zero = kind & 0x20; kind &= 0x5F
            glyphs = struct.unpack_from(f'<{n}H', b, i); i += 2 * n
            r = dict(kind=kind, ext=0, text_size=None, off=off, font=table[fi], glyphs=glyphs, pos=[], pos_bytes=b'', extra=b'')
            head = b'\0\0\0\0' if zero else b''
            if kind & 0x40: ln, i = read_varint(b, i); r['pos_bytes'] = head + bytes(b[i:i + ln]); i += ln
            else:
                m = 4 * n - len(head); raw = head + bytes(b[i:i + m]); i += m
                r['pos'] = list(struct.unpack(f'<{n}f', raw))
            runs.append(r)
        out.append(write_blob({'bounds': b'', 'runs': runs}))
    return replace_in_aray(b, s, p + 8, end, b''.join(out))

# ---------- (7) small text-drawing ops ----------
# DRAW_TEXT_BLOB = paint no. (4 B), blob no. (4 B), x, y (4 B each). Blobs are drawn in order, so the
# blob no. is dropped; paint no. -> 1 byte; x on a 1/64 grid as 4 bytes; y as 2 bytes when it is whole.
TEXT_OP, SHORT_TEXT = 45, 0xD1
text_state = {'n': 0, 'ok': True}

def shorten_text(op, body):
    if op != TEXT_OP: return op, body
    paint, blob, x, y = struct.unpack('<IIff', body)
    text_state['n'] += 1
    x64 = x * 64
    if (blob == text_state['n'] and paint < 256 and x64 == int(x64) and abs(x64) < 2 ** 31
            and y == int(y) and -32768 <= y < 32768):
        return SHORT_TEXT, struct.pack('<Bih', paint, int(x64), int(y))
    return op, body

def restore_text(op, body):
    if op == TEXT_OP: text_state['n'] += 1; return op, body
    if op != SHORT_TEXT: return op, body
    text_state['n'] += 1
    paint, x64, y = struct.unpack('<Bih', body)
    return TEXT_OP, struct.pack('<IIff', paint, text_state['n'], x64 / 64, float(y))

if __name__ == '__main__':
    mode, src, dst = sys.argv[1:4]
    os.makedirs(dst, exist_ok=True)
    fonts.update(json.load(open(os.path.join(src, 'fonts.json'))))
    for p in glob.glob(os.path.join(src, '*.json')): shutil.copy(p, dst)
    for f in sorted(glob.glob(os.path.join(src, '*.skp'))):
        b = open(f, 'rb').read(); n0 = len(b); name = os.path.basename(f)
        if mode == 'compact':
            stats.clear()
            import rasterize
            print(name); b = rasterize.rasterize(b, lambda png: len(to_webp(png) or png)); nr = n0 - len(b); n0 = len(b)
            b, (pn, pu) = merge_paints(b); n1 = len(b)
            b = map_blobs(b, lambda r, ids: None, bounds_fn=check_bounds); nb = n1 - len(b); n1 = len(b)
            b = map_blobs(b, drop_positions, bounds_in=False); n2 = len(b)
            b = pack_blobs(b); nbox = n2 - len(b); n2 = len(b)
            b, q = quantize(b); n3 = len(b)
            move_stats.clear(); b = map_ops(b, shorten_move); n4 = len(b)
            text_state['n'] = 0; b = map_ops(b, shorten_text); ntext = n4 - len(b); n4 = len(b)
            b, imgs = webp_images(b)
            print(f"{name}: {n0:,} B -> paints {pn}->{pu} -{n0 - n1:,} B / glyph positions {stats.get('glyphs', 0)}->{stats.get('kept', 0)} -{n1 - n2:,} B / coordinates {q} -{n2 - n3:,} B"
                  f" / text boxes -{nb:,} B / containers -{nbox:,} B / text ops -{ntext:,} B / moves {dict(move_stats)} -{n3 - n4:,} B / images {imgs} -> {len(b):,} B")
        else:
            b = map_ops(b, restore_move)
            text_state['n'] = 0; b = map_ops(b, restore_text)
            b = unquantize(b)
            b = unpack_blobs(b)
            b = map_blobs(b, restore_positions, bounds_in=False, bounds_fn=make_bounds)
        open(os.path.join(dst, name), 'wb').write(b)
