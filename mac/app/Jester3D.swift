// Jester3D.swift: a high-poly SceneKit body for the same JesterRig. The rig still does all the choreography (poses, IK,
// hat-tail springs, particles); this file only maps each frame onto 3D nodes: lathed torso and cap, real eyeballs that
// follow the cursor, metal bells, glossy juggling balls, a frilled ruff, and a slight body yaw so the depth reads.
// Used when the active pack has "rig": "jester3d". Offline renders use Jester3DScene with SCNRenderer.
import AppKit
import SceneKit

// MARK: helpers
private func V(_ x: CGFloat, _ y: CGFloat, _ z: CGFloat = 0) -> SCNVector3 { SCNVector3(x, y, z) }
private func sub(_ a: SCNVector3, _ b: SCNVector3) -> SCNVector3 { V(a.x - b.x, a.y - b.y, a.z - b.z) }
private func vlen(_ a: SCNVector3) -> CGFloat { sqrt(a.x * a.x + a.y * a.y + a.z * a.z) }
private func lerp(_ a: CGFloat, _ b: CGFloat, _ t: CGFloat) -> CGFloat { a + (b - a) * t }

private func pbr(_ c: CGColor, rough: CGFloat = 0.55, metal: CGFloat = 0, coat: CGFloat = 0, double: Bool = false) -> SCNMaterial {
  let m = SCNMaterial()
  m.lightingModel = .physicallyBased
  m.diffuse.contents = NSColor(cgColor: c)
  m.roughness.contents = rough; m.metalness.contents = metal
  if coat > 0 { m.clearCoat.contents = coat; m.clearCoatRoughness.contents = 0.12 }
  m.isDoubleSided = double
  return m
}
private func flat(_ img: Any?, double: Bool = true) -> SCNMaterial {
  let m = SCNMaterial(); m.lightingModel = .constant; m.diffuse.contents = img; m.isDoubleSided = double
  m.writesToDepthBuffer = false; m.blendMode = .alpha
  return m
}
private func bake(_ rect: CGRect, scale R: CGFloat, _ draw: (CGContext) -> Void) -> CGImage? {
  let w = max(1, Int(ceil(rect.width * R))), h = max(1, Int(ceil(rect.height * R)))
  guard let c = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpace(name: CGColorSpace.sRGB)!,
                          bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
  c.scaleBy(x: R, y: R); c.translateBy(x: -rect.minX, y: -rect.minY); c.setLineJoin(.round); c.setLineCap(.round)
  draw(c); return c.makeImage()
}
private func bezier(_ cg: CGPath) -> NSBezierPath {
  let b = NSBezierPath()
  cg.applyWithBlock { e in
    let p = e.pointee.points
    switch e.pointee.type {
    case .moveToPoint: b.move(to: p[0])
    case .addLineToPoint: b.line(to: p[0])
    case .addQuadCurveToPoint:
      let c = b.currentPoint
      b.curve(to: p[1], controlPoint1: CGPoint(x: c.x + (p[0].x - c.x) * 2 / 3, y: c.y + (p[0].y - c.y) * 2 / 3),
              controlPoint2: CGPoint(x: p[1].x + (p[0].x - p[1].x) * 2 / 3, y: p[1].y + (p[0].y - p[1].y) * 2 / 3))
    case .addCurveToPoint: b.curve(to: p[2], controlPoint1: p[0], controlPoint2: p[1])
    case .closeSubpath: b.close()
    @unknown default: break
    }
  }
  b.flatness = 0.05
  return b
}
private func sphere(_ r: CGFloat, _ m: SCNMaterial, seg: Int = 64) -> SCNNode {
  let s = SCNSphere(radius: r); s.segmentCount = seg; s.materials = [m]; return SCNNode(geometry: s)
}
private func extrude(_ path: CGPath, depth: CGFloat, chamfer: CGFloat, _ m: SCNMaterial) -> SCNNode {
  let s = SCNShape(path: bezier(path), extrusionDepth: depth)
  s.chamferRadius = chamfer; s.chamferMode = .both; s.materials = [m]
  return SCNNode(geometry: s)
}

/// Surface of revolution about +y. profile: (radius, y) points, bottom to top. θ = 0 faces the camera (+z); depth squashes z.
private func lathe(_ prof: [CGPoint], seg: Int = 96, depth: CGFloat = 1, th0: CGFloat = 0, th1: CGFloat = 2 * .pi) -> SCNGeometry {
  var vs: [SCNVector3] = [], ns: [SCNVector3] = [], uv: [CGPoint] = [], idx: [Int32] = []
  let y0 = prof.first!.y, y1 = prof.last!.y
  for (i, p) in prof.enumerated() {
    let a = prof[max(0, i - 1)], b = prof[min(prof.count - 1, i + 1)]
    var nr = b.y - a.y, ny = -(b.x - a.x); let l = max(1e-6, hypot(nr, ny)); nr /= l; ny /= l
    for j in 0...seg {
      let th = th0 + (th1 - th0) * CGFloat(j) / CGFloat(seg)
      vs.append(V(p.x * sin(th), p.y, p.x * cos(th) * depth))
      let n = V(nr * sin(th), ny, nr * cos(th) / depth), nl = max(1e-6, vlen(n))
      ns.append(V(n.x / nl, n.y / nl, n.z / nl))
      uv.append(CGPoint(x: CGFloat(j) / CGFloat(seg), y: 1 - (p.y - y0) / max(1e-6, y1 - y0)))
    }
  }
  let row = Int32(seg + 1)
  for i in 0..<Int32(prof.count - 1) {
    for j in 0..<Int32(seg) {
      let a = i * row + j, b = a + 1, c = a + row, d = c + 1
      idx += [a, b, d, a, d, c]
    }
  }
  return SCNGeometry(sources: [SCNGeometrySource(vertices: vs), SCNGeometrySource(normals: ns), SCNGeometrySource(textureCoordinates: uv)],
                     elements: [SCNGeometryElement(indices: idx, primitiveType: .triangles)])
}

/// Tapered tube along a polyline (rebuilt every frame for the hat tails).
private func tube(_ pts: [SCNVector3], _ radii: [CGFloat], sides: Int = 18) -> SCNGeometry {
  var vs: [SCNVector3] = [], ns: [SCNVector3] = [], idx: [Int32] = []
  for (i, p) in pts.enumerated() {
    let a = pts[max(0, i - 1)], b = pts[min(pts.count - 1, i + 1)]
    let t = sub(b, a), tl = max(1e-6, vlen(t))
    let tan = V(t.x / tl, t.y / tl, t.z / tl)
    // normal in the picture plane, binormal toward the camera
    var n = V(-tan.y, tan.x, 0); let nl = max(1e-6, vlen(n)); n = V(n.x / nl, n.y / nl, 0)
    let bn = V(tan.y * n.z - tan.z * n.y, tan.z * n.x - tan.x * n.z, tan.x * n.y - tan.y * n.x)
    for k in 0...sides {
      let ph = 2 * CGFloat.pi * CGFloat(k) / CGFloat(sides), c = cos(ph), s = sin(ph)
      let d = V(n.x * c + bn.x * s, n.y * c + bn.y * s, n.z * c + bn.z * s)
      vs.append(V(p.x + d.x * radii[i], p.y + d.y * radii[i], p.z + d.z * radii[i])); ns.append(d)
    }
  }
  let row = Int32(sides + 1)
  for i in 0..<Int32(pts.count - 1) {
    for k in 0..<Int32(sides) {
      let a = i * row + k, b = a + 1, c = a + row, d = c + 1
      idx += [a, c, d, a, d, b]
    }
  }
  return SCNGeometry(sources: [SCNGeometrySource(vertices: vs), SCNGeometrySource(normals: ns)],
                     elements: [SCNGeometryElement(indices: idx, primitiveType: .triangles)])
}

/// Map a 2D rig transform (rotation, non-uniform or mirrored scale, translation) onto a node in the z = `z` plane.
private func apply(_ n: SCNNode, _ t: CGAffineTransform, z: CGFloat = 0, extraYaw: CGFloat = 0, extraPitch: CGFloat = 0) {
  let sy = hypot(t.c, t.d), det = t.a * t.d - t.b * t.c
  let sx = sy > 1e-6 ? det / sy : 0
  n.position = V(t.tx, t.ty, z)
  n.eulerAngles = V(extraPitch, extraYaw, atan2(-t.c, t.d))
  n.scale = V(sx, sy, max(abs(sx), abs(sy)))
}
private func show(_ n: SCNNode, _ alpha: CGFloat) {
  let vis = alpha > 0.02
  if n.isHidden == vis { n.isHidden = !vis }
  if vis, abs(n.opacity - min(1, alpha)) > 0.01 { n.opacity = min(1, alpha) }
}

/// Two cylinders plus three joint spheres; lengths follow the IK so nothing stretches.
private final class Limb3D {
  let node = SCNNode()
  private let seg: [SCNNode], segGeo: [SCNCylinder], joints: [SCNNode]
  init(width w: CGFloat, _ m: SCNMaterial) {
    segGeo = (0..<2).map { _ in let c = SCNCylinder(radius: w / 2, height: 1); c.radialSegmentCount = 36; c.materials = [m]; return c }
    seg = segGeo.map { SCNNode(geometry: $0) }
    joints = (0..<3).map { _ in sphere(w / 2, m, seg: 36) }
    (seg + joints).forEach { node.addChildNode($0) }
  }
  func set(_ a: SCNVector3, _ j: SCNVector3, _ b: SCNVector3) {
    for (k, (p, q)) in [(a, j), (j, b)].enumerated() {
      let d = sub(q, p), L = max(0.01, vlen(d))
      segGeo[k].height = L
      seg[k].position = V((p.x + q.x) / 2, (p.y + q.y) / 2, (p.z + q.z) / 2)
      // rotate +y onto d
      let ny = d.y / L, ax = V(d.z / L, 0, -d.x / L), al = vlen(ax)
      if al < 1e-5 { seg[k].orientation = ny > 0 ? SCNQuaternion(0, 0, 0, 1) : SCNQuaternion(1, 0, 0, 0) }
      else { let ang = acos(max(-1, min(1, ny))), s = sin(ang / 2); seg[k].orientation = SCNQuaternion(ax.x / al * s, 0, ax.z / al * s, cos(ang / 2)) }
    }
    joints[0].position = a; joints[1].position = j; joints[2].position = b
  }
}

// MARK: scene
final class Jester3DScene {
  let scene = SCNScene()
  let cameraNode = SCNNode()
  private let world = SCNNode(), body = SCNNode(), particleRoot = SCNNode()
  private var builtOutfit = "", builtAccent: CGColor?
  private var parts = SCNNode()
  // body parts
  private var legs: [Limb3D] = [], arms: [Limb3D] = [], shoes: [SCNNode] = [], sleeves: [SCNNode] = [], hands: [SCNNode] = []
  private var torso = SCNNode(), head = SCNNode(), eyes: [SCNNode] = [], pupils: [SCNNode] = [], decal = SCNNode()
  private var tails: [SCNNode] = [], tailBells: [SCNNode] = [], tailMats: [SCNMaterial] = []
  private var marotte = SCNNode(), orb = SCNNode(), swirl = SCNNode(), scroll = SCNNode(), scrollFace = SCNNode(), quill = SCNNode(), card = SCNNode()
  private var balls: [SCNNode] = [], dots: [SCNNode] = [], stars: [SCNNode] = [], alert = SCNNode(), sweat = SCNNode()
  private var shadow = SCNNode(), glow = SCNNode()
  private var pool: [SCNNode] = [], poolKey: [String] = [], texCache: [String: CGImage] = [:]
  private var decalCtx: CGContext?, lastFeatures: [Int] = [], scrollCtx: CGContext?, lastScroll: CGFloat = -1
  private let decalRect = CGRect(x: -17, y: -22, width: 34, height: 40), scrollRect = CGRect(x: -15, y: -11, width: 30, height: 22)
  private let texR: CGFloat = 8
  /// torso profile (radius, y) in torso space; also used to push arms in front of the belly
  private let torsoProfile: [CGPoint] = [P3(15.5, -5), P3(17.2, -1), P3(18.8, 6), P3(19.4, 13), P3(18.4, 21), P3(15.6, 27.5), P3(11.5, 32), P3(6, 34.6), P3(0.01, 35.4)]
  private let torsoDepth: CGFloat = 0.78

  init() {
    scene.background.contents = NSColor.clear
    let cam = SCNCamera(); cam.usesOrthographicProjection = true; cam.zNear = 1; cam.zFar = 2000
    cameraNode.camera = cam; cameraNode.position = V(0, 80, 600)
    scene.rootNode.addChildNode(cameraNode)
    // studio lighting: soft image-based fill, a warm key from the upper left, a cool rim from behind
    scene.lightingEnvironment.contents = Jester3DScene.studioEnvironment()
    scene.lightingEnvironment.intensity = 0.9
    let key = SCNNode(); key.light = SCNLight(); key.light!.type = .directional; key.light!.intensity = 1100
    key.light!.color = NSColor(srgbRed: 1, green: 0.95, blue: 0.88, alpha: 1); key.eulerAngles = V(-0.75, -0.55, 0)
    let rim = SCNNode(); rim.light = SCNLight(); rim.light!.type = .directional; rim.light!.intensity = 1300
    rim.eulerAngles = V(-0.35, 2.6, 0); rim.name = "rim"
    let fill = SCNNode(); fill.light = SCNLight(); fill.light!.type = .ambient; fill.light!.intensity = 220
    fill.light!.color = NSColor(srgbRed: 0.85, green: 0.85, blue: 1, alpha: 1)
    [key, rim, fill].forEach { scene.rootNode.addChildNode($0) }
    scene.rootNode.addChildNode(world)
    world.addChildNode(body); world.addChildNode(particleRoot)
  }

  static func studioEnvironment() -> CGImage? {
    bake(CGRect(x: 0, y: 0, width: 256, height: 128), scale: 1) { c in
      let g = CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB),
                         colors: [CGColor(srgbRed: 0.10, green: 0.07, blue: 0.09, alpha: 1), CGColor(srgbRed: 0.45, green: 0.40, blue: 0.42, alpha: 1),
                                  CGColor(srgbRed: 1, green: 0.96, blue: 0.92, alpha: 1)] as CFArray, locations: [0, 0.55, 1])!
      c.drawLinearGradient(g, start: .zero, end: CGPoint(x: 0, y: 128), options: [])
      // two soft-box highlights so metal and gloss have something to reflect
      c.setFillColor(CGColor(srgbRed: 1, green: 1, blue: 1, alpha: 1))
      c.fillEllipse(in: CGRect(x: 40, y: 88, width: 50, height: 22)); c.fillEllipse(in: CGRect(x: 170, y: 80, width: 34, height: 16))
    }
  }

  /// frame the rig exactly like the 2D renderer: feet at 10 + 12 * zoom points above the bottom, `zoom` points per unit
  func frame(viewSize s: CGSize, zoom: CGFloat) {
    cameraNode.camera!.orthographicScale = Double(s.height / zoom / 2)
    cameraNode.position = V(0, (s.height / 2 - (10 + 12 * zoom)) / zoom, 600)
  }

  // MARK: build (once per outfit)
  private func build(_ rig: JesterRig) {
    parts.removeFromParentNode(); parts = SCNNode(); body.addChildNode(parts)
    legs = []; arms = []; shoes = []; sleeves = []; hands = []; eyes = []; pupils = []; tails = []; tailBells = []; tailMats = []
    balls = []; dots = []; stars = []
    shadow.removeFromParentNode(); glow.removeFromParentNode()
    pool.forEach { $0.removeFromParentNode() }; pool = []; poolKey = []; texCache = [:]; lastFeatures = []; lastScroll = -1
    let pal = rig.pal
    let gold = pbr(pal.gold, rough: 0.22, metal: 1), skin = pbr(JPalette.mix(pal.skin, rgb3(235, 170, 150), 0.25), rough: 0.62), cream = pbr(pal.cream, rough: 0.7)
    func cloth(_ c: CGColor) -> SCNMaterial { let m = pbr(c, rough: 0.68); m.fresnelExponent = 1.5; return m }

    // ground shadow and glow
    let sh = SCNPlane(width: 60, height: 14)
    sh.materials = [flat(bake(CGRect(x: -30, y: -7, width: 60, height: 14), scale: 4) { c in
      let g = CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB), colors: [CGColor(gray: 0, alpha: 0.55), CGColor(gray: 0, alpha: 0)] as CFArray, locations: [0, 1])!
      c.scaleBy(x: 1, y: 7 / 30); c.drawRadialGradient(g, startCenter: .zero, startRadius: 0, endCenter: .zero, endRadius: 30, options: [])
    })]
    shadow = SCNNode(geometry: sh); shadow.renderingOrder = -10; world.addChildNode(shadow)
    let gl = SCNPlane(width: 190, height: 190), acc = builtAccent ?? pal.crimson
    gl.materials = [flat(bake(CGRect(x: -95, y: -95, width: 190, height: 190), scale: 1) { c in
      let g = CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB), colors: [acc.copy(alpha: 0.16)!, acc.copy(alpha: 0)!] as CFArray, locations: [0, 1])!
      c.drawRadialGradient(g, startCenter: .zero, startRadius: 0, endCenter: .zero, endRadius: 95, options: [])
    })]
    glow = SCNNode(geometry: gl); glow.renderingOrder = -20; world.addChildNode(glow)

    // hat tails (geometry rebuilt per frame) + tip bells
    for tl in rig.tails {
      let m = cloth(tl.color); tailMats.append(m)
      let n = SCNNode(); parts.addChildNode(n); tails.append(n)
      let b = sphere(4.2, gold); parts.addChildNode(b); tailBells.append(b)
    }
    // legs, shoes
    for col in [pal.amber, pal.crimson] {
      let l = Limb3D(width: 7.5, cloth(col)); parts.addChildNode(l.node); legs.append(l)
      let s = SCNNode(); let shoe = extrude(Jester3DScene.shoePath(), depth: 8, chamfer: 2.2, pbr(pal.crimsonDark, rough: 0.4, coat: 0.6, double: true))
      s.addChildNode(shoe); let toe = sphere(2.6, gold, seg: 32); toe.position = V(-16.5, 9, 0); s.addChildNode(toe)
      parts.addChildNode(s); shoes.append(s)
    }
    // torso: lathed tunic with a motley texture, gold belt, pointed hem with bells
    torso = SCNNode(); parts.addChildNode(torso)
    let tg = lathe(torsoProfile, seg: 120, depth: torsoDepth)
    let tm = cloth(pal.crimson); tm.diffuse.contents = motley(pal); tg.materials = [tm]
    torso.addChildNode(SCNNode(geometry: tg))
    let belt = SCNTorus(ringRadius: 19, pipeRadius: 1.6); belt.ringSegmentCount = 96; belt.pipeSegmentCount = 24; belt.materials = [gold]
    let bn = SCNNode(geometry: belt); bn.position = V(0, 6.4, 0); bn.scale = V(1, 1, torsoDepth); torso.addChildNode(bn)
    let buckle = SCNBox(width: 7, height: 6.5, length: 2, chamferRadius: 1.2); buckle.materials = [gold]
    let bk = SCNNode(geometry: buckle); bk.position = V(0, 6.4, 19 * torsoDepth + 1); torso.addChildNode(bk)
    let points = 12
    for k in 0..<points {
      let th = 2 * CGFloat.pi * CGFloat(k) / CGFloat(points), r: CGFloat = 15.2
      let cone = SCNCone(topRadius: 0, bottomRadius: 4.1, height: 7); cone.radialSegmentCount = 36
      cone.materials = [cloth(k % 2 == 0 ? pal.crimson : pal.amber)]
      let cn = SCNNode(geometry: cone); cn.position = V(r * sin(th), -7.8, r * cos(th) * torsoDepth); cn.eulerAngles = V(.pi, 0, 0)
      torso.addChildNode(cn)
      let b = sphere(2.2, gold, seg: 24); b.position = V(r * 1.03 * sin(th), -11.8, r * 1.03 * cos(th) * torsoDepth); torso.addChildNode(b)
    }
    // ruff: two rings of puffs
    for (row, (rx, y, r, m)) in [(CGFloat(14.5), CGFloat(33.2), CGFloat(4.6), pbr(pal.blush, rough: 0.8)), (12.5, 35.4, 4.4, pbr(pal.cream, rough: 0.8))].enumerated() {
      let n = 16
      for k in 0..<n {
        let th = 2 * CGFloat.pi * (CGFloat(k) + (row == 1 ? 0.5 : 0)) / CGFloat(n)
        let p = sphere(r, m, seg: 32); p.position = V(rx * sin(th), y, rx * cos(th) * 0.8); p.scale = V(1, 0.8, 1); torso.addChildNode(p)
      }
    }
    // arms, sleeves, hands
    for col in [pal.crimson, pal.amber] {
      let a = Limb3D(width: 6.5, cloth(col)); parts.addChildNode(a.node); arms.append(a)
      let s = sphere(6.2, cloth(col), seg: 40); parts.addChildNode(s); sleeves.append(s)
    }
    for _ in 0..<2 { let h = sphere(5, pbr(pal.cream, rough: 0.5, coat: 0.3), seg: 40); parts.addChildNode(h); hands.append(h) }

    // head: face sphere, nose, eyeballs, decal (brows, mouth, cheeks, shut eyes), two-tone cap, band, gems
    head = SCNNode(); parts.addChildNode(head)
    let face = sphere(17, skin, seg: 96); face.scale = V(1, 16 / 17, 0.95); head.addChildNode(face)
    let nose = sphere(2.8, pbr(pal.red, rough: 0.25, coat: 1), seg: 40); nose.position = V(0, -2.2, 16.4); head.addChildNode(nose)
    let white = pbr(rgb3(255, 255, 255), rough: 0.18, coat: 1), ink = pbr(pal.ink, rough: 0.1, coat: 1)
    for side in [CGFloat(-1), 1] {
      let e = SCNNode(); e.position = V(6.2 * side, 1.5, 12.6); head.addChildNode(e)
      e.addChildNode(sphere(4.3, white, seg: 48))
      let pu = SCNNode(); e.addChildNode(pu)
      let iris = sphere(2.9, ink, seg: 32); iris.position = V(0, 0, 2.3); iris.scale = V(1, 1, 0.6); pu.addChildNode(iris)
      let hl = sphere(0.75, flat(NSColor.white, double: false), seg: 16); hl.geometry!.firstMaterial!.writesToDepthBuffer = true
      hl.position = V(0.9, 1.0, 4.0); pu.addChildNode(hl)
      eyes.append(e); pupils.append(pu)
    }
    let dp = SCNPlane(width: decalRect.width, height: decalRect.height)
    dp.materials = [flat(nil)]; dp.firstMaterial!.readsFromDepthBuffer = true
    decal = SCNNode(geometry: dp); decal.position = V(decalRect.midX, decalRect.midY, 17.4); decal.renderingOrder = 50; head.addChildNode(decal)
    let capProf: [CGPoint] = [P3(18.9, 5.5), P3(18.8, 9), P3(17.4, 13.5), P3(14.2, 18), P3(9, 21.3), P3(3, 22.6), P3(0.01, 22.8)]
    for (k, col) in [pal.amber, pal.crimson].enumerated() {
      let g = lathe(capProf, seg: 64, depth: 0.98, th0: CGFloat(k) * .pi, th1: CGFloat(k + 1) * .pi); g.materials = [cloth(col)]
      head.addChildNode(SCNNode(geometry: g))
    }
    let band = SCNTorus(ringRadius: 18.6, pipeRadius: 2.7); band.ringSegmentCount = 96; band.pipeSegmentCount = 24
    band.materials = [pbr(pal.crimsonDark, rough: 0.45, coat: 0.4)]
    let bdn = SCNNode(geometry: band); bdn.position = V(0, 7.2, 0); bdn.scale = V(1, 1, 0.98); head.addChildNode(bdn)
    for gx in [CGFloat(-0.62), 0, 0.62] {
      let gem = SCNNode(geometry: SCNBox(width: 3.6, height: 3.6, length: 3.6, chamferRadius: 0.4)); gem.geometry!.materials = [gold]
      gem.position = V(21 * sin(gx), 7.2, 21 * cos(gx) * 0.98); gem.eulerAngles = V(0, gx, .pi / 4); head.addChildNode(gem)
    }

    // marotte: wooden stick, bell, mini head with a two-tail cap
    marotte = SCNNode(); parts.addChildNode(marotte)
    let stick = SCNCylinder(radius: 1.5, height: 46); stick.radialSegmentCount = 24; stick.materials = [pbr(pal.wood, rough: 0.6)]
    let sn = SCNNode(geometry: stick); sn.position = V(0, 23, 0); marotte.addChildNode(sn)
    marotte.addChildNode(sphere(2.6, gold, seg: 24))
    let mh = sphere(5.2, skin, seg: 40); mh.position = V(0, 51, 0); marotte.addChildNode(mh)
    for s in [CGFloat(-1), 1] {
      let c = SCNCone(topRadius: 0.3, bottomRadius: 2.6, height: 10); c.radialSegmentCount = 24; c.materials = [cloth(s < 0 ? pal.crimson : pal.amber)]
      let cn = SCNNode(geometry: c); cn.position = V(4.2 * s, 57, 0); cn.eulerAngles = V(0, 0, -0.9 * s); marotte.addChildNode(cn)
      let b = sphere(1.9, gold, seg: 20); b.position = V(8.2 * s, 61, 0); marotte.addChildNode(b)
    }
    for s in [CGFloat(-1), 1] { let e = sphere(0.8, ink, seg: 16); e.position = V(1.9 * s, 51.8, 4.8); marotte.addChildNode(e) }

    // props
    let orbM = pbr(pal.rose, rough: 0.05, coat: 1); orbM.transparency = 0.82; orbM.emission.contents = NSColor(cgColor: pal.rose)?.withAlphaComponent(1)
    orbM.emission.intensity = 0.35
    orb = sphere(8.5, orbM, seg: 64); parts.addChildNode(orb)
    let sw = SCNTorus(ringRadius: 5.4, pipeRadius: 0.45); sw.materials = [flat(NSColor(srgbRed: 1, green: 0.95, blue: 0.8, alpha: 0.8))]
    swirl = SCNNode(geometry: sw); swirl.renderingOrder = 40; parts.addChildNode(swirl)
    scroll = SCNNode(); parts.addChildNode(scroll)
    let sp = SCNPlane(width: scrollRect.width, height: scrollRect.height); sp.materials = [pbr(pal.cream, rough: 0.85, double: true)]
    scrollFace = SCNNode(geometry: sp); scroll.addChildNode(scrollFace)
    for ry in [scrollRect.maxY, scrollRect.minY] {
      let c = SCNCylinder(radius: 2.4, height: scrollRect.width + 5); c.materials = [pbr(pal.amberDark, rough: 0.5)]
      let cn = SCNNode(geometry: c); cn.position = V(0, ry, 0); cn.eulerAngles = V(0, 0, .pi / 2); scroll.addChildNode(cn)
    }
    let qp = CGMutablePath(); qp.move(to: P3(0, -4)); qp.addQuadCurve(to: P3(1, 24), control: P3(-9, 10)); qp.addQuadCurve(to: P3(0, -4), control: P3(8, 12)); qp.closeSubpath()
    quill = extrude(qp, depth: 0.8, chamfer: 0.35, pbr(pal.white, rough: 0.6, double: true)); parts.addChildNode(quill)
    let cardBox = SCNBox(width: 10, height: 14, length: 0.6, chamferRadius: 0.25)
    let front = pbr(pal.white, rough: 0.35, coat: 0.5)
    front.diffuse.contents = bake(CGRect(x: -5, y: -7, width: 10, height: 14), scale: texR) { rig.cardLocal($0, front: true) }
    let back = pbr(pal.crimson, rough: 0.35, coat: 0.5), edge = pbr(pal.white, rough: 0.5)
    cardBox.materials = [front, edge, back, edge, edge, edge]
    card = SCNNode(geometry: cardBox); parts.addChildNode(card)
    for col in [pal.crimson, pal.amber, pal.red] { let b = sphere(4.6, pbr(col, rough: 0.18, coat: 1), seg: 48); parts.addChildNode(b); balls.append(b) }
    let ap = CGMutablePath()
    ap.addRoundedRect(in: CGRect(x: -2.6, y: 0, width: 5.2, height: 13), cornerWidth: 2.6, cornerHeight: 2.6)
    ap.addEllipse(in: CGRect(x: -2.8, y: -7, width: 5.6, height: 5.6))
    let am = pbr(pal.red, rough: 0.3, coat: 1); am.emission.contents = NSColor(cgColor: pal.red); am.emission.intensity = 0.25
    alert = extrude(ap, depth: 3.5, chamfer: 1, am); parts.addChildNode(alert)
    for _ in 0..<3 { let d = sphere(4.5, pbr(pal.white, rough: 0.4, coat: 0.6), seg: 32); parts.addChildNode(d); dots.append(d) }
    let swm = pbr(pal.sweat, rough: 0.05, coat: 1); swm.transparency = 0.85
    sweat = sphere(3.2, swm, seg: 32); sweat.scale = V(1, 1.35, 1); parts.addChildNode(sweat)
    for _ in 0..<3 { let s = extrude(Jester3DScene.starPath(4.2), depth: 1.8, chamfer: 0.6, gold); parts.addChildNode(s); stars.append(s) }
  }

  static func shoePath() -> CGPath {
    let s = CGMutablePath()
    s.move(to: P3(6, 0)); s.addLine(to: P3(-8, 0))
    s.addQuadCurve(to: P3(-16, 8), control: P3(-15, 0)); s.addQuadCurve(to: P3(-10, 5.5), control: P3(-13, 4))
    s.addQuadCurve(to: P3(-3, 7), control: P3(-6, 7.5)); s.addLine(to: P3(5, 7)); s.addQuadCurve(to: P3(6, 0), control: P3(8, 3.5)); s.closeSubpath()
    return s
  }
  static func starPath(_ r: CGFloat) -> CGPath {
    let s = CGMutablePath()
    for k in 0..<10 {
      let a = CGFloat(k) * .pi / 5 + .pi / 2, rr = k % 2 == 0 ? r : r * 0.45
      let q = P3(cos(a) * rr, sin(a) * rr); k == 0 ? s.move(to: q) : s.addLine(to: q)
    }
    s.closeSubpath(); return s
  }
  /// tunic texture: harlequin diamonds of the two outfit colours, u = around (0 = front), v = height
  private func motley(_ pal: JPalette) -> CGImage? {
    let W: CGFloat = 1024, H: CGFloat = 384
    return bake(CGRect(x: 0, y: 0, width: W, height: H), scale: 1) { c in
      c.setFillColor(pal.crimson); c.fill(CGRect(x: 0, y: 0, width: W, height: H))
      c.setFillColor(pal.amber)
      let cols = 12, rows = 5, dw = W / CGFloat(cols), dh = H / CGFloat(rows - 1)
      for i in 0..<rows + 1 {
        for j in -1...cols {
          let cx = (CGFloat(j) + 0.5 + (i % 2 == 0 ? 0 : 0.5)) * dw, cy = CGFloat(i) * dh - dh * 0.25
          c.move(to: P3(cx, cy + dh / 2)); c.addLine(to: P3(cx + dw / 2, cy)); c.addLine(to: P3(cx, cy - dh / 2)); c.addLine(to: P3(cx - dw / 2, cy)); c.closePath()
        }
      }
      c.fillPath()
      // fine stitch lines
      c.setStrokeColor(CGColor(gray: 0, alpha: 0.18)); c.setLineWidth(2)
      for i in 0..<rows + 1 {
        for j in -1...cols {
          let cx = (CGFloat(j) + 0.5 + (i % 2 == 0 ? 0 : 0.5)) * dw, cy = CGFloat(i) * dh - dh * 0.25
          c.move(to: P3(cx, cy + dh / 2)); c.addLine(to: P3(cx + dw / 2, cy)); c.addLine(to: P3(cx, cy - dh / 2)); c.addLine(to: P3(cx - dw / 2, cy)); c.closePath()
        }
      }
      c.strokePath()
    }
  }

  // MARK: per-frame update
  private func torsoRadius(_ y: CGFloat) -> CGFloat {
    let p = torsoProfile
    if y <= p[0].y { return p[0].x }
    for i in 1..<p.count where y <= p[i].y { return lerp(p[i - 1].x, p[i].x, (y - p[i - 1].y) / (p[i].y - p[i - 1].y)) }
    return 0
  }
  /// how far in front of the belly a point (world) must sit so arms and held props never sink into the torso
  private func frontZ(_ w: CGPoint, _ Tt: CGAffineTransform, pad: CGFloat) -> CGFloat {
    let l = w.applying(Tt.inverted()), r = torsoRadius(l.y) + pad
    guard l.y > -14, l.y < 38, abs(l.x) < r else { return 0 }
    return torsoDepth * sqrt(r * r - l.x * l.x)
  }

  func update(_ rig: JesterRig, accent: CGColor? = nil) {
    if builtOutfit != rig.outfit || builtAccent != (accent ?? rig.accent) {
      builtOutfit = rig.outfit; builtAccent = accent ?? rig.accent; build(rig)
      if let rim = scene.rootNode.childNode(withName: "rim", recursively: false) { rim.light!.color = NSColor(cgColor: builtAccent!) ?? .white }
    }
    SCNTransaction.begin(); SCNTransaction.disableActions = true
    let f = rig.frame(), p = rig.pose, Tt = rig.Tt, t = CGFloat(rig.now)
    // a little yaw toward the cursor and with the sway sells the depth
    body.eulerAngles = V(0, 0.32 * p.look.x * p.followMouse + 0.08 * sin(t * 0.7), 0)
    let sq = f.squash; body.scale = V(sq.a, sq.d, sq.a)
    glow.position = V(rig.glowCenter.x, rig.glowCenter.y, -60); glow.opacity = rig.glowAlpha
    shadow.position = V(f.shadow.xf.tx, 0.3, 0); shadow.eulerAngles = V(-.pi / 2, 0, 0)
    shadow.scale = V(f.shadow.xf.a, 2.2, 1); shadow.opacity = f.shadow.alpha * 2.2

    // tails
    for (i, tl) in rig.tails.enumerated() where tl.ready {
      let c = CGPoint(x: tl.mid.x * 2 - (tl.base.x + tl.tip.x) / 2, y: tl.mid.y * 2 - (tl.base.y + tl.tip.y) / 2)
      let n = 26, zt: CGFloat = i == 1 ? -7 : 2
      var pts: [SCNVector3] = [], rr: [CGFloat] = []
      for k in 0...n {
        let s = CGFloat(k) / CGFloat(n), u = 1 - s
        let w0: CGFloat = u * u, w1: CGFloat = 2 * u * s, w2: CGFloat = s * s
        let x: CGFloat = w0 * tl.base.x + w1 * c.x + w2 * tl.tip.x
        let y: CGFloat = w0 * tl.base.y + w1 * c.y + w2 * tl.tip.y
        pts.append(V(x, y, zt * s)); rr.append(lerp(5.2, 1.3, s))
      }
      let g = tube(pts, rr); g.materials = [tailMats[i]]; tails[i].geometry = g
      apply(tailBells[i], f.tailBells[i], z: zt)
    }
    // legs and shoes
    for i in 0..<2 {
      let l = f.legs[i]; legs[i].set(V(l.a.x, l.a.y), V(l.j.x, l.j.y), V(l.b.x, l.b.y))
      apply(shoes[i], f.shoes[i], z: 0)
    }
    apply(torso, Tt)
    // arms: shoulder in the body, elbow and hand pushed in front of the belly when they cross it
    var handZ: [CGFloat] = [0, 0]
    for i in 0..<2 {
      let a = f.arms[i]
      let zj = frontZ(a.j, Tt, pad: 5), zb = frontZ(a.b, Tt, pad: 6)
      arms[i].set(V(a.a.x, a.a.y, 0), V(a.j.x, a.j.y, zj), V(a.b.x, a.b.y, zb))
      sleeves[i].position = V(a.a.x, a.a.y, 0)
      hands[i].position = V(a.b.x, a.b.y, zb); handZ[i] = zb
    }
    // head: placed by the rig, then turned a touch toward where the eyes look
    apply(head, rig.Th, z: 0, extraYaw: 0.3 * p.look.x * p.followMouse, extraPitch: -0.18 * p.look.y * p.followMouse)
    let openEyes = p.dizzy <= 0.5 && p.happy <= 0.5 && p.eyeOpen >= 0.15
    for (k, e) in eyes.enumerated() {
      e.isHidden = !openEyes
      e.scale = V(1, max(0.1, p.eyeOpen), 1)
      pupils[k].position = V(p.look.x * 1.6, p.look.y * 1.8, 0)
    }
    let fk = rig.featuresKey + [openEyes ? 1 : 0]
    if fk != lastFeatures {
      lastFeatures = fk
      redraw(&decalCtx, decalRect) { c in
        c.setFillColor(CGColor(srgbRed: 232 / 255, green: 130 / 255, blue: 140 / 255, alpha: 0.45))
        c.fillEllipse(in: CGRect(x: -14.5, y: -8, width: 8, height: 5.5)); c.fillEllipse(in: CGRect(x: 6.5, y: -8, width: 8, height: 5.5))
        rig.featuresLocal(c, skipOpenEyes: openEyes)
      }
      decal.geometry!.firstMaterial!.diffuse.contents = decalCtx?.makeImage()
    }
    // held things
    let rot = atan2(Tt.b, Tt.a)
    apply(marotte, f.marotte.xf, z: handZ[1]); show(marotte, f.marotte.alpha)
    apply(orb, f.orb.xf, z: handZ[0] + 4); show(orb, f.orb.alpha)
    apply(swirl, f.swirl.xf, z: handZ[0] + 4); swirl.eulerAngles.x = 1.2; show(swirl, f.orb.alpha * 0.8)
    apply(scroll, f.scroll.xf, z: torsoDepth * 21); show(scroll, f.scroll.alpha)
    let wp = (p.writeProgress * 20).rounded() / 20
    if f.scroll.alpha > 0.02 && wp != lastScroll {
      lastScroll = wp
      redraw(&scrollCtx, scrollRect) { rig.scrollLocal($0, wp) }
      let m = scrollFace.geometry!.firstMaterial!; m.diffuse.contents = scrollCtx?.makeImage()
    }
    apply(quill, f.quill.xf, z: handZ[1] + 2); show(quill, f.quill.alpha)
    card.position = V(f.card.xf.tx, f.card.xf.ty, handZ[0] + 3); card.eulerAngles = V(0, p.cardFlip, rot + 0.2); show(card, f.card.alpha)
    for i in 0..<3 {
      apply(balls[i], f.balls[i].xf, z: 22 + CGFloat(i) * 2); show(balls[i], f.balls[i].alpha)
      apply(dots[i], f.dots[i].xf, z: 10); show(dots[i], f.dots[i].alpha)
      apply(stars[i], f.stars[i].xf, z: 8); stars[i].eulerAngles.y = t * 2 + CGFloat(i); show(stars[i], f.stars[i].alpha)
    }
    apply(alert, f.alert.xf, z: 6); alert.eulerAngles.y = 0.4 * sin(t * 3); show(alert, f.alert.alpha)
    apply(sweat, f.sweat.xf, z: 18); sweat.scale = V(1, 1.35, 1); show(sweat, f.sweat.alpha)

    // particles: pooled textured cards (confetti are real tumbling flakes)
    let ps = rig.particles
    while pool.count < ps.count { let n = SCNNode(geometry: SCNPlane(width: 1, height: 1)); particleRoot.addChildNode(n); pool.append(n); poolKey.append("") }
    for (i, q) in ps.enumerated() {
      let n = pool[i], (it, front) = rig.particleItem(q)
      let key = "\(q.kind)|\(q.color.hashValue)|\(front)"
      if poolKey[i] != key {
        poolKey[i] = key
        let plane = n.geometry as! SCNPlane
        if q.kind == .confetti {
          plane.width = 1; plane.height = 0.6; plane.materials = [pbr(q.color, rough: 0.4, double: true)]; n.pivot = SCNMatrix4Identity
        } else {
          let rect: CGRect = {
            switch q.kind {
            case .sparkle: return CGRect(x: -7, y: -7, width: 14, height: 14)
            case .puff: return CGRect(x: -8, y: -8, width: 16, height: 16)
            case .ink: return CGRect(x: -3, y: -3, width: 6, height: 6)
            case .card: return CGRect(x: -7, y: -9, width: 14, height: 18)
            default: return CGRect(x: -3, y: -5, width: 18, height: 20)
            }
          }()
          if texCache[key] == nil { texCache[key] = bake(rect, scale: texR) { rig.particleLocal($0, q.kind, q.color, front: front) } }
          plane.width = rect.width; plane.height = rect.height; plane.materials = [flat(texCache[key])]
          n.pivot = SCNMatrix4MakeTranslation(-rect.midX, -rect.midY, 0)
        }
      }
      apply(n, it.xf, z: 26)
      if q.kind == .confetti { n.eulerAngles.x = q.age * 6 + q.rot }
      show(n, it.alpha)
    }
    for i in ps.count..<pool.count where !pool[i].isHidden { pool[i].isHidden = true }
    SCNTransaction.commit()
  }

  private func redraw(_ ctx: inout CGContext?, _ rect: CGRect, _ draw: (CGContext) -> Void) {
    if ctx == nil {
      ctx = CGContext(data: nil, width: Int(ceil(rect.width * texR)), height: Int(ceil(rect.height * texR)), bitsPerComponent: 8, bytesPerRow: 0,
                      space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
      ctx?.scaleBy(x: texR, y: texR); ctx?.translateBy(x: -rect.minX, y: -rect.minY); ctx?.setLineJoin(.round); ctx?.setLineCap(.round)
    }
    guard let c = ctx else { return }
    c.clear(rect); draw(c)
  }
}

private func P3(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x: x, y: y) }
private func rgb3(_ r: CGFloat, _ g: CGFloat, _ b: CGFloat) -> CGColor { CGColor(srgbRed: r / 255, green: g / 255, blue: b / 255, alpha: 1) }

// MARK: view
/// Transparent SceneKit view laid over BotView; it never takes the mouse, so drag/click/right-click still reach BotView.
final class Jester3DView: SCNView {
  let stage = Jester3DScene()
  override init(frame: NSRect) {
    super.init(frame: frame, options: [SCNView.Option.preferredRenderingAPI.rawValue: NSNumber(value: SCNRenderingAPI.metal.rawValue)])
    scene = stage.scene; pointOfView = stage.cameraNode
    backgroundColor = .clear; wantsLayer = true; layer?.isOpaque = false
    antialiasingMode = .multisampling4X
    allowsCameraControl = false; autoenablesDefaultLighting = false
    rendersContinuously = false
  }
  required init?(coder: NSCoder) { fatalError() }
  override func hitTest(_ point: NSPoint) -> NSView? { nil }
  func render(_ rig: JesterRig, accent: CGColor? = nil) {
    stage.frame(viewSize: bounds.size, zoom: rig.zoom)
    stage.update(rig, accent: accent)
  }
}
