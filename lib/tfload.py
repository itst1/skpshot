"""Load the exact font face (by PostScript name) from this Mac as a skia Typeface.
Faces inside .ttc collections are first copied out as a standalone font."""
import subprocess, os, io, skia
from fontTools.ttLib import TTCollection, TTFont
_c = {}
HERE = os.path.dirname(os.path.abspath(__file__))
def font_bytes(ps):
    path = subprocess.run([os.path.join(HERE, 'fontpath'), ps], capture_output=True, text=True).stdout.strip()
    if path.lower().endswith(('.ttc', '.otc')):
        f = next(f for f in TTCollection(path).fonts if f['name'].getDebugName(6) == ps)
    else:
        f = TTFont(path)
    buf = io.BytesIO(); f.save(buf); return buf.getvalue()
def typeface(ps):
    if ps not in _c:
        _c[ps] = skia.Typeface.MakeFromData(skia.Data.MakeWithCopy(font_bytes(ps)))
    return _c[ps]
