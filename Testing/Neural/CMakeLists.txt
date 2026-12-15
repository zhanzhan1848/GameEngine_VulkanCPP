cmake_minimum_required(VERSION 3.22)
project(PrimalNeuralTests LANGUAGES CXX)

enable_testing()
get_filename_component(primal_root "${CMAKE_CURRENT_LIST_DIR}/../.." ABSOLUTE)
set(fixtures "${primal_root}/EngineTest/assets/Neural")

add_executable(TestNeuralWeights
    "${primal_root}/EngineTest/UnitTests/Neural/TestNeuralWeights.cpp"
    "${primal_root}/Engine/Graphics/Neural/NeuralWeights.cpp")
target_include_directories(TestNeuralWeights PRIVATE "${primal_root}")
target_compile_features(TestNeuralWeights PRIVATE cxx_std_20)
if(MSVC)
    target_compile_options(TestNeuralWeights PRIVATE /fp:precise)
else()
    target_compile_options(TestNeuralWeights PRIVATE -fno-fast-math -ffp-contract=off)
endif()

add_test(NAME NeuralLegacyParity COMMAND TestNeuralWeights "${fixtures}")

# Keep every input but denoiser_parity.bin in the isolated fixture directory.
set(incomplete "${CMAKE_CURRENT_BINARY_DIR}/missing-parity")
foreach(name IN ITEMS test_image.pnn test_parity.bin denoiser.pnn)
    configure_file("${fixtures}/${name}" "${incomplete}/${name}" COPYONLY)
endforeach()
add_test(NAME NeuralMissingParity
    COMMAND "${CMAKE_COMMAND}" "-Dtest=$<TARGET_FILE:TestNeuralWeights>"
            "-Dfixtures=${incomplete}" -P "${CMAKE_CURRENT_SOURCE_DIR}/expect_missing_parity.cmake")
