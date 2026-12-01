// Studio.swift: "Jester Studio", the settings dashboard. Pick a character (live previews of every bot pack), an outfit,
// size and behaviour; every change is written to ~/.config/jester/config.json and applied to the mascot at once.
import AppKit
import SwiftUI

// MARK: live preview of any pack (2D rig, 3D rig or sprite frames)
final class PreviewStage: NSView {
  private(set) var packName = ""
  private var outfit = "", state = "idle", tool = ""
  private var pack: Pack?
  private var rig: JesterRig?
  private var layers: JesterLayers?, layersKey = ""
  private var v3d: Jester3DView?
  private var timer: Timer?
  private var frameIdx = 0, lastFrame = 0.0
  var fps = 30.0

  override var isFlipped: Bool { false }
  override init(frame: NSRect) { super.init(frame: frame); wantsLayer = true; layer?.masksToBounds = true }
  required init?(coder: NSCoder) { fatalError() }

  func configure(pack name: String, outfit o: String, state s: String, tool t: String = "") {
    if name != packName {
      packName = name
      pack = Pack.locate(name).flatMap { Pack.load($0) }
      rig = nil; layers?.root.removeFromSuperlayer(); layers = nil; layersKey = ""; v3d?.removeFromSuperview(); v3d = nil
      if pack?.rig != nil { rig = JesterRig(); rig?.trickRate = 2 }
    }
    if o != outfit { outfit = o; if let r = rig, r.outfit != o { r.outfit = o } }
    if s != state || t != tool { state = s; tool = t; frameIdx = 0 }
    needsDisplay = true
  }
  override func viewDidMoveToWindow() {
    super.viewDidMoveToWindow()
    timer?.invalidate(); timer = nil
    guard window != nil else { return }
    timer = Timer.scheduledTimer(withTimeInterval: 1 / fps, repeats: true) { [weak self] _ in self?.tick() }
    RunLoop.main.add(timer!, forMode: .common)
  }
  private var zoom: CGFloat {
    guard let p = pack else { return 1 }
    return min(bounds.width / (p.size.width + 10), bounds.height / (p.size.height + 20))
  }
  private func tick() {
    guard let p = pack, bounds.width > 4 else { return }
    let now = CACurrentMediaTime()
    guard let r = rig else {
      if now - lastFrame >= 1 / max(1, p.fps) { lastFrame = now; frameIdx += 1; needsDisplay = true }
      else { needsDisplay = true }   // bob
      return
    }
    r.zoom = zoom
    r.request(state: state, tool: tool)
    var mouse: CGPoint?
    if let w = window { let m = convert(w.convertPoint(fromScreen: NSEvent.mouseLocation), from: nil); mouse = m }
    r.step(time: now, windowDelta: .zero, mouseLocal: mouse, viewSize: bounds.size)
    if p.rig == "jester3d" {
      if v3d == nil { let v = Jester3DView(frame: bounds); v.autoresizingMask = [.width, .height]; addSubview(v); v3d = v }
      v3d!.render(r)
    } else {
      let scale = window?.backingScaleFactor ?? 2
      let key = "\(r.zoom)|\(scale)|\(bounds.size)|\(r.outfit)"
      if key != layersKey {
        layers?.root.removeFromSuperlayer()
        let L = JesterLayers(); L.build(r, size: bounds.size, backing: scale); layer?.addSublayer(L.root); layers = L; layersKey = key
      }
      layers?.update(r)
    }
  }
  override func draw(_ dirty: NSRect) {
    guard let p = pack, p.rig == nil, let ctx = NSGraphicsContext.current?.cgContext else { return }
    let frames = p.anim(state); guard !frames.isEmpty else { return }
    let img = frames[frameIdx % frames.count]
    let s = max(1, floor(min(bounds.width / CGFloat(img.width), (bounds.height - 16) / CGFloat(img.height))))
    let w = CGFloat(img.width) * s, h = CGFloat(img.height) * s
    let bob = p.bob * s / 4 * CGFloat(sin(CACurrentMediaTime() * 2.4))
    ctx.interpolationQuality = .none
    ctx.setFillColor(NSColor.black.withAlphaComponent(0.25).cgColor)
    ctx.fillEllipse(in: CGRect(x: bounds.midX - w * 0.3, y: 6, width: w * 0.6, height: 6))
    ctx.draw(img, in: CGRect(x: (bounds.width - w) / 2, y: 10 + max(0, bob), width: w, height: h))
  }
}

private struct Stage: NSViewRepresentable {
  var pack: String, outfit: String, state: String, tool: String = "", fps = 30.0
  func makeNSView(context: Context) -> PreviewStage { let v = PreviewStage(frame: .zero); v.fps = fps; return v }
  func updateNSView(_ v: PreviewStage, context: Context) { v.configure(pack: pack, outfit: outfit, state: state, tool: tool) }
}

// MARK: model
final class StudioModel: ObservableObject {
  struct Bot: Identifiable { let id: String; let title: String; let blurb: String; let rig: Bool }
  @Published var bots: [Bot] = []
  @Published var bot = "jester" { didSet { save("bot", bot) } }
  @Published var outfit = "crimson" { didSet { save("outfit", outfit) } }
  @Published var size = 1.0 { didSet { save("size", (size * 100).rounded() / 100) } }
  @Published var tricks = 1.0 { didSet { save("tricks", tricks) } }
  @Published var sfx = "on" { didSet { save("sfx", sfx) } }
  @Published var volume = 0.35 { didSet { save("sfx_volume", (volume * 100).rounded() / 100) } }
  @Published var babble = true { didSet { save("babble", babble) } }
  @Published var voice = "away" { didSet { save("voice", voice) } }
  @Published var preview = "idle"
  private var loading = false
  var onChange: (() -> Void)?

  init() { reload() }
  func reload() {
    loading = true; defer { loading = false }
    var names = Set(((try? fm.contentsOfDirectory(atPath: USER_BOTS)) ?? []).filter { fm.fileExists(atPath: USER_BOTS + "/" + $0 + "/bot.json") })
    if let res = Bundle.main.resourcePath { names.formUnion(((try? fm.contentsOfDirectory(atPath: res + "/bots")) ?? []).filter { !$0.hasPrefix(".") }) }
    let order = ["jester3d", "jester", "pixel", "cat", "ghost"]
    bots = names.sorted { (order.firstIndex(of: $0) ?? 99, $0) < (order.firstIndex(of: $1) ?? 99, $1) }.compactMap { n in
      guard let dir = Pack.locate(n), let m = readJSON(dir + "/bot.json") else { return nil }
      return Bot(id: n, title: m["title"] as? String ?? n.capitalized, blurb: m["blurb"] as? String ?? "Custom bot pack", rig: m["rig"] != nil)
    }
    let c = readJSON(CONFIG_DIR + "/config.json") ?? [:]
    bot = c["bot"] as? String ?? "jester"; outfit = c["outfit"] as? String ?? "crimson"
    size = c["size"] as? Double ?? 1; tricks = c["tricks"] as? Double ?? 1
    sfx = c["sfx"] as? String ?? "on"; volume = c["sfx_volume"] as? Double ?? 0.35
    babble = c["babble"] as? Bool ?? true; voice = c["voice"] as? String ?? "away"
  }
  private func save(_ key: String, _ value: Any) {
    guard !loading else { return }
    try? fm.createDirectory(atPath: CONFIG_DIR, withIntermediateDirectories: true)
    var c = readJSON(CONFIG_DIR + "/config.json") ?? [:]; c[key] = value; writeJSON(CONFIG_DIR + "/config.json", c)
    onChange?()
  }
  var current: Bot? { bots.first { $0.id == bot } }
  var accent: Color {
    if current?.rig == true { return Color(cgColor: JPalette.outfit(outfit).crimson) }
    let a = (Pack.locate(bot).flatMap { readJSON($0 + "/bot.json")?["accent"] as? [Double] }) ?? [230, 57, 70]
    return Color(.sRGB, red: a[0] / 255, green: a[1] / 255, blue: a[2] / 255)
  }
}

// MARK: views
private let ink = Color(.sRGB, red: 0.07, green: 0.05, blue: 0.07)
private let panelBG = Color(.sRGB, red: 0.11, green: 0.09, blue: 0.11)
private let line = Color.white.opacity(0.08)

private struct SectionTitle: View {
  let text: String, hint: String
  var body: some View {
    HStack(alignment: .firstTextBaseline) {
      Text(text.uppercased()).font(.system(size: 11, weight: .bold)).tracking(1.4).foregroundColor(.white.opacity(0.55))
      Spacer()
      Text(hint).font(.system(size: 11)).foregroundColor(.white.opacity(0.35))
    }
  }
}

/// hover flag for a card (@State is a compiler-plugin macro the command-line tools can't load)
private final class Hover: ObservableObject { @Published var on = false }

private struct BotCard: View {
  let bot: StudioModel.Bot, selected: Bool, outfit: String, accent: Color, pick: () -> Void
  @StateObject private var h = Hover()
  private var hover: Bool { h.on }
  var body: some View {
    Button(action: pick) {
      VStack(spacing: 6) {
        Stage(pack: bot.id, outfit: outfit, state: hover ? "done" : "idle", fps: 30)
          .frame(height: 118)
          .background(RoundedRectangle(cornerRadius: 12).fill(RadialGradient(colors: [accent.opacity(selected ? 0.35 : 0.12), .clear], center: .center, startRadius: 2, endRadius: 80)))
        Text(bot.title).font(.system(size: 13, weight: .semibold)).foregroundColor(.white)
        Text(bot.blurb).font(.system(size: 10.5)).foregroundColor(.white.opacity(0.5)).lineLimit(2).multilineTextAlignment(.center).frame(height: 28, alignment: .top)
      }
      .padding(10)
      .background(RoundedRectangle(cornerRadius: 16).fill(Color.white.opacity(hover ? 0.07 : 0.04)))
      .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(selected ? accent : line, lineWidth: selected ? 2 : 1))
      .overlay(alignment: .topTrailing) {
        if selected { Image(systemName: "checkmark.circle.fill").font(.system(size: 16)).foregroundColor(accent).padding(8) }
      }
      .scaleEffect(hover ? 1.02 : 1).animation(.spring(response: 0.3, dampingFraction: 0.7), value: hover)
    }
    .buttonStyle(.plain).onHover { h.on = $0 }
  }
}

private struct OutfitChip: View {
  let id: String, name: String, vibe: String, selected: Bool, pick: () -> Void
  var body: some View {
    let p = JPalette.outfit(id)
    Button(action: pick) {
      HStack(spacing: 10) {
        ZStack {
          Circle().trim(from: 0.5, to: 1).fill(Color(cgColor: p.crimson)).rotationEffect(.degrees(90))
          Circle().trim(from: 0, to: 0.5).fill(Color(cgColor: p.amber)).rotationEffect(.degrees(90))
          Circle().fill(Color(cgColor: p.gold)).frame(width: 8, height: 8).offset(y: -13)
        }.frame(width: 26, height: 26).overlay(Circle().strokeBorder(Color.black.opacity(0.4), lineWidth: 1))
        VStack(alignment: .leading, spacing: 1) {
          Text(name).font(.system(size: 12, weight: .semibold)).foregroundColor(.white)
          Text(vibe).font(.system(size: 10)).foregroundColor(.white.opacity(0.45)).lineLimit(1)
        }
        Spacer(minLength: 0)
      }
      .padding(.horizontal, 10).padding(.vertical, 8)
      .background(RoundedRectangle(cornerRadius: 12).fill(Color.white.opacity(selected ? 0.09 : 0.035)))
      .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(selected ? Color(cgColor: p.crimson) : line, lineWidth: selected ? 2 : 1))
    }.buttonStyle(.plain)
  }
}

private struct Pill: View {
  let options: [(String, String)]; @Binding var value: String; let accent: Color
  var body: some View {
    HStack(spacing: 4) {
      ForEach(options, id: \.0) { o in
        Button { value = o.0 } label: {
          Text(o.1).font(.system(size: 11.5, weight: .semibold)).foregroundColor(value == o.0 ? .black : .white.opacity(0.75))
            .padding(.horizontal, 12).padding(.vertical, 6).frame(maxWidth: .infinity)
            .background(Capsule().fill(value == o.0 ? accent : Color.clear))
        }.buttonStyle(.plain)
      }
    }.padding(3).background(Capsule().fill(Color.white.opacity(0.06)))
  }
}

private struct Row<C: View>: View {
  let title: String, detail: String; @ViewBuilder let control: C
  var body: some View {
    HStack(spacing: 16) {
      VStack(alignment: .leading, spacing: 2) {
        Text(title).font(.system(size: 13, weight: .medium)).foregroundColor(.white)
        Text(detail).font(.system(size: 11)).foregroundColor(.white.opacity(0.45))
      }
      Spacer(minLength: 8)
      control.frame(width: 250)
    }.padding(.vertical, 6)
  }
}

struct StudioView: View {
  @ObservedObject var m: StudioModel
  private let states: [(String, String, String)] = [("idle", "Idle", "face.smiling"), ("thinking", "Thinking", "brain"),
    ("working", "Working", "hammer"), ("waiting", "Needs OK", "hand.raised"), ("done", "Done", "party.popper"),
    ("error", "Error", "exclamationmark.triangle"), ("sleep", "Asleep", "moon.zzz")]

  var body: some View {
    HStack(spacing: 0) {
      // stage
      VStack(spacing: 14) {
        HStack {
          VStack(alignment: .leading, spacing: 2) {
            Text("Jester Studio").font(.system(size: 20, weight: .bold, design: .rounded)).foregroundColor(.white)
            Text("Changes apply to your mascot instantly").font(.system(size: 11)).foregroundColor(.white.opacity(0.45))
          }
          Spacer()
        }
        ZStack {
          RoundedRectangle(cornerRadius: 22).fill(LinearGradient(colors: [m.accent.opacity(0.28), ink], startPoint: .top, endPoint: .bottom))
          RoundedRectangle(cornerRadius: 22).fill(RadialGradient(colors: [m.accent.opacity(0.35), .clear], center: UnitPoint(x: 0.5, y: 0.62), startRadius: 4, endRadius: 190))
          Ellipse().fill(Color.black.opacity(0.35)).frame(width: 180, height: 24).blur(radius: 8).offset(y: 168)
          Stage(pack: m.bot, outfit: m.outfit, state: m.preview, tool: m.preview == "working" ? "Bash" : "", fps: 60)
            .padding(.horizontal, 20).padding(.top, 18).padding(.bottom, 12)
          VStack {
            Spacer()
            Text(m.current?.title ?? m.bot).font(.system(size: 12, weight: .semibold)).foregroundColor(.white.opacity(0.8))
              .padding(.horizontal, 10).padding(.vertical, 4).background(Capsule().fill(Color.black.opacity(0.35))).padding(10)
          }
        }
        .overlay(RoundedRectangle(cornerRadius: 22).strokeBorder(line))
        .frame(height: 410)
        Text("PREVIEW A MOMENT").font(.system(size: 10, weight: .bold)).tracking(1.2).foregroundColor(.white.opacity(0.4)).frame(maxWidth: .infinity, alignment: .leading)
        LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 6), count: 4), spacing: 6) {
          ForEach(states, id: \.0) { s in
            Button { m.preview = s.0 } label: {
              VStack(spacing: 4) {
                Image(systemName: s.2).font(.system(size: 13))
                Text(s.1).font(.system(size: 10, weight: .semibold))
              }
              .foregroundColor(m.preview == s.0 ? .black : .white.opacity(0.8))
              .frame(maxWidth: .infinity).padding(.vertical, 7)
              .background(RoundedRectangle(cornerRadius: 10).fill(m.preview == s.0 ? m.accent : Color.white.opacity(0.06)))
            }.buttonStyle(.plain)
          }
        }
        Spacer(minLength: 0)
      }
      .padding(22).frame(width: 340).background(ink)

      // settings
      ScrollView {
        VStack(alignment: .leading, spacing: 22) {
          VStack(alignment: .leading, spacing: 10) {
            SectionTitle(text: "Character", hint: "drop packs in ~/.config/jester/bots")
            LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 10), count: 3), spacing: 10) {
              ForEach(m.bots) { b in BotCard(bot: b, selected: b.id == m.bot, outfit: m.outfit, accent: m.accent) { m.bot = b.id } }
            }
          }
          VStack(alignment: .leading, spacing: 10) {
            SectionTitle(text: "Outfit", hint: m.current?.rig == true ? "jester characters" : "only for jester characters")
            LazyVGrid(columns: [GridItem(.flexible(), spacing: 8), GridItem(.flexible(), spacing: 8)], spacing: 8) {
              ForEach(JPalette.outfits, id: \.id) { o in OutfitChip(id: o.id, name: o.name, vibe: o.vibe, selected: m.outfit == o.id) { m.outfit = o.id } }
            }.disabled(m.current?.rig != true).opacity(m.current?.rig == true ? 1 : 0.4)
          }
          VStack(alignment: .leading, spacing: 4) {
            SectionTitle(text: "Size & behaviour", hint: "")
            Row(title: "Size", detail: "\(Int((m.size * 100).rounded()))% of normal") {
              Slider(value: $m.size, in: 0.6...1.4, step: 0.05).tint(m.accent)
            }
            Divider().overlay(line)
            Row(title: "Idle tricks", detail: "juggling, dances, flips while you work") {
              Pill(options: [("0.0", "Off"), ("1.0", "Some"), ("2.0", "Lots")], value: Binding(get: { String(format: "%.1f", m.tricks) }, set: { m.tricks = Double($0) ?? 1 }), accent: m.accent)
            }
            Divider().overlay(line)
            Row(title: "Sound effects", detail: "whooshes, boings and bells") {
              Pill(options: [("on", "On"), ("away", "When away"), ("off", "Off")], value: $m.sfx, accent: m.accent)
            }
            Row(title: "Volume", detail: "\(Int((m.volume * 100).rounded()))%") {
              Slider(value: $m.volume, in: 0...1).tint(m.accent).disabled(m.sfx == "off")
            }
            Row(title: "Babble", detail: "little gibberish voice with bubbles") {
              HStack { Spacer(); Toggle("", isOn: $m.babble).toggleStyle(.switch).tint(m.accent) }
            }
            Divider().overlay(line)
            Row(title: "Spoken lines", detail: "silent 23:00 to 07:00") {
              Pill(options: [("off", "Off"), ("away", "When away"), ("always", "Always")], value: $m.voice, accent: m.accent)
            }
          }
        }
        .padding(24)
      }
      .background(panelBG)
    }
    .frame(width: 960, height: 640)
    .preferredColorScheme(.dark)
  }
}

// MARK: window
final class StudioWindow: NSObject, NSWindowDelegate {
  let model = StudioModel()
  private var window: NSWindow?
  private weak var app: Mascot?
  init(app: Mascot) { self.app = app; super.init(); model.onChange = { [weak app] in app?.loadConfig() } }
  func present() {
    model.reload()
    if window == nil {
      let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 960, height: 640), styleMask: [.titled, .closable, .miniaturizable, .fullSizeContentView],
                       backing: .buffered, defer: false)
      w.titlebarAppearsTransparent = true; w.titleVisibility = .hidden; w.isMovableByWindowBackground = true
      w.backgroundColor = NSColor(srgbRed: 0.07, green: 0.05, blue: 0.07, alpha: 1)
      w.contentView = NSHostingView(rootView: StudioView(m: model))
      w.isReleasedWhenClosed = false; w.delegate = self; w.center()
      window = w
    }
    NSApp.setActivationPolicy(.accessory)
    window?.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true)
  }
  func windowWillClose(_ n: Notification) { window?.contentView = nil; window = nil }
}
