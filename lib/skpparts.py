"""Read/write the parts of a (fonts-by-ID) SKP: op stream, paints, text blobs, paths, images."""
import struct

def u32(b, i): return struct.unpack_from('<I', b, i)[0]

def ops(stream):
    j = 0
    while j < len(stream):
        h = u32(stream, j); op, sz = h >> 24, h & 0xFFFFFF; body = j + 4
        if sz == 0xFFFFFF: sz = u32(stream, j + 4); body = j + 8
        yield op, j, body, sz
        j += sz

# ops whose first argument is a paint index (1-based, 0 = none)
PAINT_FIRST = {12, 13, 14, 16, 21, 22, 40, 45, 73}
SAVE_LAYER = 52

def split(b):
    """-> dict with byte ranges of each section"""
    n = u32(b, 33); s = {'ops': (37, 37 + n)}
    i = 37 + n
    assert b[i:i + 4] == b'tcaf'; i += 8 + u32(b, i + 4)
    if b[i:i + 4] == b'sdif':
        c = u32(b, i + 4); i += 8 + c + (-(8 + c) % 4)
    elif b[i:i + 4] == b'cfpt':
        import skpfonts; i = skpfonts.parse(b)[3]
    assert b[i:i + 4] == b'yara', b[i:i + 8]
    s['aray'] = (i, i + 8 + u32(b, i + 4))
    j = i + 8; end = s['aray'][1]; tags = []
    while j < end:
        tag = b[j:j + 4][::-1].decode(); tags.append((tag, j))
        # paints can hold whole pictures (CSS patterns as picture shaders) with their own section tags
        # inside, so their end is found by reading them, not by searching for the next tag
        j = j + 8 + paints_len(b, j + 8, u32(b, j + 4)) if tag == 'pnt ' else next_tag(b, j, end)
    s['tags'] = tags
    return s

KNOWN = [b' tnp', b' htp', b'bolb', b'gami', b'guls', b'trev', b'tcip', b'lbrd']
def next_tag(b, j, end):
    k = [x for x in (b.find(t, j + 8, end) for t in KNOWN) if x > 0]
    return min(k) if k else end

def paints_len(b, i0, n):
    i = i0
    for _ in range(n):
        packed = u32(b, i + 24); i += 28
        if (packed >> 24) & 2:
            for _ in range(6):
                idx = u32(b, i); i += 4
                if idx: i += 4 + u32(b, i)
    return i - i0

def parse_paints(seg, n):
    i = 0; out = []
    for _ in range(n):
        s = i; packed = u32(seg, i + 24); i += 28
        if (packed >> 24) & 2:                 # has effects: 6 flattenables
            for _ in range(6):
                idx = u32(seg, i); i += 4
                if idx: i += 4 + u32(seg, i)
        out.append(bytes(seg[s:i]))
    assert i == len(seg)
    return out

def bytearray_at(b, i):
    n = u32(b, i); return i + 4, n, i + 4 + n + (-n % 4)

def parse_font(b, i):
    packed = u32(b, i); s = i; i += 4
    f = {'packed': packed, 'size': ((packed >> 16) & 0xFF) if packed >> 31 else None, 'tf': 0}
    if not packed >> 31: f['size'] = struct.unpack_from('<f', b, i)[0]; i += 4
    if packed & (1 << 30): f['scaleX'] = struct.unpack_from('<f', b, i)[0]; i += 4
    if packed & (1 << 29): f['skewX'] = struct.unpack_from('<f', b, i)[0]; i += 4
    if packed & (1 << 28): f['tf'] = u32(b, i); i += 4
    f['raw'] = bytes(b[s:i])
    return f, i

def parse_blob(b, i, has_bounds=True):
    """-> (blob dict, next index)"""
    blob = {'bounds': bytes(b[i:i + 16]) if has_bounds else b'', 'runs': []}; i += 16 if has_bounds else 0
    while True:
        cnt = u32(b, i); i += 4
        if cnt == 0: break
        pe = u32(b, i); i += 4; pos_kind, ext = pe & 0xFF, (pe >> 8) & 0xFF
        text_size = None
        if ext: text_size = u32(b, i); i += 4
        off = struct.unpack_from('<2f', b, i); i += 8
        font, i = parse_font(b, i)
        g0, gn, i = bytearray_at(b, i); glyphs = struct.unpack_from(f'<{cnt}H', b, g0)
        p0, pn, i = bytearray_at(b, i); pos_bytes = bytes(b[p0:p0 + pn])
        pos = struct.unpack_from(f'<{pn // 4}f', b, p0) if not pos_kind & 0x40 else ()
        extra = b''
        if ext:
            s = i; _, _, i = bytearray_at(b, i); _, _, i = bytearray_at(b, i); extra = bytes(b[s:i])
        blob['runs'].append(dict(kind=pos_kind, ext=ext, text_size=text_size, off=off, font=font,
                                 glyphs=glyphs, pos=list(pos), pos_bytes=pos_bytes, extra=extra))
    return blob, i

def pad(x): return x + b'\0' * (-len(x) % 4)

def write_blob(blob):
    out = [blob['bounds']]
    for r in blob['runs']:
        out.append(struct.pack('<II', len(r['glyphs']), r['kind'] | (r['ext'] << 8)))
        if r['ext']: out.append(struct.pack('<I', r['text_size']))
        out.append(struct.pack('<2f', *r['off'])); out.append(r['font']['raw'])
        g = struct.pack(f'<{len(r["glyphs"])}H', *r['glyphs']); out.append(struct.pack('<I', len(g)) + pad(g))
        p = r['pos_bytes'] if r['kind'] & 0x40 else struct.pack(f'<{len(r["pos"])}f', *r['pos']); out.append(struct.pack('<I', len(p)) + pad(p))
        out.append(r['extra'])
    out.append(b'\0\0\0\0')
    return b''.join(out)
