// Renders the 3D jester offline (SCNRenderer + Metal): one row per state, columns = moments in time.
// swiftc -O tools/jester3d-sheet/main.swift app/Jester.swift app/Jester3D.swift -o /tmp/j3d && /tmp/j3d out.png [states] [outfit]
import AppKit
import SceneKit
import Metal
let args = CommandLine.arguments
let out = args.count > 1 ? args[1] : "jester3d-sheet.png"
let allStates: [(String, String, [Double])] = [
  ("idle", "", [0.5, 1.5, 3.0, 4.0]), ("thinking", "", [0.5, 1.5, 3.2, 4.4]),
  ("working", "Bash", [0.4, 0.55, 0.7, 0.85]), ("working", "Edit", [0.5, 1.4, 2.6, 3.4]),
  ("working", "Read", [0.5, 1.2, 2.0, 2.8]), ("waiting", "", [0.1, 0.3, 0.55, 0.8]),
  ("done", "", [0.15, 0.45, 0.6, 0.75, 1.0, 1.5, 2.5, 4.0]), ("error", "", [0.1, 0.35, 0.6, 1.5]),
  ("remind", "", [0.3, 1.0, 2.0, 2.8]), ("sleep", "", [0.5, 2.0, 3.5, 5.0])]
let pick = args.count > 2 && !args[2].isEmpty ? args[2].split(separator: ",").compactMap { Int($0) } : []
let states = pick.isEmpty ? allStates : pick.map { allStates[$0] }
let outfit = args.count > 3 ? args[3] : "crimson"
let mouse = ProcessInfo.processInfo.environment["MOUSE"].map { s -> CGPoint in let p = s.split(separator: ",").map { CGFloat(Double($0)!) }; return CGPoint(x: p[0], y: p[1]) } ?? CGPoint(x: 140, y: 150)
let cell = CGSize(width: 170, height: 205), scale: CGFloat = 2, cols = 8
let W = Int(cell.width * CGFloat(cols) * scale), H = Int(cell.height * CGFloat(states.count) * scale)
let ctx = CGContext(data: nil, width: W, height: H, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpace(name: CGColorSpace.sRGB)!,
                    bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
ctx.setFillColor(CGColor(srgbRed: 0.07, green: 0.04, blue: 0.05, alpha: 1)); ctx.fill(CGRect(x: 0, y: 0, width: W, height: H))
let renderer = SCNRenderer(device: MTLCreateSystemDefaultDevice(), options: nil)
for (row, (st, tool, times)) in states.enumerated() {
  for (col, t) in times.enumerated() {
    let rig = JesterRig(); rig.zoom = 0.8; rig.outfit = outfit
    let stage = Jester3DScene()
    var clock = CACurrentMediaTime() + 5
    rig.request(state: st, tool: tool)
    rig.step(time: clock, windowDelta: .zero, mouseLocal: mouse, viewSize: cell)
    let end = clock + t
    while clock < end { clock += 1.0 / 120; rig.step(time: clock, windowDelta: .zero, mouseLocal: mouse, viewSize: cell) }
    stage.frame(viewSize: cell, zoom: rig.zoom); stage.update(rig)
    renderer.scene = stage.scene; renderer.pointOfView = stage.cameraNode
    let img = renderer.snapshot(atTime: 0, with: CGSize(width: cell.width * scale, height: cell.height * scale), antialiasingMode: .multisampling4X)
    let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil)!
    ctx.draw(cg, in: CGRect(x: CGFloat(col) * cell.width * scale, y: CGFloat(states.count - 1 - row) * cell.height * scale, width: cell.width * scale, height: cell.height * scale))
  }
}
try! NSBitmapImageRep(cgImage: ctx.makeImage()!).representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: out))
print("wrote \(out)")
