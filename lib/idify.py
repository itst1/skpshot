"""Move font descriptions out of every layer file into ONE shared table (fonts.json).
Each layer keeps only a list of 1-byte font IDs, in the same order as before,
so the text in the file still points at the right font by its position."""
import sys, os, glob, json, struct, base64, shutil, hashlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from skpfonts import parse, build_desc

src_dir, out_dir = sys.argv[1:3]
os.makedirs(out_dir, exist_ok=True)
table = {}          # descriptor bytes -> id
info = {}           # id -> readable + descriptor
for f in sorted(glob.glob(os.path.join(src_dir, '*.skp'))):
    b = open(f, 'rb').read()
    t = b.find(b'cfpt', 0, 1 << 20)
    if t < 0:
        open(os.path.join(out_dir, os.path.basename(f)), 'wb').write(b); continue
    _, count, faces, end = parse(b)
    ids = []
    for x in faces:
        desc = b[x['start']:x['desc_end']]
        data = b[x['data_start']:x['data_start'] + x['length']]          # empty: font on this Mac, by name
        key = desc + hashlib.sha1(data).digest()
        if key not in table:
            fid = len(table) + 1
            table[key] = fid
            entry = {'family': x['family'], 'full': x['full'], 'ps': x['ps'], 'weight': int(x['weight'] or 400)}
            try: same = build_desc(**entry) == desc
            except Exception: same = False
            if not same: entry['desc'] = base64.b64encode(desc).decode()
            if data: entry['data'] = base64.b64encode(data).decode()     # web font, cut to the used characters
            info[f'F{fid}'] = entry
        ids.append(table[key])
    sec = b'sdif' + struct.pack('<I', len(ids)) + bytes(ids)
    sec += b'\0' * (-len(sec) % 4)
    open(os.path.join(out_dir, os.path.basename(f)), 'wb').write(b[:t] + sec + b[end:])
    print(f"{os.path.basename(f)}: {count} fonts ({end - t:,} B) -> IDs {['F%d' % i for i in ids]} ({len(sec)} B)")
open(os.path.join(out_dir, 'fonts.json'), 'w').write('{\n' + ',\n'.join(f' "{k}": ' + json.dumps(v, ensure_ascii=False) for k, v in info.items()) + '\n}\n')
for p in glob.glob(os.path.join(src_dir, '*.json')):
    if os.path.basename(p) != 'fonts.json': shutil.copy(p, out_dir)
print('shared table fonts.json:', {k: v['ps'] for k, v in info.items()}, os.path.getsize(os.path.join(out_dir, 'fonts.json')), 'B')
