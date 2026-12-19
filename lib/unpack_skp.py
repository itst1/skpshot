"""Before replay: put back the installed fonts that were saved by name / by ID only,
taking them from this Mac's own font files. Usage: unpack_skp.py SRC DST"""
import sys, os, io, glob, json, struct, base64
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from skpfonts import parse, enc_packed, build_desc
from tfload import font_bytes

src_dir, out_dir = sys.argv[1:3]
os.makedirs(out_dir, exist_ok=True)
cache = {}
def local_font(ps):
    if ps not in cache: cache[ps] = font_bytes(ps)
    return cache[ps]
fonts_json = os.path.join(src_dir, 'fonts.json')
shared = json.load(open(fonts_json)) if os.path.exists(fonts_json) else {}

def from_ids(b):
    k = b.find(b'sdif', 0, 1 << 20)
    if k < 0: return b
    n = struct.unpack_from('<I', b, k + 4)[0]; ids = b[k + 8:k + 8 + n]
    end = k + 8 + n + (-(8 + n) % 4)
    out = [b'cfpt', struct.pack('<I', n)]
    for i in ids:
        f = shared[f'F{i}']
        d = base64.b64decode(f['data']) if 'data' in f else local_font(f['ps'])
        desc = base64.b64decode(f['desc']) if 'desc' in f else build_desc(f['family'], f['full'], f['ps'], f['weight'])
        out += [desc, enc_packed(len(d)), d]
    return b[:k] + b''.join(out) + b[end:]

for fn in sorted(glob.glob(os.path.join(src_dir, '*.skp'))):
    b = from_ids(open(fn, 'rb').read())
    if b.find(b'cfpt', 0, 1 << 20) >= 0:
        _, _, faces, end = parse(b)
        if faces:
            parts = [b[:faces[0]['start']]]
            for x in faces:
                parts.append(b[x['start']:x['desc_end']])
                if x['length'] == 0:
                    d = local_font(x['ps']); parts.append(enc_packed(len(d)) + d)
                else:
                    parts.append(b[x['data_start'] - len(enc_packed(x['length'])):x['data_start'] + x['length']])
            parts.append(b[end:]); b = b''.join(parts)
    # Chrome writes picture format 110; skia-python reads up to 109 (the parts we use are the same).
    # Pictures nested inside (e.g. CSS background patterns as picture shaders) carry the number too.
    b = b.replace(b'skiapict' + struct.pack('<I', 110), b'skiapict' + struct.pack('<I', 109))
    open(os.path.join(out_dir, os.path.basename(fn)), 'wb').write(b)
print('fonts restored from this Mac:', ', '.join(cache))
import shutil
for p in glob.glob(os.path.join(src_dir, '*.json')):
    if os.path.basename(p) != 'fonts.json': shutil.copy(p, out_dir)
