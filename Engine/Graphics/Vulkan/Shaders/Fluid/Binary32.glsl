// The PBF solver feeds rounded positions back into its neighborhood search.
// Correct native sqrt/divide estimates in integer significand units before
// quantization. Neither GLSL's sqrt nor SM6 division requires exact rounding.
// Only normal, finite results need the correction in the solver's input range.
float fluidSqrt(float value) {
    uint bits = floatBitsToUint(value);
    if (bits < 0x00800000u || bits >= 0x7f800000u)
        return sqrt(value);

    int exponent = int(bits >> 23u) - 127;
    uint odd = uint(exponent) & 1u;
    uint mantissa = (bits & 0x007fffffu) | 0x00800000u;
    float normalized = uintBitsToFloat(((127u + odd) << 23u) | (bits & 0x007fffffu));
    uint root = uint(sqrt(normalized) * 8388608.0);

    // N and root² have up to 48 bits. The estimate on [1,4) is within a
    // few ulps, so their signed difference fits in 32 bits. Unsigned
    // arithmetic gives those low 32 bits without requiring shaderInt64.
    int residual = int((mantissa << (23u + odd)) - root * root);
    while (residual > int(root)) {
        residual -= int(2u * root + 1u);
        ++root;
    }
    while (residual < 1 - int(root)) {
        residual += int(2u * root - 1u);
        --root;
    }
    uint resultExponent = uint((exponent - int(odd)) / 2 + 127);
    return uintBitsToFloat(((resultExponent - 1u) << 23u) + root);
}

float fluidDivide(float a, float b) {
    uint aBits = floatBitsToUint(a);
    uint bBits = floatBitsToUint(b);
    int aExponent = int((aBits >> 23u) & 255u);
    int bExponent = int((bBits >> 23u) & 255u);
    uint numerator = (aBits & 0x007fffffu) | 0x00800000u;
    uint denominator = (bBits & 0x007fffffu) | 0x00800000u;
    uint shift = numerator < denominator ? 1u : 0u;
    int exponent = aExponent - bExponent - int(shift) + 127;
    if (aExponent == 0 || aExponent == 255 || bExponent == 0 || bExponent == 255 ||
        exponent <= 0 || exponent >= 255)
        return a / b;

    // Normalize to [1,2). Both converted integers are exactly representable.
    float estimate = float(numerator << shift) / float(denominator);
    uint quotient = uint(estimate * 8388608.0);
    int residual = int((numerator << (23u + shift)) - quotient * denominator);
    int twiceResidual = 2 * residual;
    while (twiceResidual > int(denominator) ||
           (twiceResidual == int(denominator) && (quotient & 1u) != 0u)) {
        twiceResidual -= int(2u * denominator);
        ++quotient;
    }
    while (twiceResidual < -int(denominator) ||
           (twiceResidual == -int(denominator) && (quotient & 1u) != 0u)) {
        twiceResidual += int(2u * denominator);
        --quotient;
    }
    uint magnitude = ((uint(exponent) - 1u) << 23u) + quotient;
    return uintBitsToFloat(((aBits ^ bBits) & 0x80000000u) | magnitude);
}
