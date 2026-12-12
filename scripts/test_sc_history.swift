// From the checkout root on Apple Silicon:
// MTL_DEBUG_LAYER=1 xcrun swift scripts/test_sc_history.swift
// Native Metal direct expansion, both LightEval modes and card averaging. The C++ tests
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
let averageSource = load("Lumen/DDGICardRadianceAvg.metal")
    .replacingOccurrences(of: "#include \"SurfaceCacheData.metal\"", with: sc)
let lightSource = load("Lumen/SurfaceCacheLightEval.metal")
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
let light = kernel("#define PRIMAL_METAL_SC_QUALIFIED 1\n" + lightSource, "surfaceCacheLightEval")
let legacyLight = kernel(lightSource, "surfaceCacheLightEval")
let average = kernel(averageSource, "ddgi_card_radiance_avg")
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
let poison = Pixel(99,98,97,96)
func encodeLight(_ cb: MTLCommandBuffer, _ pipeline: MTLComputePipelineState, _ params: [UInt32],
                 _ lights: MTLBuffer, _ textures: [MTLTexture]) {
    guard let l = cb.makeComputeCommandEncoder() else { fail("light encoder") }
    l.setComputePipelineState(pipeline)
    for (i,b) in [buffer(params),cards,lights,dispatch,visibility,dummy,dummy,dummy].enumerated() {
        l.setBuffer(b, offset:0, index:i+1)
    }
    for (i,tex) in textures.enumerated() { l.setTexture(tex, index:i) }
    l.dispatchThreads(MTLSize(width:count,height:1,depth:1), threadsPerThreadgroup:MTLSize(width:64,height:1,depth:1))
    l.endEncoding()
}
func verifyColdPage(qualified: Bool) {
    // Each column in the 4x4 card average gets one validity class. The two
    // intermediate bytes straddle legacy alpha 0.01, but neither sets bit 7.
    let bytes: [Float] = [0,2,3,128]
    let albedo = Pixel(0.25,0.5,0.75,0)
    let material = texture((0..<count).map { i in
        var c = albedo
        c.w = bytes[(i%side)*4/side] / 255
        return c
    })
    var lp = Array(repeating: UInt32(0), count: 128)
    lp[0] = UInt32(side); lp[3] = 1
    lp[12] = UInt32(count); lp[13] = 1; lp[14] = 1
    // A +Z normal faces the only directional light. No history or probes.
    let sun = Pixel(2,4,6,0), emission = Pixel(0.125,0.25,0.5,0)
    let lights = buffer([Pixel.zero,sun,Pixel(0,0,-1,1)].flatMap {
        [$0.x.bitPattern,$0.y.bitPattern,$0.z.bitPattern,$0.w.bitPattern]
    })
    let lit = flat(poison), noDirect = flat(poison)
    let blocks = buffer(Array(repeating: Float(99).bitPattern, count: 16*4))
    guard let cb = queue.makeCommandBuffer() else { fail("cold page command") }
    encodeLight(cb, qualified ? light : legacyLight, lp, lights,
                [material,normals,flat(emission),lit,feedback,depth,old,noDirect])
    guard let a = cb.makeComputeCommandEncoder() else { fail("average encoder") }
    a.setComputePipelineState(average)
    a.setBuffer(buffer(lp), offset:0, index:0)
    a.setBuffer(cards, offset:0, index:1)
    a.setBuffer(blocks, offset:0, index:2)
    a.setTexture(lit, index:0)
    a.dispatchThreads(MTLSize(width:16,height:1,depth:1), threadsPerThreadgroup:MTLSize(width:16,height:1,depth:1))
    a.endEncoding()
    cb.commit()
    cb.waitUntilCompleted()
    guard cb.status == .completed else { fail("cold page command \(String(describing: cb.error))") }
    let mode = qualified ? "qualified" : "legacy"
    let ambient = qualified ? Pixel.zero : Pixel(0.52,0.46,0.37,0)
    let invPi: Float = 0.31830989
    let indirect = emission + ambient * albedo * invPi + Pixel(0,0,0,1)
    let total = indirect + sun * albedo * invPi
    func check(_ got: Pixel, _ validValue: Pixel, _ column: Int, _ label: String, _ i: Int) {
        let valid = column == 3 || (!qualified && column == 2)
        let ref = valid ? validValue : Pixel.zero
        for channel in 0..<4 {
            let error = abs(got[channel] - ref[channel])
            if !error.isFinite || error > (valid ? 0.00001 : 0) {
                fail("\(mode) \(label) \(i) got=\(got) expected=\(ref)")
            }
        }
    }
    let final = pixels(lit), withoutDirect = pixels(noDirect)
    for i in 0..<count {
        let column = (i%side)*4/side
        check(final[i], total, column, "lighting", i)
        check(withoutDirect[i], indirect, column, "nodirect", i)
    }
    let data = blocks.contents().bindMemory(to: Pixel.self, capacity: 16)
    for i in 0..<16 { check(data[i], total, i%4, "DDGI average", i) }
    print("PASS \(mode) cold page texels=\(count) outputs=2 DDGI blocks=16")
}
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
    encodeLight(cb, light, lp, dummy, [input,normals,black,lit,feedback,depth,out,noDirect])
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
// Queue prior readers, clear all three slots, then read the result without
// waiting between submissions. Use the shipping private RGBA16F lighting format.
func verifyMetalReset() {
    let source = load("Lumen/SurfaceCacheAtlasInit.metal")
        .replacingOccurrences(of: "#include \"SurfaceCacheData.metal\"", with: sc)
    let reset = kernel(source, "surfaceCacheLightingReset")
    let materialReset = kernel(source, "surfaceCacheAtlasReset")
    let desc = MTLTextureDescriptor.texture2DDescriptor(pixelFormat:.rgba16Float, width:side,
                                                       height:side, mipmapped:false)
    desc.storageMode = .private
    desc.hazardTrackingMode = .tracked
    desc.usage = [.shaderWrite, .shaderRead]
    let slots = (0..<9).map { i -> MTLTexture in
        guard let tex = device.makeTexture(descriptor:desc) else { fail("ring texture \(i)") }
        return tex
    }
    let texelBytes = 8, words = count * 2
    let row = side * texelBytes, bytes = count * texelBytes
    let size = MTLSize(width:side, height:side, depth:1)
    let start = MTLOrigin(x:0,y:0,z:0)
    let prior = buffer((0..<(words*9)).map { i in
        let channel = UInt32(0x5600 + i/words)
        return channel | channel << 16
    })
    let snapshot = buffer(Array(repeating: UInt32.max, count:words*18))
    guard let producer = queue.makeCommandBuffer(), let fill = producer.makeBlitCommandEncoder() else {
        fail("ring upload")
    }
    for (i, tex) in slots.enumerated() {
        fill.copy(from:prior, sourceOffset:i*bytes, sourceBytesPerRow:row, sourceBytesPerImage:bytes,
                  sourceSize:size, to:tex, destinationSlice:0, destinationLevel:0, destinationOrigin:start)
    }
    fill.endEncoding()
    producer.commit()
    func readback(_ index: Int) -> MTLCommandBuffer {
        guard let cb = queue.makeCommandBuffer(), let b = cb.makeBlitCommandEncoder() else { fail("ring readback") }
        for (i, tex) in slots.enumerated() {
            b.copy(from:tex, sourceSlice:0, sourceLevel:0, sourceOrigin:start, sourceSize:size,
                   to:snapshot, destinationOffset:(index*9+i)*bytes,
                   destinationBytesPerRow:row, destinationBytesPerImage:bytes)
        }
        b.endEncoding()
        cb.commit()
        return cb
    }
    let before = readback(0)
    guard let clear = queue.makeCommandBuffer(), let c = clear.makeComputeCommandEncoder() else {
        fail("ring reset")
    }
    let groups = MTLSize(width:(count+255)/256, height:1, depth:1)
    let threads = MTLSize(width:256, height:1, depth:1)
    c.setComputePipelineState(reset)
    for i in 0..<3 {
        for j in 0..<3 { c.setTexture(slots[i*3+j], index:j) }
        c.dispatchThreadgroups(groups, threadsPerThreadgroup:threads)
    }
    c.memoryBarrier(scope:.textures)
    // Neither production reset uses per-frame card or light buffers.
    let surfaces = (0..<4).map { _ in flat(poison) }
    c.setComputePipelineState(materialReset)
    for (i, tex) in surfaces.enumerated() { c.setTexture(tex, index:i) }
    c.dispatchThreadgroups(groups, threadsPerThreadgroup:threads)
    c.endEncoding()
    clear.commit()
    let after = readback(1)
    after.waitUntilCompleted()
    for cb in [producer,before,clear,after] {
        if cb.status != .completed { fail("ring submission \(String(describing:cb.error))") }
    }
    let actual = snapshot.contents().bindMemory(to:UInt32.self, capacity:words*18)
    let expected = prior.contents().bindMemory(to:UInt32.self, capacity:words*9)
    for i in 0..<(words*9) {
        if actual[i] != expected[i] || actual[words*9+i] != 0 {
            fail("ring texture \(i/words) word \(i%words) before=\(actual[i]) after=\(actual[words*9+i])")
        }
    }
    let neutral: [Pixel] = [.zero,Pixel(0.5,0.5,0,1),Pixel(-1,0,0,1),.zero]
    for (i, tex) in surfaces.enumerated() {
        if pixels(tex).contains(where: { $0 != neutral[i] }) { fail("material texture \(i)") }
    }
    print("PASS tracked Metal ring slots=3 RGBA16F=9 materials=4 frameBuffersBound=0")
}
verifyMetalReset()
verifyColdPage(qualified: false)
verifyColdPage(qualified: true)
for tile in [8,16] { for scenario in cases { verify(scenario,tile) } }
print("PASS native Metal direct resolve and qualified LightEval, \(cases.count*2) cases")
