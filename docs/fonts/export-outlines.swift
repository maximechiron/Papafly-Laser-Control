import Foundation
import CoreText
import CoreGraphics

let codes = Array(32...126) + Array(160...255) + [338,339,376,8211,8212,8216,8217,8220,8221,8230,8364]
let arguments = Array(CommandLine.arguments.dropFirst())
let fredokaMode = arguments.first == "--fredoka"
let labels = fredokaMode ? ["light", "regular", "medium", "semibold", "bold"] : ["sans-serif", "serif", "monospace"]
let files = fredokaMode ? Array(arguments.dropFirst()) : Array(arguments.prefix(3))
let weight = !fredokaMode && arguments.count > 3 ? Int(arguments[3]) : nil
var fonts = [String: [String: Any]]()
for (label,file) in zip(labels,files) {
    guard let descriptors = CTFontManagerCreateFontDescriptorsFromURL(URL(fileURLWithPath:file) as CFURL) as? [CTFontDescriptor], let descriptor = descriptors.first else { fatalError("Police illisible: \(file)") }
    let weighted = weight.map { value in
        CTFontDescriptorCreateCopyWithVariation(descriptor, NSNumber(value: 2003265652), CGFloat(value))
    }
    let font = CTFontCreateWithFontDescriptor(weighted ?? descriptor, 1000, nil)
    var glyphs = [String: [Any]]()
    for code in codes {
        var character = UniChar(code)
        var glyph = CGGlyph()
        guard CTFontGetGlyphsForCharacters(font, &character, &glyph, 1),
              let scalar = UnicodeScalar(code) else { continue }
        var advance = CGSize.zero
        CTFontGetAdvancesForGlyphs(font, .horizontal, &glyph, &advance, 1)
        var path = [[Int]]()
        CTFontCreatePathForGlyph(font, glyph, nil)?.applyWithBlock { pointer in
            let element = pointer.pointee
            var command = [Int(element.type.rawValue)]
            for index in 0..<(element.type == .closeSubpath ? 0 : (element.type == .addCurveToPoint ? 3 : (element.type == .addQuadCurveToPoint ? 2 : 1))) {
                let p = element.points[index]
                command += [Int((p.x * 10).rounded()), Int((p.y * 10).rounded())]
            }
            path.append(command)
        }
        glyphs[String(scalar)] = [Int((advance.width * 10).rounded()), path]
    }
    if fredokaMode {
        // Pair adjustments from Core Text, in the same units as the outlines.
        let attributes = [NSAttributedString.Key(kCTFontAttributeName as String): font,
                          NSAttributedString.Key(kCTLigatureAttributeName as String): 0] as [NSAttributedString.Key: Any]
        let candidates = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789’.-".map(String.init)
        var kerning = [String: Int]()
        for first in candidates {
            for second in candidates {
                guard let a = glyphs[first]?.first as? Int, let b = glyphs[second]?.first as? Int else { continue }
                let line = CTLineCreateWithAttributedString(NSAttributedString(string: first + second, attributes: attributes))
                let adjusted = Int((CTLineGetTypographicBounds(line, nil, nil, nil) * 10).rounded()) - a - b
                if abs(adjusted) > 1 { kerning[first + second] = adjusted }
            }
        }
        fonts[label] = ["glyphs": glyphs, "kerning": kerning]
    } else {
        fonts[label] = glyphs
    }
}
let data = try JSONSerialization.data(withJSONObject:fonts,options:[.sortedKeys, .withoutEscapingSlashes])
FileHandle.standardOutput.write(data)
