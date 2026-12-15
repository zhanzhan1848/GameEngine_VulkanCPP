cmake_minimum_required(VERSION 3.22)

if(CMAKE_SOURCE_DIR STREQUAL CMAKE_CURRENT_SOURCE_DIR)
    project(PrimalNeuralChannelTool LANGUAGES CXX)
    add_subdirectory("../../Engine/Neural" Neural)
endif()

add_library(PrimalNeuralChannel STATIC PlaneChannel.cpp)
target_link_libraries(PrimalNeuralChannel PUBLIC PrimalNeuralRuntime)
target_include_directories(PrimalNeuralChannel PUBLIC "${CMAKE_CURRENT_SOURCE_DIR}")
primal_neural_precise_fp(PrimalNeuralChannel)

add_executable(neural-channel main.cpp)
target_link_libraries(neural-channel PRIVATE PrimalNeuralChannel)
