// Synthesises Skully's sounds into sounds/*.wav (16-bit mono, 44.1 kHz). No samples, no downloads.
// Run: swift sounds.swift   then tweak the recipes below and re-run.
import Foundation

let SR = 44100.0
let dir = URL(fileURLWithPath: CommandLine.arguments[0]).deletingLastPathComponent().path + "/sounds"
try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
var rng = SystemRandomNumberGenerator()
func noise() -> Double { .random(in: -1...1, using: &rng) }

func buffer(_ secs: Double) -> [Double] { [Double](repeating: 0, count: Int(secs * SR)) }

/// Struck metal/bone: inharmonic partials with exponential decay, added at time t.
func strike(_ b: inout [Double], at t: Double, freqs: [Double], decay: Double, gain: Double) {
  let start = Int(t * SR), n = min(b.count - start, Int(decay * 8 * SR))
  guard n > 0 else { return }
  let phases = freqs.map { _ in Double.random(in: 0...(2 * .pi), using: &rng) }
  for i in 0..<n {
    let tt = Double(i) / SR
    var v = 0.0
    for (k, f) in freqs.enumerated() { v += sin(2 * .pi * f * tt + phases[k]) * exp(-tt / (decay / (1 + Double(k) * 0.35))) }
    b[start + i] += v / Double(freqs.count) * gain * min(1, tt * 2000)   // 0.5 ms attack, no click
  }
}

/// Short knock of filtered noise: bone clack / wood.
func knock(_ b: inout [Double], at t: Double, tone: Double, gain: Double) {
  strike(&b, at: t, freqs: [tone, tone * 1.47, tone * 2.09], decay: 0.018, gain: gain)
  let start = Int(t * SR)
  var lp = 0.0
  for i in 0..<min(b.count - start, Int(0.012 * SR)) { lp += (noise() - lp) * 0.35; b[start + i] += lp * gain * 0.8 * exp(-Double(i) / (0.003 * SR)) }
}

/// Little room: a few decaying echoes.
func room(_ b: [Double], mix: Double = 0.25) -> [Double] {
  var out = b
  for (d, g) in [(0.031, 0.5), (0.047, 0.4), (0.071, 0.3), (0.113, 0.2), (0.167, 0.12)] {
    let o = Int(d * SR)
    for i in o..<b.count { out[i] += b[i - o] * g * mix }
  }
  return out
}

func write(_ name: String, _ raw: [Double], peak: Double = 0.8) {
  let only = CommandLine.arguments.dropFirst(); if !only.isEmpty && !only.contains(name) { return }   // swift sounds.swift poof  -> just poof.wav
  let b = room(raw)
  let m = b.map(abs).max() ?? 1, k = m > 0 ? peak / m : 1
  var d = Data()
  func u32(_ v: UInt32) { withUnsafeBytes(of: v.littleEndian) { d.append(contentsOf: $0) } }
  func u16(_ v: UInt16) { withUnsafeBytes(of: v.littleEndian) { d.append(contentsOf: $0) } }
  d.append(contentsOf: Array("RIFF".utf8)); u32(UInt32(36 + b.count * 2)); d.append(contentsOf: Array("WAVEfmt ".utf8))
  u32(16); u16(1); u16(1); u32(UInt32(SR)); u32(UInt32(SR) * 2); u16(2); u16(16)
  d.append(contentsOf: Array("data".utf8)); u32(UInt32(b.count * 2))
  for (i, v) in b.enumerated() {
    let fade = min(1, Double(b.count - i) / (0.02 * SR))   // fade the tail so it never clicks
    u16(UInt16(bitPattern: Int16(max(-1, min(1, v * k * fade)) * 32767)))
  }
  try! d.write(to: URL(fileURLWithPath: "\(dir)/\(name).wav"))
  print("\(name).wav  \(String(format: "%.2f", Double(b.count) / SR)) s")
}

// done: low church-bell toll, then bats flutter off squeaking
var toll = buffer(2.8)
strike(&toll, at: 0, freqs: [110, 220, 262, 330, 440, 552, 586, 663], decay: 0.9, gain: 1)
for (start, rate, g) in [(0.7, 14.0, 0.35), (0.85, 17.0, 0.25)] {   // two bats: wing flaps = band-limited noise bursts
  var lp = 0.0, hp = 0.0
  let s0 = Int(start * SR), n = Int(1.3 * SR)
  for i in 0..<min(n, toll.count - s0) {
    let tt = Double(i) / SR, fade = sin(.pi * tt / 1.3)
    let flap = pow(max(0, sin(2 * .pi * rate * tt)), 6)
    lp += (noise() - lp) * 0.25; hp = lp   // soft papery whoosh
    toll[s0 + i] += hp * flap * fade * g
  }
}
for t0 in [0.8, 1.05, 1.3, 1.62, 1.9] {   // squeaks: tiny falling chirps, 7-10 kHz
  let f0 = Double.random(in: 8000...10000, using: &rng), s0 = Int(t0 * SR), n = Int(0.035 * SR)
  var ph = 0.0
  for i in 0..<n {
    let u = Double(i) / Double(n)
    ph += 2 * .pi * f0 * (1 - 0.3 * u) / SR
    toll[s0 + i] += sin(ph) * sin(.pi * u) * 0.12
  }
}
write("toll", toll)

// needs your OK: chain rattle
var rattle = buffer(0.9)
var t = 0.0
while t < 0.6 { strike(&rattle, at: t, freqs: [2900, 4100, 5300, 6700].map { $0 * .random(in: 0.93...1.07, using: &rng) }, decay: 0.035, gain: .random(in: 0.4...0.8, using: &rng)); t += .random(in: 0.03...0.08, using: &rng) }
write("rattle", rattle, peak: 0.6)

// error: hollow thud, pitch falling
var thud = buffer(0.6)
var ph = 0.0
for i in 0..<thud.count {
  let tt = Double(i) / SR, f = 95 * exp(-tt * 3) + 40
  ph += 2 * .pi * f / SR
  thud[i] = sin(ph) * exp(-tt * 7) + noise() * 0.15 * exp(-tt * 60)
}
knock(&thud, at: 0, tone: 300, gain: 0.5)
write("thud", thud)

// click: double bone clack
var clack = buffer(0.35)
knock(&clack, at: 0, tone: 1100, gain: 1); knock(&clack, at: 0.085, tone: 1350, gain: 0.8)
write("clack", clack, peak: 0.55)

// drag release: short chain jingle
var jingle = buffer(0.6)
for (i, t) in [0.0, 0.07, 0.12, 0.2].enumerated() { strike(&jingle, at: t, freqs: [3100, 4400, 5900].map { $0 * (1 + Double(i) * 0.04) }, decay: 0.06, gain: 0.8 - Double(i) * 0.12) }
write("jingle", jingle, peak: 0.55)

// idle trick: soft ghostly "oooOOooo"
var ooo = buffer(1.8)
ph = 0
for i in 0..<ooo.count {
  let tt = Double(i) / SR, u = tt / 1.8
  let f = 290 + 90 * sin(.pi * u) + 6 * sin(2 * .pi * 5.5 * tt)   // glide up and back, with vibrato
  ph += 2 * .pi * f / SR
  let env = pow(sin(.pi * u), 1.6)
  ooo[i] = (sin(ph) + 0.35 * sin(2 * ph) + 0.12 * sin(3 * ph)) * env + noise() * 0.04 * env   // breathy
}
write("ooo", ooo, peak: 0.45)

// teleport: soft smoke "fwoomp" - noise swelling then dying, darkening as it fades, over a low thump
var poof = buffer(0.7)
var lpP = 0.0
for i in 0..<poof.count {
  let tt = Double(i) / SR
  let env = tt < 0.06 ? tt / 0.06 : exp(-(tt - 0.06) * 6)
  lpP += (noise() - lpP) * (0.5 * exp(-tt * 5) + 0.03)   // filter closes as it fades
  poof[i] = lpP * env * 1.5 + sin(2 * .pi * 70 * tt) * exp(-tt * 14) * 0.5
}
write("poof", poof, peak: 0.6)
