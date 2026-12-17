cmake_minimum_required(VERSION 3.22)
project(PrimalNeuralTests LANGUAGES CXX)

enable_testing()
get_filename_component(primal_root "${CMAKE_CURRENT_LIST_DIR}/../.." ABSOLUTE)
set(fixtures "${primal_root}/EngineTest/assets/Neural")

add_subdirectory("${primal_root}/Engine/Neural" Neural)
add_executable(TestNeuralWeights "${primal_root}/EngineTest/UnitTests/Neural/TestNeuralWeights.cpp")
target_include_directories(TestNeuralWeights PRIVATE "${primal_root}")
target_link_libraries(TestNeuralWeights PRIVATE PrimalNeuralCPU)
primal_neural_precise_fp(TestNeuralWeights)
include("${primal_root}/EngineTest/UnitTests/Neural/SessionTest.cmake")

add_test(NAME NeuralLegacyParity COMMAND TestNeuralWeights "${fixtures}")

# Keep every input but denoiser_parity.bin in the isolated fixture directory.
set(incomplete "${CMAKE_CURRENT_BINARY_DIR}/missing-parity")
foreach(name IN ITEMS test_image.pnn test_parity.bin denoiser.pnn)
    configure_file("${fixtures}/${name}" "${incomplete}/${name}" COPYONLY)
endforeach()
add_test(NAME NeuralMissingParity
    COMMAND "${CMAKE_COMMAND}" "-Dtest=$<TARGET_FILE:TestNeuralWeights>"
            "-Dfixtures=${incomplete}" -P "${CMAKE_CURRENT_SOURCE_DIR}/expect_missing_parity.cmake")

option(PRIMAL_TEST_NEURAL_CHANNEL "Build the standalone channel tool and reference tests" OFF)
if(PRIMAL_TEST_NEURAL_CHANNEL)
    include("${CMAKE_CURRENT_LIST_DIR}/ChannelTests.cmake")
endif()

option(PRIMAL_TEST_NEURAL_MLX "Exercise MLX optional loading with a synthetic shim" OFF)
if(PRIMAL_TEST_NEURAL_MLX)
    include("${CMAKE_CURRENT_LIST_DIR}/MlxTests.cmake")
endif()

include("${CMAKE_CURRENT_LIST_DIR}/PackageTests.cmake")

option(PRIMAL_TEST_NEURAL_ASYNC "Exercise bounded neural scheduling" OFF)
if(PRIMAL_TEST_NEURAL_ASYNC)
    include("${CMAKE_CURRENT_LIST_DIR}/AsyncTests.cmake")
endif()

option(PRIMAL_TEST_NEURAL_FORECAST "Exercise step-aligned simulation observations" OFF)
if(PRIMAL_TEST_NEURAL_FORECAST)
    add_executable(TestNeuralForecast TestNeuralForecast.cpp)
    target_link_libraries(TestNeuralForecast PRIVATE PrimalNeuralForecast)
    add_test(NAME UnitNeuralForecast COMMAND TestNeuralForecast)
endif()
