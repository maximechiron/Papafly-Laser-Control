import Foundation
import CoreText
import CoreGraphics

let codes = Array(32...126) + Array(160...255) + [338,339,376,8211,8212,8216,8217,8220,8221,8230,8364]
let labels = ["sans-serif", "serif", "monospace"]
var fonts = [String: [String: [Any]]]()
let arguments = Array(CommandLine.arguments.dropFirst())
let weight = arguments.count > 3 ? Int(arguments[3]) : nil
for (label,file) in zip(labels,arguments.prefix(3)) {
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
    fonts[label] = glyphs
}
let data = try JSONSerialization.data(withJSONObject:fonts,options:[.sortedKeys, .withoutEscapingSlashes])
FileHandle.standardOutput.write(data)
