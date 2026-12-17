add_executable(TestRuntimeNeuralPackage "${CMAKE_CURRENT_LIST_DIR}/TestRuntimePackage.cpp")
target_link_libraries(TestRuntimeNeuralPackage PRIVATE PrimalNeuralRuntime)
add_test(NAME UnitNeuralRuntimePackage
    COMMAND TestRuntimeNeuralPackage "${fixtures}/PlaneChannel/plane_channel.pnn"
            "${CMAKE_CURRENT_BINARY_DIR}/neural-package-fixture")
