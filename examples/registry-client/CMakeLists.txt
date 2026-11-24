cmake_minimum_required(VERSION 3.16)
project(registry_client LANGUAGES C CXX)
set(INTERLEAVE_CLIENT_BINARY_PREFIX "interleave-process" CACHE STRING "Standalone executable name prefix")
string(LENGTH "${INTERLEAVE_CLIENT_BINARY_PREFIX}" prefix_length)
if(NOT INTERLEAVE_CLIENT_BINARY_PREFIX MATCHES "^[A-Za-z0-9][A-Za-z0-9_.-]*$" OR prefix_length GREATER 110)
    message(FATAL_ERROR "Use a short executable basename prefix without path separators or shell syntax")
endif()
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
    interleave_add_application(${INTERLEAVE_CLIENT_BINARY_PREFIX}-${revision}
        NAME standalone-registry-client VARIANT "${variant}" PROFILES registry
        SOURCES registry.cpp "${component}"
        PROVENANCE_FILES upstream.json fetch_upstream.py
            "${score_root}/score/mw/com/impl/bindings/lola/rollback_synchronization.h"
            "${score_root}/LICENSE" "${score_root}/NOTICE"
            adapters/score/assert.hpp
            adapters/score/mw/com/impl/bindings/lola/skeleton_instance_identifier.h)
    add_dependencies(${INTERLEAVE_CLIENT_BINARY_PREFIX}-${revision} verify-upstream)
    target_include_directories(${INTERLEAVE_CLIENT_BINARY_PREFIX}-${revision} PRIVATE adapters "${score_root}")
    target_compile_options(${INTERLEAVE_CLIENT_BINARY_PREFIX}-${revision} PRIVATE -Wall -Wextra -Werror)
endforeach()
