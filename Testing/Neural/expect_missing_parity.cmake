execute_process(COMMAND "${test}" "${fixtures}"
    RESULT_VARIABLE result OUTPUT_VARIABLE output ERROR_VARIABLE errors)
message("${output}${errors}")
if(NOT result STREQUAL "1" OR
   NOT output MATCHES "\\[parity\\] n=64" OR
   NOT errors MATCHES "missing or empty fixture denoiser_parity.bin" OR
   output MATCHES "\\[conv parity\\]")
    message(FATAL_ERROR "Expected the MLP parity check to run and the missing conv fixture to fail")
endif()
