# PhysicsTests — physics S2 铰链关节单测（无 GPU 依赖）。
add_executable(TestPhysicsJoints TestPhysicsJoints.cpp)
target_include_directories(TestPhysicsJoints PRIVATE
    ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/Engine ${CMAKE_SOURCE_DIR}/Engine/Common)
target_link_libraries(TestPhysicsJoints PRIVATE Engine)
add_test(NAME UnitTestPhysicsJoints COMMAND TestPhysicsJoints)
add_executable(TestPhysicsCharacter TestPhysicsCharacter.cpp)
target_include_directories(TestPhysicsCharacter PRIVATE
    ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/Engine ${CMAKE_SOURCE_DIR}/Engine/Common)
target_link_libraries(TestPhysicsCharacter PRIVATE Engine)
add_test(NAME UnitTestPhysicsCharacter COMMAND TestPhysicsCharacter)

# SoftBody SB0 — compile gate + soft_capabilities() without a world / GPU.
add_executable(TestSoftBodySb0 TestSoftBodySb0.cpp)
target_include_directories(TestSoftBodySb0 PRIVATE
    ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/Engine ${CMAKE_SOURCE_DIR}/Engine/Common)
target_link_libraries(TestSoftBodySb0 PRIVATE Engine)
add_test(NAME UnitSoftBodySb0 COMMAND TestSoftBodySb0)
