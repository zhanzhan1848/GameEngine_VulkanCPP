cmake_minimum_required(VERSION 3.22)
if(CMAKE_SOURCE_DIR STREQUAL CMAKE_CURRENT_SOURCE_DIR)
    project(PrimalNeuralMaterial LANGUAGES CXX)
    add_subdirectory("../../Engine/Neural" Neural)
endif()

add_executable(neural-material main.cpp)
target_link_libraries(neural-material PRIVATE PrimalNeuralCPU)
primal_neural_precise_fp(neural-material)
