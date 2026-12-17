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

# SoftBody SB1 — cloth cook (K01 subset); no GPU / no world required.
add_executable(TestSoftBodyCook TestSoftBodyCook.cpp)
target_include_directories(TestSoftBodyCook PRIVATE
    ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/Engine ${CMAKE_SOURCE_DIR}/Engine/Common)
target_link_libraries(TestSoftBodyCook PRIVATE Engine)
add_test(NAME UnitSoftBodyCook COMMAND TestSoftBodyCook)

# SoftBody SB1 — world create/step/wind/snapshot (K02/K03 lite).
add_executable(TestSoftBodyWorld TestSoftBodyWorld.cpp)
target_include_directories(TestSoftBodyWorld PRIVATE
    ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/Engine ${CMAKE_SOURCE_DIR}/Engine/Common)
target_link_libraries(TestSoftBodyWorld PRIVATE Engine)
add_test(NAME UnitSoftBodyWorld COMMAND TestSoftBodyWorld)

# SoftBody SB1 — lifecycle reset/stale handles (L01) + ray excludes soft (K07).
add_executable(TestSoftBodyLifecycle TestSoftBodyLifecycle.cpp)
target_include_directories(TestSoftBodyLifecycle PRIVATE
    ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/Engine ${CMAKE_SOURCE_DIR}/Engine/Common)
target_link_libraries(TestSoftBodyLifecycle PRIVATE Engine)
add_test(NAME UnitSoftBodyLifecycle COMMAND TestSoftBodyLifecycle)

# SoftBody SB1 — RuntimeClock host stepping (K08 lite).
add_executable(TestSoftBodyClock TestSoftBodyClock.cpp)
target_include_directories(TestSoftBodyClock PRIVATE
    ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/Engine ${CMAKE_SOURCE_DIR}/Engine/Common)
target_link_libraries(TestSoftBodyClock PRIVATE Engine)
add_test(NAME UnitSoftBodyClock COMMAND TestSoftBodyClock)

# SoftBody SB1 — single vs multi-thread pose stability (K09 lite).
add_executable(TestSoftBodyThreads TestSoftBodyThreads.cpp)
target_include_directories(TestSoftBodyThreads PRIVATE
    ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/Engine ${CMAKE_SOURCE_DIR}/Engine/Common)
target_link_libraries(TestSoftBodyThreads PRIVATE Engine)
add_test(NAME UnitSoftBodyThreads COMMAND TestSoftBodyThreads)

# SoftBody SB2 — DeformationFrame CPU pack/replay (R01 lite); no GPU.
add_executable(TestSoftBodyDeformFrame TestSoftBodyDeformFrame.cpp)
target_include_directories(TestSoftBodyDeformFrame PRIVATE
    ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/Engine ${CMAKE_SOURCE_DIR}/Engine/Common)
target_link_libraries(TestSoftBodyDeformFrame PRIVATE Engine)
add_test(NAME UnitSoftBodyDeformFrame COMMAND TestSoftBodyDeformFrame)

# SoftBody SB3 — ABI V1 size/offset locks + POD field round-trip (A01 lite).
add_executable(TestSoftBodyAbi TestSoftBodyAbi.cpp)
target_include_directories(TestSoftBodyAbi PRIVATE
    ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/Engine ${CMAKE_SOURCE_DIR}/Engine/Common)
target_link_libraries(TestSoftBodyAbi PRIVATE Engine)
add_test(NAME UnitSoftBodyAbi COMMAND TestSoftBodyAbi)

# SoftBody SB4 — P01 lite empty-field CPU step probe (soft OFF or soft ON no instances).
add_executable(TestSoftBodyCpuBaseline TestSoftBodyCpuBaseline.cpp)
target_include_directories(TestSoftBodyCpuBaseline PRIVATE
    ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/Engine ${CMAKE_SOURCE_DIR}/Engine/Common)
target_link_libraries(TestSoftBodyCpuBaseline PRIVATE Engine)
add_test(NAME UnitSoftBodyCpuBaseline COMMAND TestSoftBodyCpuBaseline)

# SoftBody SB4 — P02 lite 4-cloth static/replay/solve/full_cpu timings (soft ON).
add_executable(TestSoftBodyCpuP02 TestSoftBodyCpuP02.cpp)
target_include_directories(TestSoftBodyCpuP02 PRIVATE
    ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/Engine ${CMAKE_SOURCE_DIR}/Engine/Common)
target_link_libraries(TestSoftBodyCpuP02 PRIVATE Engine)
add_test(NAME UnitSoftBodyCpuP02 COMMAND TestSoftBodyCpuP02)

# SoftBody SB4 — P03 lite capacity ladder / dense contact / quota reject (soft ON).
add_executable(TestSoftBodyCpuP03 TestSoftBodyCpuP03.cpp)
target_include_directories(TestSoftBodyCpuP03 PRIVATE
    ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/Engine ${CMAKE_SOURCE_DIR}/Engine/Common)
target_link_libraries(TestSoftBodyCpuP03 PRIVATE Engine)
add_test(NAME UnitSoftBodyCpuP03 COMMAND TestSoftBodyCpuP03)

# SoftBody SB4 — P04 lite soak / pause / reset / reload stress (soft ON).
add_executable(TestSoftBodyCpuP04 TestSoftBodyCpuP04.cpp)
target_include_directories(TestSoftBodyCpuP04 PRIVATE
    ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/Engine ${CMAKE_SOURCE_DIR}/Engine/Common)
target_link_libraries(TestSoftBodyCpuP04 PRIVATE Engine)
add_test(NAME UnitSoftBodyCpuP04 COMMAND TestSoftBodyCpuP04)

# SoftBody SB5 — V01 lite closed-shell topology / volume pre-create gates (no world).
add_executable(TestSoftBodyVolumeV01 TestSoftBodyVolumeV01.cpp)
target_include_directories(TestSoftBodyVolumeV01 PRIVATE
    ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/Engine ${CMAKE_SOURCE_DIR}/Engine/Common)
target_link_libraries(TestSoftBodyVolumeV01 PRIVATE Engine)
add_test(NAME UnitSoftBodyVolumeV01 COMMAND TestSoftBodyVolumeV01)

# SoftBody SB5 — V01 lite pressure nRT expand ordering + open-shell reject (soft ON).
add_executable(TestSoftBodyVolumePressure TestSoftBodyVolumePressure.cpp)
target_include_directories(TestSoftBodyVolumePressure PRIVATE
    ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/Engine ${CMAKE_SOURCE_DIR}/Engine/Common)
target_link_libraries(TestSoftBodyVolumePressure PRIVATE Engine)
add_test(NAME UnitSoftBodyVolumePressure COMMAND TestSoftBodyVolumePressure)

# SoftBody SB5 — V02 lite tet cube compress/release + independent det/6 volumes (soft ON).
add_executable(TestSoftBodyVolumeV02 TestSoftBodyVolumeV02.cpp)
target_include_directories(TestSoftBodyVolumeV02 PRIVATE
    ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/Engine ${CMAKE_SOURCE_DIR}/Engine/Common)
target_link_libraries(TestSoftBodyVolumeV02 PRIVATE Engine)
add_test(NAME UnitSoftBodyVolumeV02 COMMAND TestSoftBodyVolumeV02)

# SoftBody SB6 — C01 lite skinned cape attach track + hem lag (soft ON).
add_executable(TestSoftBodySkinnedC01 TestSoftBodySkinnedC01.cpp)
target_include_directories(TestSoftBodySkinnedC01 PRIVATE
    ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/Engine ${CMAKE_SOURCE_DIR}/Engine/Common)
target_link_libraries(TestSoftBodySkinnedC01 PRIVATE Engine)
add_test(NAME UnitSoftBodySkinnedC01 COMMAND TestSoftBodySkinnedC01)

# SoftBody SB6 — C02 lite proxy sphere/capsule signed-distance penetration gates (soft ON).
add_executable(TestSoftBodySkinnedC02 TestSoftBodySkinnedC02.cpp)
target_include_directories(TestSoftBodySkinnedC02 PRIVATE
    ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/Engine ${CMAKE_SOURCE_DIR}/Engine/Common)
target_link_libraries(TestSoftBodySkinnedC02 PRIVATE Engine)
add_test(NAME UnitSoftBodySkinnedC02 COMMAND TestSoftBodySkinnedC02)

# SoftBody SB7 — X01 lite rope catenary + release floor contact (soft ON).
add_executable(TestSoftBodyRopeX01 TestSoftBodyRopeX01.cpp)
target_include_directories(TestSoftBodyRopeX01 PRIVATE
    ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/Engine ${CMAKE_SOURCE_DIR}/Engine/Common)
target_link_libraries(TestSoftBodyRopeX01 PRIVATE Engine)
add_test(NAME UnitSoftBodyRopeX01 COMMAND TestSoftBodyRopeX01)
