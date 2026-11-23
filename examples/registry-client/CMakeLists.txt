cmake_minimum_required(VERSION 3.16)
project(registry_client LANGUAGES C CXX)
find_package(InterleaveHarness 0.1 CONFIG REQUIRED)
find_package(Python3 REQUIRED COMPONENTS Interpreter)
execute_process(COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/fetch_upstream.py" --check
    RESULT_VARIABLE source_result)
if(NOT source_result EQUAL 0)
    message(FATAL_ERROR "Run python3 fetch_upstream.py to populate the pinned source cache")
endif()
add_custom_target(verify-upstream
    COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/fetch_upstream.py" --check)
foreach(revision before after)
    if(revision STREQUAL "before")
        set(variant faulty)
    else()
        set(variant fixed)
    endif()
    set(score_root "${CMAKE_CURRENT_SOURCE_DIR}/upstream/${revision}")
    set(component "${score_root}/score/mw/com/impl/bindings/lola/rollback_synchronization.cpp")
    interleave_add_application(interleave-process-${revision}
        NAME standalone-registry-client VARIANT "${variant}" PROFILES registry
        SOURCES registry.cpp "${component}"
        PROVENANCE_FILES upstream.json fetch_upstream.py
            "${score_root}/score/mw/com/impl/bindings/lola/rollback_synchronization.h"
            "${score_root}/LICENSE" "${score_root}/NOTICE"
            adapters/score/assert.hpp
            adapters/score/mw/com/impl/bindings/lola/skeleton_instance_identifier.h)
    add_dependencies(interleave-process-${revision} verify-upstream)
    target_include_directories(interleave-process-${revision} PRIVATE adapters "${score_root}")
    target_compile_options(interleave-process-${revision} PRIVATE -Wall -Wextra -Werror)
endforeach()
