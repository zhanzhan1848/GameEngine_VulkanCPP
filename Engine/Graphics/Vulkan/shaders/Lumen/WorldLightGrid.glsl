// Analytic source indices are stable within the snapshot. Mesh emitters are
// appended unfiltered. Outside the represented scene and on overflow the loop
// switches to the complete original list in its original accumulation order.
#ifdef WORLD_GRID_AUDIT
layout(set=0,binding=WORLD_GRID_BINDING,std430) buffer LightGrid { uint words[]; } worldGrid;
#else
layout(set=0,binding=WORLD_GRID_BINDING,std430) readonly buffer LightGrid { uint words[]; } worldGrid;
#endif
struct WorldLightCandidates { uint first; uint analytic; uint count; };

WorldLightCandidates worldLightCandidates(vec3 p) {
    uint analytic=worldAnalyticCount(), total=worldLightCount();
    WorldLightCandidates allLights=WorldLightCandidates(0u,analytic,total);
    if (worldGrid.words.length()<20 || worldGrid.words[0]!=0x574c4731u || worldGrid.words[3]!=analytic) return allLights;
    uint side=worldGrid.words[1];
    vec3 origin=uintBitsToFloat(uvec3(worldGrid.words[4],worldGrid.words[5],worldGrid.words[6]));
    vec3 inv=uintBitsToFloat(uvec3(worldGrid.words[8],worldGrid.words[9],worldGrid.words[10]));
    vec3 q=floor((p-origin)*inv);
    if (any(isnan(q)) || any(isinf(q)) || any(lessThan(q,vec3(0))) || any(greaterThanEqual(q,vec3(side)))) return allLights;
    uvec3 cell=uvec3(q);
    uint at=20u+2u*(cell.x+side*(cell.y+side*cell.z));
    uint first=worldGrid.words[at], count=worldGrid.words[at+1u];
#ifdef WORLD_GRID_AUDIT
    if (worldGrid.words[14]==1u) {
        atomicAdd(worldGrid.words[15],1u); // actual SC queries within the grid
        if (count==0xffffffffu) atomicAdd(worldGrid.words[16],1u); // actual full-scan fallbacks
        atomicAdd(worldGrid.words[17],count==0xffffffffu ? analytic : count);
    }
#endif
    if (count==0xffffffffu) return allLights;
    return WorldLightCandidates(first,count,count+total-analytic);
}
uint worldCandidateIndex(WorldLightCandidates list,uint ordinal) {
    if (list.first==0u) return ordinal;
    return ordinal<list.analytic ? worldGrid.words[list.first+ordinal] : worldAnalyticCount()+ordinal-list.analytic;
}
