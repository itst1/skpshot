"""Keep only the drawing commands that can be seen: inside the screen and not under an opaque layer
drawn on top. Each layer is replayed into a recorder with a spatial index (R-tree), then replayed
into a second recorder clipped to the visible region, which keeps only the commands inside it.
Usage: crop_visible.py SRC_DIR DST_DIR LAYOUT_JSON
layout: {"viewport":[w,h], "layers":[[name,x,y],...] (paint order), "opaque":{name:[l,t,r,b] on screen}}"""
import sys, os, json, skia

src_dir, out_dir, layout_path = sys.argv[1:4]
layout = json.load(open(layout_path)); opaque = layout.get('opaque', {})
VW, VH = layout['viewport']
os.makedirs(out_dir, exist_ok=True)
kept = []; names = [l[0] for l in layout['layers']]
for k, (name, x, y) in enumerate(layout['layers']):
    pic = skia.Picture.MakeFromData(skia.Data.MakeFromFileName(os.path.join(src_dir, name + '.skp')))
    cull = pic.cullRect()
    region = skia.Region(skia.IRect.MakeLTRB(int(max(cull.left(), -x)), int(max(cull.top(), -y)),
                                             int(min(cull.right(), VW - x)), int(min(cull.bottom(), VH - y))))
    for above in names[k + 1:]:
        if above in opaque:
            l, t, r, b = opaque[above]
            region.op(skia.IRect.MakeLTRB(int(l - x), int(t - y), int(r - x), int(b - y)), skia.Region.kDifference_Op)
    if region.isEmpty():
        print(f'  {name}: off screen or fully covered -> dropped'); continue
    vis = skia.Rect.Make(region.getBounds())
    r1 = skia.PictureRecorder(); c1 = r1.beginRecording(cull, skia.RTreeFactory()())
    pic.playback(c1); indexed = r1.finishRecordingAsPicture()
    r2 = skia.PictureRecorder(); c2 = r2.beginRecording(vis)
    c2.clipRegion(region); indexed.playback(c2); cropped = r2.finishRecordingAsPicture()
    open(os.path.join(out_dir, name + '.skp'), 'wb').write(bytes(cropped.serialize()))
    print(f'  {name}: {pic.approximateOpCount()} -> {cropped.approximateOpCount()} commands')
    kept.append([name, x, y, vis.left(), vis.top()])
json.dump({'viewport': [VW, VH], 'layers': kept}, open(os.path.join(out_dir, 'layout.json'), 'w'))
