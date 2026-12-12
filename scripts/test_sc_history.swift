// From the checkout root on Apple Silicon:
// MTL_DEBUG_LAYER=1 xcrun swift scripts/test_sc_history.swift
// Native Metal direct expansion and qualified LightEval. The C++ tests
// separately cover scheduling and the three graphics submission slots.
// All textures (including deliberately wrong prior values) are explicitly initialized.
import Foundation
import Metal
import CryptoKit

typealias Pixel = SIMD4<Float>
let side = 64, count = side * side
let root = "Engine/Graphics/Metal/shaders/"
func fail(_ s: String) -> Never {
    FileHandle.standardError.write(Data("FAIL \(s)\n".utf8))
    exit(1)
}
func load(_ filename: String) -> String {
    guard let data = try? Data(contentsOf: URL(fileURLWithPath: root + filename)),
          let code = String(data: data, encoding: .utf8) else { fail("failed to read \(filename)") }
    print("\(filename) \(SHA256.hash(data: data))")
    return code
}
let common = load("CommonTypes.metal")
let sc = load("Lumen/SurfaceCacheData.metal")
let resolveSource = load("Lumen/SurfaceCacheIndirectResolve.metal")
    .replacingOccurrences(of: "#include \"../CommonTypes.metal\"", with: common)
    .replacingOccurrences(of: "#include \"SurfaceCacheData.metal\"", with: sc)
let lightSource = "#define PRIMAL_METAL_SC_QUALIFIED 1\n" + load("Lumen/SurfaceCacheLightEval.metal")
    .replacingOccurrences(of: "#include \"CommonTypes.metal\"", with: common)
    .replacingOccurrences(of: "#include \"Lumen/SurfaceCacheData.metal\"", with: sc)

guard let device = MTLCreateSystemDefaultDevice(), let queue = device.makeCommandQueue() else { fail("no GPU or queue") }
guard device.hasUnifiedMemory else { fail("shared texture test requires unified memory") }
print("GPU \(device.name)")
func kernel(_ source: String, _ entry: String) -> MTLComputePipelineState {
    do {
        let lib = try device.makeLibrary(source: source, options: nil)
        guard let fn = lib.makeFunction(name: entry) else { fail("missing \(entry)") }
        return try device.makeComputePipelineState(function: fn)
    } catch { fail("\(entry): \(error)") }
}
let resolve = kernel(resolveSource, "surfaceCacheIndirectResolve")
let light = kernel(lightSource, "surfaceCacheLightEval")
func buffer(_ words: [UInt32]) -> MTLBuffer {
    words.withUnsafeBytes {
        guard let b = device.makeBuffer(bytes: $0.baseAddress!, length: $0.count, options: .storageModeShared) else {
            fail("buffer allocation")
        }
        return b
    }
}
let region = MTLRegionMake2D(0, 0, side, side)
let rowBytes = side * MemoryLayout<Pixel>.stride
func texture(_ data: [Pixel]) -> MTLTexture {
    let d = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: .rgba32Float, width: side, height: side, mipmapped: false)
    d.storageMode = .shared
    d.usage = [.shaderWrite, .shaderRead]
    guard let tex = device.makeTexture(descriptor: d), data.count == count else { fail("texture allocation") }
    data.withUnsafeBytes { tex.replace(region: region, mipmapLevel: 0, withBytes: $0.baseAddress!, bytesPerRow: rowBytes) }
    return tex
}
func flat(_ c: Pixel) -> MTLTexture { texture(Array(repeating: c, count: count)) }
func pixels(_ image: MTLTexture) -> [Pixel] {
    var data = Array(repeating: Pixel.zero, count: count)
    data.withUnsafeMutableBytes { image.getBytes($0.baseAddress!, bytesPerRow: rowBytes, from: region, mipmapLevel: 0) }
    return data
}
let colors: [Pixel] = (0..<count).map { i in
    let x = i % side, y = i / side
    return Pixel(Float(x)/64, Float(y)/64, 0.5, 128.0/255.0)
}
let input = texture(colors)
let normals = flat(Pixel(0.5,0.5,0,1)), depth = flat(Pixel(0.25,0,0,1)), black = flat(.zero)
let sky = Pixel(2,4,6,0)
let prevTileColor = Pixel(23,19,17,1), prevLightColor = Pixel(11,13,7,1)
let old = flat(prevTileColor), feedback = flat(prevLightColor)
let dummy = buffer(Array(repeating: 0, count: 1024))
let globalData = buffer(Array(repeating: 0, count: 1024))
let visibility = buffer(Array(repeating: Float(1).bitPattern, count: count))
var card = Array(repeating: UInt32(0), count: 16)
for i in 4...6 { card[i] = Float(1).bitPattern }
card[8] = 2; card[9] = UInt32(side)
let cards = buffer(card)
let dispatch = buffer([0,UInt32(count),UInt32(side),0,0,0,0,0])
struct Scenario {
    let name: String, frame: Int, stride: Int
    let tw: Float, oldBits: UInt32
    let seededLight: Bool, useTiles: Bool, solo: Bool
}
let cases = [
    Scenario(name:"cold-stale", frame:90, stride:1, tw:0, oldBits:.max, seededLight:false, useTiles:true, solo:false),
    Scenario(name:"cold-stride", frame:93, stride:4, tw:0, oldBits:.max, seededLight:true, useTiles:false, solo:false),
    Scenario(name:"cold-zero", frame:122, stride:2, tw:0, oldBits:0, seededLight:false, useTiles:false, solo:true),
    Scenario(name:"early", frame:1, stride:2, tw:0.9, oldBits:.max, seededLight:false, useTiles:true, solo:false),
    Scenario(name:"warm", frame:125, stride:1, tw:0.9, oldBits:.max, seededLight:true, useTiles:true, solo:false),
    Scenario(name:"warm-stride", frame:126, stride:2, tw:0.5, oldBits:0x66666666, seededLight:true, useTiles:true, solo:true),
]
func verify(_ cfg: Scenario, _ t: Int) {
    let w = side/t, tiles = w*w, rays = 32
    let wordCount = (tiles + 31)/32
    let valid = buffer(Array(repeating: cfg.oldBits, count: wordCount))
    let kinds: [UInt32] = [2,3,4,2] // sky, measured black, unavailable, sky
    var hits = Array(repeating: UInt32(0), count: tiles * rays * 8)
    for r in 0..<(tiles * rays) { hits[r*8+5] = kinds[(r/rays)%4] }
    var rp = Array(repeating: UInt32(0), count: 32)
    rp[0] = UInt32(side); rp[12] = UInt32(t); rp[13] = UInt32(rays)
    rp[14] = cfg.tw.bitPattern; rp[15] = UInt32(cfg.frame)
    rp[17] = UInt32(cfg.stride); rp[18] = UInt32(cfg.frame % cfg.stride)
    rp[19] = Float(0.30).bitPattern
    for i in 0..<3 { rp[24+i] = sky[i].bitPattern }
    var lp = Array(repeating: UInt32(0), count: 128)
    lp[0] = UInt32(side); lp[8] = Float(cfg.seededLight ? 0.9 : 0.0).bitPattern
    lp[12] = UInt32(count); lp[13] = 1
    lp[24] = cfg.useTiles ? 1 : 0; lp[25] = Float(0.5).bitPattern; lp[26] = UInt32(t)
    lp[29] = cfg.solo ? 1 : 0
    let poison = Pixel(99,98,97,96)
    let out = flat(poison), lit = flat(poison), noDirect = flat(poison)
    guard let cb = queue.makeCommandBuffer(), let r = cb.makeComputeCommandEncoder() else { fail("resolve encoder") }
    r.setComputePipelineState(resolve)
    for (idx,b) in [globalData,buffer(rp),dummy,cards,buffer(hits),valid].enumerated() {
        r.setBuffer(b, offset: 0, index: idx)
    }
    for (idx,tex) in [(0,feedback),(1,input),(2,black),(3,out),(6,old),(7,depth),(8,normals)] {
        r.setTexture(tex, index: idx)
    }
    r.dispatchThreads(MTLSize(width:w,height:w,depth:1), threadsPerThreadgroup:MTLSize(width:4,height:4,depth:1))
    r.endEncoding()
    guard let l = cb.makeComputeCommandEncoder() else { fail("light encoder") }
    l.setComputePipelineState(light)
    for (i,b) in [buffer(lp),cards,dummy,dispatch,visibility,dummy,dummy,dummy].enumerated() {
        l.setBuffer(b, offset:0, index:i+1)
    }
    for (idx,tex) in [input,normals,black,lit,feedback,depth,out,noDirect].enumerated() { l.setTexture(tex,index:idx) }
    l.dispatchThreads(MTLSize(width:count,height:1,depth:1), threadsPerThreadgroup:MTLSize(width:64,height:1,depth:1))
    l.endEncoding()
    cb.commit()
    cb.waitUntilCompleted()
    guard cb.status == .completed else { fail("command \(String(describing: cb.error))") }
    let indirect = pixels(out), final = pixels(lit), withoutDirect = pixels(noDirect)
    let mask = valid.contents().bindMemory(to: UInt32.self, capacity: wordCount)
    var maxError: Float = 0
    var failures = 0
    for i in 0..<count {
        let tile = (i/side/t)*w + (i%side/t)
        let bit = UInt32(1) << UInt32(tile % 32)
        let prior = (cfg.oldBits & bit) != 0
        let kind = kinds[tile%4]
        let measured = (tile%cfg.stride == cfg.frame%cfg.stride && kind != 4)
        let eligible = cfg.tw > 0 && cfg.frame >= 2
        let alpha = measured || (eligible && prior)
        var expected = Pixel.zero
        if measured {
            expected = (kind == 3 ? Pixel.zero : sky) * colors[i]
            if eligible { expected = expected * (1 - cfg.tw) + prevTileColor * cfg.tw }
        } else if alpha { expected = prevTileColor }
        expected.w = alpha ? 1 : 0
        var expectedLight = cfg.useTiles && alpha ? expected : Pixel.zero
        if cfg.solo { expectedLight *= 0.5 }
        else if cfg.seededLight { expectedLight += (prevLightColor * colors[i]) * 0.31830989 }
        expectedLight.w = 1
        // One invocation per tile owns the corresponding bit. Unused padding bits are ignored.
        let published = (mask[tile/32] & bit) != 0
        let expectedBit = measured || (cfg.tw != 0 && prior)
        if published != expectedBit { fail("validity \(cfg.name) tile=\(tile) got=\(published) expected=\(expectedBit)") }
        for (got, ref) in [(indirect[i],expected),(final[i],expectedLight),(withoutDirect[i],expectedLight)] {
            for channel in 0..<4 {
                let error = abs(got[channel] - ref[channel])
                if !error.isFinite || error > 0.00001 {
                    if failures == 0 { print("mismatch \(cfg.name) tile=\(tile) texel=\(i) got=\(got) expected=\(ref)") }
                    failures += 1
                }
                maxError = max(maxError, error)
            }
        }
    }
    if failures != 0 { fail("\(cfg.name) tile size \(t), mismatched channels \(failures)") }
    print("PASS \(cfg.name) tileSize=\(t) texels=\(count) maxError=\(maxError)")
}
for tile in [8,16] { for scenario in cases { verify(scenario,tile) } }
print("PASS native Metal direct resolve and qualified LightEval, \(cases.count*2) cases")
