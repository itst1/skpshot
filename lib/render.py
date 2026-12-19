"""Play back every layer with Skia and put the layers together as layout.json says.
Usage: render.py SKP_DIR OUT_PNG"""
import sys, os, json, skia
from PIL import Image
src, out = sys.argv[1:3]
lay = json.load(open(os.path.join(src, 'layout.json'))); W, H = lay['viewport']
canvas = Image.new('RGBA', (W, H), 'white')
for n, x, y, *_ in lay['layers']:
    pic = skia.Picture.MakeFromData(skia.Data.MakeFromFileName(os.path.join(src, n + '.skp')))
    r = pic.cullRect(); w, h = max(int(r.right()), 1), max(int(r.bottom()), 1)
    surf = skia.Surface(w, h); c = surf.getCanvas(); c.clear(skia.ColorTRANSPARENT); c.drawPicture(pic)
    img = Image.fromarray(surf.makeImageSnapshot().toarray(colorType=skia.kRGBA_8888_ColorType), 'RGBA')
    canvas.alpha_composite(img, (int(round(x)), int(round(y))))
canvas.convert('RGB').save(out)
