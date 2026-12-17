get_filename_component(neural_test_root "${CMAKE_CURRENT_LIST_DIR}/../../.." ABSOLUTE)
add_executable(TestNeuralSession "${CMAKE_CURRENT_LIST_DIR}/TestNeuralSession.cpp")
target_link_libraries(TestNeuralSession PRIVATE PrimalNeuralCPU)
primal_neural_precise_fp(TestNeuralSession)
add_test(NAME UnitNeuralSession COMMAND TestNeuralSession
    "${neural_test_root}/EngineTest/assets/Neural")
