#include <cstdint>
#include <cstdlib>
#include <cstdio>
#include <string_view>

extern "C" std::int32_t neural_mlx_api_version() {
    return std::getenv("PRIMAL_TEST_MLX_BAD_VERSION") ? 9 : 1;
}

extern "C" void* neural_fg_create(const char* path, char* error, std::int32_t length) {
    if (std::string_view(path) == "public-fixture") return new int(1);
    std::snprintf(error, length, "fixture weights missing");
    return nullptr;
}

extern "C" void neural_fg_destroy(void* model) {
    delete static_cast<int*>(model);
}

extern "C" std::int32_t neural_fg_interpolate(void*, const float* a, const float* b,
                                              std::int32_t width, std::int32_t height,
                                              float phase, float* output, char* error,
                                              std::int32_t length) {
    if (phase < 0 || phase > 1) {
        std::snprintf(error, length, "phase outside range");
        return 1;
    }
    for (int i = 0; i < 3 * width * height; ++i) output[i] = a[i] * (1 - phase) + b[i] * phase;
    return 0;
}
