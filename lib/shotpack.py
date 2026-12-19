"""One-file screenshot format (.shot).

  pack   DIR  OUT.shot   # DIR = compacted layers (layer_*.skp) + fonts.json + layout.json
  unpack IN.shot DIR     # gives back exactly the same files

Layout of a .shot file:
  'SHT1'  u8 method (1 = xz/LZMA2, 2 = brotli)
  varint number of images, varint length of each, then the images as they are (WebP: not compressed again)
  the rest, compressed once: varint index length, index (JSON), then one stream per kind of data,
  each holding that kind from ALL layers one after another (all ops together, all text together, ...),
  so similar data sits side by side and compresses better.
"""
import sys, os, glob, json, struct, lzma, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from skpparts import split, u32

KINDS = ['ops', 'text', 'paths', 'paints', 'opcoords', 'pathcoords', 'fontids', 'json', 'other']
TAGKIND = {'pnt ': 'paints', 'pth ': 'paths', 'blob': 'text'}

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

def tag_end(s, p): return min([q for _, q in s['tags'] if q > p] + [s['aray'][1]])

def cut(b, images):
    """split one layer file into (kind, bytes) pieces, in file order; image data goes to `images`"""
    s = split(b); parts = []                                    # (start, end, kind)
    parts.append((s['ops'][0] - 4, s['ops'][1], 'ops'))
    k = b.find(b'sdif', 0, 1 << 20); nf = u32(b, k + 4)
    parts.append((k, k + 8 + nf + (-(8 + nf) % 4), 'fontids'))
    img_at = {}
    for t, p in s['tags']:
        if t == 'imag':
            i = p + 8
            for _ in range(u32(b, p + 4)):
                fl, ln = struct.unpack_from('<II', b, i); img_at[i + 8] = ln; i += 8 + ln + (-ln % 4)
        elif t in TAGKIND:
            parts.append((p, tag_end(s, p), TAGKIND[t]))
    e = s['aray'][1]; nq = u32(b, e + 4); d = b[e + 8:e + 8 + nq]
    sh, cnt, ne = struct.unpack_from('<bII', d, 0); a1 = 9 + 2 * cnt + 4 * ne
    parts += [(e, e + 8 + a1, 'opcoords'), (e + 8 + a1, e + 8 + nq + (-nq % 4), 'pathcoords')]
    for a, ln in img_at.items(): parts.append((a, a + ln, 'image'))
    parts.sort(); out = []; at = 0
    for a, z, kind in parts:
        assert a >= at, 'overlap'
        if a > at: out.append(('other', b[at:a]))
        if kind == 'image': images.append(b[a:z]); out.append(('image', b''))
        else: out.append((kind, b[a:z]))
        at = z
    if at < len(b): out.append(('other', b[at:]))
    return out

def compress(data):
    xz = lzma.compress(data, format=lzma.FORMAT_RAW, filters=[{'id': lzma.FILTER_LZMA2, 'preset': 9 | lzma.PRESET_EXTREME}])
    try:
        br = subprocess.run(['brotli', '-q', '11', '-w', '24', '-c'], input=data, capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        br = None
    return (2, br) if br is not None and len(br) < len(xz) else (1, xz)

def decompress(method, data):
    if method == 1:
        return lzma.decompress(data, format=lzma.FORMAT_RAW, filters=[{'id': lzma.FILTER_LZMA2}])
    return subprocess.run(['brotli', '-d', '-c'], input=data, capture_output=True, check=True).stdout

def pack(src, out):
    images = []; streams = {k: [] for k in KINDS}; index = []
    for f in sorted(glob.glob(os.path.join(src, '*'))):
        name = os.path.basename(f); b = open(f, 'rb').read()
        pieces = cut(b, images) if name.endswith('.skp') else [('json', b)]
        index.append([name, [[KINDS.index(k) if k != 'image' else -1, len(x)] for k, x in pieces]])
        for k, x in pieces:
            if k != 'image': streams[k].append(x)
    idx = json.dumps(index, separators=(',', ':')).encode()
    body = varint(len(idx)) + idx + b''.join(b''.join(streams[k]) for k in KINDS)
    method, packed = compress(body)
    head = b'SHT1' + bytes([method]) + varint(len(images)) + b''.join(varint(len(x)) for x in images)
    open(out, 'wb').write(head + b''.join(images) + packed)
    sizes = {k: len(b''.join(v)) for k, v in streams.items()}
    return dict(total=len(head) + sum(map(len, images)) + len(packed), head=len(head),
                images=sum(map(len, images)), packed=len(packed), method='xz' if method == 1 else 'brotli', raw=sizes)

def unpack(path, dst):
    b = open(path, 'rb').read(); assert b[:4] == b'SHT1'
    method = b[4]; n, i = read_varint(b, 5); lens = []
    for _ in range(n): ln, i = read_varint(b, i); lens.append(ln)
    images = []
    for ln in lens: images.append(b[i:i + ln]); i += ln
    body = decompress(method, b[i:])
    il, j = read_varint(body, 0); index = json.loads(body[j:j + il]); j += il
    # where each kind's stream starts: lengths come from the index
    total = {k: 0 for k in KINDS}
    for name, pieces in index:
        for k, ln in pieces:
            if k >= 0: total[KINDS[k]] += ln
    pos = {}
    for k in KINDS: pos[k] = j; j += total[k]
    os.makedirs(dst, exist_ok=True); img = iter(images)
    for name, pieces in index:
        out = []
        for k, ln in pieces:
            if k < 0: out.append(next(img))
            else: kk = KINDS[k]; out.append(body[pos[kk]:pos[kk] + ln]); pos[kk] += ln
        open(os.path.join(dst, name), 'wb').write(b''.join(out))

if __name__ == '__main__':
    if sys.argv[1] == 'pack':
        r = pack(sys.argv[2], sys.argv[3]); print(json.dumps(r, ensure_ascii=False))
    else:
        unpack(sys.argv[2], sys.argv[3])
