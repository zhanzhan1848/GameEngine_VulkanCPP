add_subdirectory("${primal_root}/Tools/NeuralChannel" NeuralChannel)

add_executable(TestNeuralChannel
    "${primal_root}/EngineTest/UnitTests/Neural/TestNeuralChannel.cpp")
target_link_libraries(TestNeuralChannel PRIVATE PrimalNeuralChannel PrimalNeuralCPU)
primal_neural_precise_fp(TestNeuralChannel)
add_test(NAME UnitNeuralChannel COMMAND TestNeuralChannel)

find_package(Python3 REQUIRED COMPONENTS Interpreter)
add_test(NAME NeuralChannelReferenceField
    COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_LIST_DIR}/verify_channel_field.py"
            "$<TARGET_FILE:neural-channel>")
add_test(NAME NeuralChannelPinn
    COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_LIST_DIR}/verify_channel_pinn.py"
            "$<TARGET_FILE:neural-channel>"
            "${fixtures}/PlaneChannel/plane_channel.pnn"
            "${fixtures}/PlaneChannel/plane_channel.json")
