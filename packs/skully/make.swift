// Builds the "skully" Jester puppet pack from source.png: cuts the character out with Vision, splits it into
// parts (body, chain, arms, head) that the app rotates around their joints, and fills the hoodie hidden behind
// each part so no holes show when it moves. Writes <part>.png + bot.json.
// Run: swift make.swift   (re-run after replacing source.png; part polygons are in source.png pixels, y down)
import AppKit
import CoreImage
import Vision

let dir = URL(fileURLWithPath: CommandLine.arguments[0]).deletingLastPathComponent().path
let OUT_H: CGFloat = 450   // canvas height in px; shown ~150pt tall, so sharp at 3x

typealias Poly = [(CGFloat, CGFloat)]
// Draw order = list order. pivot = the joint the part rotates around.
let parts: [(name: String, poly: Poly, pivot: (CGFloat, CGFloat))] = [
  ("chain", [(222, 655), (398, 648), (392, 722), (330, 748), (268, 735), (222, 695)], (310, 662)),
  ("armL", [(195, 705), (265, 718), (280, 850), (268, 965), (235, 1045), (135, 1045), (125, 900), (148, 790)], (232, 725)),
  ("armR", [(468, 688), (560, 655), (622, 755), (648, 830), (645, 965), (605, 1045), (515, 1050), (438, 1005), (436, 915), (470, 860), (452, 760)], (522, 705)),
  ("head", [(0, 0), (736, 0), (736, 520), (650, 585), (570, 640), (480, 662), (380, 652), (300, 668), (200, 665), (130, 668), (60, 650), (0, 620)], (300, 640)),
]
// Where hidden hoodie/pants get painted in behind the moving parts.
let fillPoly: Poly = [(215, 600), (505, 600), (515, 760), (520, 960), (600, 1000), (605, 1130), (165, 1130), (175, 1000), (215, 960), (210, 760)]

// 1. full-size cut-out as premultiplied RGBA floats, row 0 = top
guard let ns = NSImage(contentsOfFile: dir + "/source.png"), let src = ns.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
  fatalError("cannot read source.png")
}
let req = VNGenerateForegroundInstanceMaskRequest()
let handler = VNImageRequestHandler(cgImage: src)
try handler.perform([req])
guard let obs = req.results?.first else { fatalError("no foreground found") }
let pb = try obs.generateMaskedImage(ofInstances: obs.allInstances, from: handler, croppedToInstancesExtent: false)
let ciImg = CIImage(cvPixelBuffer: pb)
let cut = CIContext().createCGImage(ciImg, from: ciImg.extent)!
let W = cut.width, H = cut.height
let sRGB = CGColorSpace(name: CGColorSpace.sRGB)!

func rgba(_ draw: (CGContext) -> Void) -> [Float] {
  var px = [UInt8](repeating: 0, count: W * H * 4)
  px.withUnsafeMutableBytes { b in
    let c = CGContext(data: b.baseAddress, width: W, height: H, bitsPerComponent: 8, bytesPerRow: W * 4, space: sRGB,
                      bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    draw(c)
  }
  return px.map { Float($0) / 255 }
}
func mask(_ poly: Poly, soft: Bool = false) -> [Float] {   // 1 inside the polygon (antialiased), per pixel
  let small = CGContext(data: nil, width: W, height: H, bitsPerComponent: 8, bytesPerRow: 0, space: sRGB,
                        bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
  small.setFillColor(.white); small.move(to: CGPoint(x: poly[0].0, y: CGFloat(H) - poly[0].1))
  for p in poly.dropFirst() { small.addLine(to: CGPoint(x: p.0, y: CGFloat(H) - p.1)) }
  small.closePath(); small.fillPath()
  var img = small.makeImage()!
  if soft {   // feather the edge ~10 px
    let ci = CIImage(cgImage: img), ext = ci.extent
    img = CIContext().createCGImage(ci.clampedToExtent().applyingGaussianBlur(sigma: 6).cropped(to: ext), from: ext)!
  }
  let m = rgba { c in c.interpolationQuality = .high; c.draw(img, in: CGRect(x: 0, y: 0, width: W, height: H)) }
  return stride(from: 3, to: m.count, by: 4).map { m[$0] }
}
let base = rgba { $0.draw(cut, in: CGRect(x: 0, y: 0, width: W, height: H)) }

// Push-pull fill: every pixel gets the average colour of the nearest opaque pixels (alpha 1 everywhere).
func pushPull(_ img: [Float], _ w: Int, _ h: Int) -> [Float] {
  if w <= 2 && h <= 2 {
    var s: [Float] = [0, 0, 0, 0]
    for i in 0..<(w * h) { for k in 0..<4 { s[k] += img[i * 4 + k] } }
    let a = max(s[3], 1e-6)
    return (0..<(w * h)).flatMap { _ in [s[0] / a, s[1] / a, s[2] / a, 1] }
  }
  let w2 = (w + 1) / 2, h2 = (h + 1) / 2
  var down = [Float](repeating: 0, count: w2 * h2 * 4)
  for y in 0..<h { for x in 0..<w { for k in 0..<4 { down[((y / 2) * w2 + x / 2) * 4 + k] += img[(y * w + x) * 4 + k] / 4 } } }
  let coarse = pushPull(down, w2, h2)
  var out = img
  for y in 0..<h { for x in 0..<w {
    // bilinear sample of the coarse level (nearest would leave visible blocks)
    let fx = max(0, min(Float(w2 - 1), (Float(x) + 0.5) / 2 - 0.5)), fy = max(0, min(Float(h2 - 1), (Float(y) + 0.5) / 2 - 0.5))
    let x0 = Int(fx), y0 = Int(fy), x1 = min(x0 + 1, w2 - 1), y1 = min(y0 + 1, h2 - 1), tx = fx - Float(x0), ty = fy - Float(y0)
    let i = (y * w + x) * 4, a = img[i + 3]
    for k in 0..<4 {
      let c0 = coarse[(y0 * w2 + x0) * 4 + k] * (1 - tx) + coarse[(y0 * w2 + x1) * 4 + k] * tx
      let c1 = coarse[(y1 * w2 + x0) * 4 + k] * (1 - tx) + coarse[(y1 * w2 + x1) * 4 + k] * tx
      out[i + k] = img[i + k] + (1 - a) * (c0 * (1 - ty) + c1 * ty)
    }
  } }
  return out
}

func save(_ buf: [Float], _ name: String) -> CGRect? {   // crops to content, scales to canvas, returns frame in canvas px
  var minX = W, minY = H, maxX = -1, maxY = -1
  for y in 0..<H { for x in 0..<W where buf[(y * W + x) * 4 + 3] > 0.01 { minX = min(minX, x); maxX = max(maxX, x); minY = min(minY, y); maxY = max(maxY, y) } }
  guard maxX >= minX else { return nil }
  var px = buf.map { UInt8(max(0, min(255, ($0 * 255).rounded()))) }
  let full = px.withUnsafeMutableBytes { b in
    CGContext(data: b.baseAddress, width: W, height: H, bitsPerComponent: 8, bytesPerRow: W * 4, space: sRGB,
              bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!.makeImage()!
  }
  let crop = full.cropping(to: CGRect(x: minX, y: minY, width: maxX - minX + 1, height: maxY - minY + 1))!
  let f = OUT_H / CGFloat(H)
  let ow = max(1, Int((CGFloat(crop.width) * f).rounded())), oh = max(1, Int((CGFloat(crop.height) * f).rounded()))
  let c = CGContext(data: nil, width: ow, height: oh, bitsPerComponent: 8, bytesPerRow: 0, space: sRGB,
                    bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
  c.interpolationQuality = .high
  c.draw(crop, in: CGRect(x: 0, y: 0, width: ow, height: oh))
  try! NSBitmapImageRep(cgImage: c.makeImage()!).representation(using: .png, properties: [:])!
    .write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
  return CGRect(x: CGFloat(minX) * f, y: CGFloat(minY) * f, width: CGFloat(ow), height: CGFloat(oh))
}

// 2. parts: each keeps only its polygon; the body loses every part
let f = OUT_H / CGFloat(H)
var body = base
var entries: [[String: Any]] = []
for p in parts {
  let m = mask(p.poly)
  var part = base
  for i in 0..<(W * H) { for k in 0..<4 { part[i * 4 + k] *= m[i]; body[i * 4 + k] *= 1 - m[i] } }
  guard let r = save(part, p.name) else { print("part \(p.name) is empty"); continue }
  entries.append(["name": p.name, "png": p.name + ".png", "x": Double(r.minX), "y": Double(r.minY),
                  "pivot": [Double(p.pivot.0 * f), Double(p.pivot.1 * f)]])
}

// 3. paint the hidden areas behind the parts, a bit darker (they are in shadow)
// only inside the figure's own outline, so no straight polygon edges show
let filled = pushPull(body, W, H), fm = mask(fillPoly, soft: true)
for i in 0..<(W * H) {
  let a = body[i * 4 + 3], t = (1 - a) * fm[i] * base[i * 4 + 3]
  for k in 0..<3 { body[i * 4 + k] += t * filled[i * 4 + k] * 0.85 }
  body[i * 4 + 3] = a + t
}
guard let br = save(body, "body") else { fatalError("empty body") }
entries.insert(["name": "body", "png": "body.png", "x": Double(br.minX), "y": Double(br.minY),
                "pivot": [Double(br.midX), Double(br.maxY)]], at: 0)

let manifest: [String: Any] = ["name": "skully", "puppet": ["canvas": [Double(CGFloat(W) * f), Double(OUT_H)], "parts": entries],
                               "size": [130, 175], "scale": 1,
                               "sounds": ["done": "sounds/toll.wav", "waiting": "sounds/rattle.wav", "error": "sounds/thud.wav", "click": "sounds/clack.wav", "drag": "sounds/jingle.wav", "trick": "sounds/ooo.wav"], "accent": [217, 115, 46], "orb": [80, 160, 255], "eyes": [[39, 178], [117, 160]], "bats": true, "states": [String: Any]()]
try JSONSerialization.data(withJSONObject: manifest, options: [.prettyPrinted, .sortedKeys])
  .write(to: URL(fileURLWithPath: dir + "/bot.json"))
print("wrote \(entries.count) parts + bot.json to \(dir)")
