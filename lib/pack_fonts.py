"""Fonts inside the layer files: a font this Mac has is kept by name only (its data is taken from
the Mac again when the shot is viewed); a web font is cut down to the characters the page uses.
Usage: pack_fonts.py SRC_DIR DST_DIR CHARS_TXT"""
import sys, os, io, glob, shutil, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from skpfonts import parse, enc_packed
from skpparts import split, parse_blob, u32
from fontTools.ttLib import TTFont
from fontTools import subset

HERE = os.path.dirname(os.path.abspath(__file__))
src_dir, out_dir, chars_path = sys.argv[1:4]
chars = open(chars_path, encoding='utf-8').read()
os.makedirs(out_dir, exist_ok=True)
_has = {}
def installed(ps):
    if ps not in _has:
        _has[ps] = bool(subprocess.run([os.path.join(HERE, 'fontpath'), ps], capture_output=True, text=True).stdout.strip())
    return _has[ps]
def used_glyphs(b):
    """glyph ids each typeface (1-based, as in the file) is drawn with, read from the text blobs:
    text inside frames or shadow DOM is not in chars.txt but is still in the blobs"""
    s = split(b); used = {}
    for tag, p in s['tags']:
        if tag != 'blob': continue
        i = p + 8
        for _ in range(u32(b, p + 4)):
            blob, i = parse_blob(b, i)
            for r in blob['runs']: used.setdefault(r['font']['tf'], set()).update(r['glyphs'])
    return used

log = {}
for f in sorted(glob.glob(os.path.join(src_dir, '*.skp'))):
    b = open(f, 'rb').read(); out = os.path.join(out_dir, os.path.basename(f))
    faces = parse(b)[2] if b.find(b'cfpt', 0, 1 << 20) >= 0 else []
    if not faces:
        open(out, 'wb').write(b); continue
    _, _, faces, end = parse(b)
    try: used = used_glyphs(b)
    except Exception: used = None          # could not read the text: keep web fonts whole
    parts = [b[:faces[0]['start']]]
    for k, x in enumerate(faces, 1):
        parts.append(b[x['start']:x['desc_end']])
        if x['length'] == 0 or installed(x['ps']):
            parts.append(enc_packed(0)); log[x['ps']] = 'on this Mac: name only'
        else:
            data = b[x['data_start']:x['data_start'] + x['length']]
            if used is None:
                parts.append(b[x['desc_end']:x['data_start'] + x['length']]); log[x['ps']] = 'web font: kept whole'; continue
            tt = TTFont(io.BytesIO(data))
            o = subset.Options(); o.retain_gids = True; o.layout_features = ['*']; o.name_IDs = ['*']; o.notdef_outline = True
            s = subset.Subsetter(o); s.populate(text=chars + ' ', gids=sorted(used.get(k, ()))); s.subset(tt)
            buf = io.BytesIO(); tt.save(buf); new = buf.getvalue()
            parts.append(enc_packed(len(new)) + new); log[x['ps']] = f'web font: {len(data):,} B -> {len(new):,} B (used characters only)'
    parts.append(b[end:])
    open(out, 'wb').write(b''.join(parts))
for p in glob.glob(os.path.join(src_dir, '*.json')): shutil.copy(p, out_dir)
for k, v in log.items(): print(f'  font {k}: {v}')
