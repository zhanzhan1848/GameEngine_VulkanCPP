// One WLA2 block per consumer, independent of the read-only candidate SRV.
// Offsets in this file are 32-bit words until the raw buffer access.
#ifdef PRIMAL_P4_LIGHT_AUDIT
RWByteAddressBuffer wlAuditBuf : register(u39, space0);

uint wlAuditAdd(uint word) {
    uint old;
    wlAuditBuf.InterlockedAdd(4u * word, 1u, old);
    return old;
}

uint wlAuditQuery(WorldLightCandidates list, float3 world, uint2 xy, uint path, uint probe) {
    uint visible = wlAnalyticCount();
    uint stride = 13u + 2u * visible;
    // Warm-up frames bind a short, inactive UAV.
    if (byteSize(wlAuditBuf) / 4u < 272u + visible + 16u * stride) return 0u;
    if (any(wlAuditBuf.Load2(0u) != uint2(0x574c4132u, visible))) return 0u;
    uint route = list.first != 0u ? 1u : list.reason == wlGridOverflow ? 2u : list.reason == wlGridOutside ? 3u : 0u;
    if (list.reason != 0u) wlAuditBuf.InterlockedOr(4u * 13u, list.reason);
    if (wlAuditAdd(2u) == 0u) {
        wlAuditBuf.Store2(4u * 3u, uint2(visible, (byteSize(wlTableBuf) - 16u) / 112u));
        // D3D12 records the actual SRV length in place of the Vulkan visibility counter.
        wlAuditBuf.Store(4u * 9u, byteSize(wlGridBuf) / 4u);
        for (uint i = 0u; i < visible; ++i)
            wlAuditBuf.Store(4u * (272u + i), wlLoadLight(i).identity.x);
    }
    wlAuditAdd(5u + route);
    wlAuditAdd(14u + min(list.analytic, 257u));
    if (probe >= 16u) return 0u;
    uint dst = 272u + visible + probe * stride;
    if (wlAuditAdd(dst) != 0u) return 0u;
    wlAuditBuf.Store4(4u * (dst + 1u), uint4(xy, path, route));
    wlAuditBuf.Store4(4u * (dst + 5u), uint4(list.analytic, asuint(world)));
    wlAuditBuf.Store(4u * (dst + 12u), list.level);
    return dst;
}

void wlAuditCandidate(uint dst, uint ordinal, uint index, bool shaded) {
    if (dst == 0u || index >= wlAnalyticCount()) return;
    wlAuditBuf.Store2(4u * (dst + 13u + 2u * ordinal),
                      uint2(wlLoadLight(index).identity.x, index | (shaded ? 0x80000000u : 0u)));
}

void wlAuditLinear(uint dst, float3 rgb) {
    if (dst != 0u) wlAuditBuf.Store3(4u * (dst + 9u), asuint(rgb));
}
#endif
