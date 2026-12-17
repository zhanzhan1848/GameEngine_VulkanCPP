# Fluid compute shader products are generated in the build tree so parallel
# configurations never race while writing ignored files into the source tree.
# ShaderRegistry resolves Engine/Graphics/... paths by walking from the process
# working directory and executable directory; the build-tree layout mirrors
# that path under CMAKE_BINARY_DIR.
function(primal_add_fluid_gpu_shaders engine_target)
    if(EMSCRIPTEN OR PRIMAL_IOS)
        return()
    endif()

    if(NOT ENABLE_VULKAN)
        return()
    endif()

    # ShaderRegistry checks this build root before the source tree, so generated
    # SPIR-V is the artifact used by binaries built from this configuration.
    set_source_files_properties(
        "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../Graphics/Utils/ShaderRegistry.cpp"
        PROPERTIES COMPILE_DEFINITIONS
        "PRIMAL_FLUID_GPU_SHADER_BUILD_ROOT=\"${CMAKE_BINARY_DIR}\"")

    find_program(PRIMAL_GLSLANG_VALIDATOR NAMES glslangValidator)
    if(NOT PRIMAL_GLSLANG_VALIDATOR)
        message(STATUS "glslangValidator not found; Vulkan fluid shader generation skipped (Vulkan SDK is not required for CPU builds)")
        return()
    endif()

    find_program(PRIMAL_SPIRV_VAL NAMES spirv-val)

    set(shader_source_root "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../Graphics/Vulkan/Shaders/Fluid")
    set(shader_output_root "${CMAKE_BINARY_DIR}/Engine/Graphics/Vulkan/Shaders/Fluid")
    set(fluid_shader_names
        FluidComposite
        GasStep
        PbfStep
        PbfLargeStep
        SmokeVolumeStep
        OceanSample
        CoupledSphereStep)

    set(shader_outputs)
    foreach(shader_name IN LISTS fluid_shader_names)
        set(shader_source "${shader_source_root}/${shader_name}.comp")
        set(shader_output "${shader_output_root}/${shader_name}.comp.spv")
        if(NOT EXISTS "${shader_source}")
            message(FATAL_ERROR "Fluid Vulkan shader source is missing: ${shader_source}")
        endif()

        set(shader_dependencies "${shader_source}")
        if(shader_name STREQUAL "PbfLargeStep" OR shader_name STREQUAL "CoupledSphereStep")
            list(APPEND shader_dependencies "${shader_source_root}/Binary32.glsl")
        endif()

        if(PRIMAL_SPIRV_VAL)
            add_custom_command(
                OUTPUT "${shader_output}"
                COMMAND "${CMAKE_COMMAND}" -E make_directory "${shader_output_root}"
                COMMAND "${PRIMAL_GLSLANG_VALIDATOR}" --quiet -V
                        --source-entrypoint main -e main "${shader_source}" -o "${shader_output}"
                COMMAND "${PRIMAL_SPIRV_VAL}" "${shader_output}"
                DEPENDS ${shader_dependencies}
                COMMENT "Compiling and validating ${shader_name}.comp for Vulkan"
                VERBATIM)
        else()
            add_custom_command(
                OUTPUT "${shader_output}"
                COMMAND "${CMAKE_COMMAND}" -E make_directory "${shader_output_root}"
                COMMAND "${PRIMAL_GLSLANG_VALIDATOR}" --quiet -V
                        --source-entrypoint main -e main "${shader_source}" -o "${shader_output}"
                DEPENDS ${shader_dependencies}
                COMMENT "Compiling ${shader_name}.comp for Vulkan"
                VERBATIM)
        endif()
        list(APPEND shader_outputs "${shader_output}")
    endforeach()

    add_custom_target(PrimalFluidGpuShaders DEPENDS ${shader_outputs})
    add_dependencies(${engine_target} PrimalFluidGpuShaders)
    install(FILES ${shader_outputs}
        DESTINATION share/GameEngine_VulkanCPP/Engine/Graphics/Vulkan/Shaders/Fluid)
    message(STATUS "Fluid Vulkan shaders will be generated under ${shader_output_root}")
endfunction()
