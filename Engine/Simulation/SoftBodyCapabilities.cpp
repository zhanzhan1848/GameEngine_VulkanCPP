#include "SimulationAPI.h"

namespace primal::simulation {

soft_caps soft_capabilities()
{
    soft_caps caps{};
#if defined(PRIMAL_ENABLE_SOFT_BODY) && PRIMAL_ENABLE_SOFT_BODY
    caps.flags = 1u; // compile_enabled
    // SB1 will fill backend/modes/limits when the soft-body registry ships.
    caps.abi_version = 0;
    caps.format_version = 0;
#else
    caps.flags = 0u;
#endif
    return caps;
}

} // namespace primal::simulation
