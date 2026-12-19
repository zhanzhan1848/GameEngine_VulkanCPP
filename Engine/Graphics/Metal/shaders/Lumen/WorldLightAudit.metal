// Optional WLA2 diagnostics. Same three trailing blocks as p4_audit.py.
// No extra Metal argument slots, and no writable grid in the normal variants.
#ifdef PRIMAL_P4_LIGHT_AUDIT
static inline uint wlAuditAdd(device uint* p) {
    return atomic_fetch_add_explicit(reinterpret_cast<device atomic_uint*>(p), 1u, memory_order_relaxed);
}

static inline device uint* wlAuditQuery(thread const WorldLightContext& ctx, WorldLightCandidates list,
                                       uint consumer, float3 world, uint2 xy, uint path, uint probe) {
    if (!ctx.meta.auditBlockWords) return nullptr;
    device uint* block = ctx.worldGrid + ctx.meta.gridWords + consumer * ctx.meta.auditBlockWords;
    uint visible = wlAnalyticCount(ctx);
    if (block[0] != 0x574c4132u || block[1] != visible) return nullptr;
    uint route = list.first ? 1u : list.reason == wlGridOverflow ? 2u : list.reason == wlGridOutside ? 3u : 0u;
    if (list.reason)
        atomic_fetch_or_explicit(reinterpret_cast<device atomic_uint*>(block + 13), list.reason, memory_order_relaxed);
    if (!wlAuditAdd(block + 2)) {
        block[3] = visible;
        block[4] = ctx.meta.analyticRecords;
        for (uint i = 0; i < visible; ++i) block[272 + i] = ctx.worldLights->records[i].identity.x;
    }
    wlAuditAdd(block + 5 + route);
    wlAuditAdd(block + 14 + min(list.analytic, 257u));
    if (probe >= 16u) return nullptr;
    device uint* dst = block + 272 + visible + probe * (13u + 2u * visible);
    if (wlAuditAdd(dst)) return nullptr;
    dst[1] = xy.x;
    dst[2] = xy.y;
    dst[3] = path;
    dst[4] = route;
    dst[5] = list.analytic;
    for (uint c = 0; c < 3; ++c) dst[6 + c] = as_type<uint>(world[c]);
    dst[12] = list.level;
    return dst;
}

static inline void wlAuditCandidate(device uint* dst, thread const WorldLightContext& ctx,
                                    uint ordinal, uint index, bool shaded) {
    if (!dst || index >= wlAnalyticCount(ctx)) return;
    dst[13 + 2 * ordinal] = ctx.worldLights->records[index].identity.x;
    dst[14 + 2 * ordinal] = index | (shaded ? 0x80000000u : 0u);
}

static inline void wlAuditLinear(device uint* dst, float3 rgb) {
    if (dst) for (uint c = 0; c < 3; ++c) dst[9 + c] = as_type<uint>(rgb[c]);
}
#endif
