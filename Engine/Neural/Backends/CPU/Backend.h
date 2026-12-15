#pragma once

#include "Reference.h"
#include "../../Runtime/Session.h"

namespace primal::neural {

inline const DenseBackend kCpuDenseBackend{"CPU", &ReferenceForwardDense};

} // namespace primal::neural
