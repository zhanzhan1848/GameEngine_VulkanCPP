add_library(NeuralMlxFixture MODULE "${CMAKE_CURRENT_LIST_DIR}/MlxFixture.cpp")
target_compile_features(NeuralMlxFixture PRIVATE cxx_std_20)

add_executable(TestMlxShim
    "${CMAKE_CURRENT_LIST_DIR}/TestMlxShim.cpp"
    "${primal_root}/Engine/Graphics/Neural/NeuralFrameGenBackend.cpp"
    "${primal_root}/Engine/Graphics/Neural/NeuralMLXBackend.cpp"
    "${primal_root}/Engine/Graphics/Neural/NeuralNRBackend.cpp")
target_include_directories(TestMlxShim PRIVATE "${primal_root}/Engine")
target_link_libraries(TestMlxShim PRIVATE PrimalNeuralMLX)
add_dependencies(TestMlxShim NeuralMlxFixture)
add_test(NAME NeuralMlxCapabilities COMMAND TestMlxShim "$<TARGET_FILE:NeuralMlxFixture>")
add_executable(CompareDebugReadback "${CMAKE_CURRENT_LIST_DIR}/CompareDebugReadback.cpp")
target_link_libraries(CompareDebugReadback PRIVATE PrimalNeuralCPU)
if(APPLE)
    add_test(NAME NeuralMlxIncompatibleAbi
        COMMAND "${CMAKE_COMMAND}" -E env PRIMAL_TEST_MLX_BAD_VERSION=1
                "$<TARGET_FILE:TestMlxShim>" "$<TARGET_FILE:NeuralMlxFixture>" bad-version)
endif()
