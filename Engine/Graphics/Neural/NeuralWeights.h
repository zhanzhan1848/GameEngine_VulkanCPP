#pragma once

#include "../../Neural/Backends/CPU/Reference.h"

namespace primal::graphics::neural {

using primal::neural::u8;
using primal::neural::u16;
using primal::neural::u32;
using primal::neural::f32;
using primal::neural::kPnnMagic;
using primal::neural::kPnnVersion;
using primal::neural::kPnnHeaderSize;
using primal::neural::Activation;
using primal::neural::LayerKind;
using primal::neural::LayerDesc;
using primal::neural::NeuralNetwork;
using primal::neural::ParsePnn;
using primal::neural::LoadPnnFile;
using primal::neural::ReferenceForward;
using primal::neural::ReferenceForwardConv;
using primal::neural::HashEncode;

} // namespace primal::graphics::neural
