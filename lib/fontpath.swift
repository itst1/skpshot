// fontpath PS_NAME : prints the file of the font with exactly this PostScript name on this Mac,
// or nothing if this Mac does not have it.
import CoreText
import Foundation
let ps = CommandLine.arguments[1]
let f = CTFontCreateWithName(ps as CFString, 12, nil)
if (CTFontCopyPostScriptName(f) as String) == ps, let u = CTFontCopyAttribute(f, kCTFontURLAttribute) as? URL { print(u.path) }
