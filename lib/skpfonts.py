"""Parse the typeface section of a Chrome SKP (Skia picture) file."""
import struct

def packed(b, i):
    v = b[i]
    if v < 0xFD: return v, i + 1
    if v == 0xFE: return struct.unpack_from('<H', b, i + 1)[0], i + 3
    if v == 0xFF: return struct.unpack_from('<I', b, i + 1)[0], i + 5
    raise ValueError(f'bad packed at {i}')

def enc_packed(v):
    if v < 0xFD: return bytes([v])
    if v <= 0xFFFF: return b'\xfe' + struct.pack('<H', v)
    return b'\xff' + struct.pack('<I', v)

def parse(b):
    """returns (tpfc_offset, count, [typeface dicts], end_offset)"""
    t = b.find(b'cfpt', 0, 1 << 20)
    count = struct.unpack_from('<I', b, t + 4)[0]
    i = t + 8; faces = []
    for _ in range(count):
        start = i; desc = {}
        _style, i = packed(b, i)
        while True:
            tag, i = packed(b, i)
            if tag == 0xFF: break
            if tag in (0x01, 0x04, 0x06):
                n, i = packed(b, i); desc[tag] = bytes(b[i:i + n]).decode('utf-8', 'replace'); i += n
            elif 0x10 <= tag <= 0x13:
                desc[tag] = struct.unpack_from('<f', b, i)[0]; i += 4
            elif tag == 0xFB:
                n, i = packed(b, i); i += 4 * n
            elif tag == 0xF9:
                n, i = packed(b, i)
                for _ in range(n): _, i = packed(b, i); i += 4
            else:
                _, i = packed(b, i)
        desc_end = i
        n, i = packed(b, i)
        faces.append(dict(start=start, desc_end=desc_end, data_start=i, length=n,
                          family=desc.get(1), full=desc.get(4), ps=desc.get(6), weight=desc.get(0x10)))
        i += n
    return t, count, faces, i

def build_desc(family, full, ps, weight, width=5, slant=0):
    """Rebuild a Skia font descriptor from the 4 fields that differ between fonts.
    Fixed parts: width 100, no slant, not italic, CoreText factory ('ctxt')."""
    def s_(tag, v):
        e = v.encode(); return enc_packed(tag) + enc_packed(len(e)) + e
    f = lambda tag, x: enc_packed(tag) + struct.pack('<f', x)
    style = (int(weight) << 16) | (width << 8) | slant
    return (enc_packed(style) + s_(0x01, family) + s_(0x04, full) + s_(0x06, ps)
            + f(0x10, weight) + f(0x11, 100.0) + f(0x12, 0.0) + f(0x13, 0.0)
            + enc_packed(0xFC) + enc_packed(0x63747874) + enc_packed(0xFF))
