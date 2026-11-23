cmake_minimum_required(VERSION 3.16)
project(interleave VERSION 0.1.0 LANGUAGES C CXX)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
find_package(Threads REQUIRED)
find_package(Python3 REQUIRED COMPONENTS Interpreter)
include(GNUInstallDirs)
include(CMakePackageConfigHelpers)
add_library(interleave-harness STATIC native/process/runner.cpp)
set_target_properties(interleave-harness PROPERTIES EXPORT_NAME harness)
target_compile_features(interleave-harness PUBLIC cxx_std_17)
target_include_directories(interleave-harness PUBLIC
    "$<BUILD_INTERFACE:${CMAKE_SOURCE_DIR}/native/process>"
    "$<INSTALL_INTERFACE:${CMAKE_INSTALL_INCLUDEDIR}>")
target_include_directories(interleave-harness SYSTEM PRIVATE "${CMAKE_SOURCE_DIR}/.cache/json/single_include")
target_link_libraries(interleave-harness PUBLIC Threads::Threads)
target_compile_options(interleave-harness PRIVATE -Wall -Wextra -Werror)
set(harness_manifest "${CMAKE_BINARY_DIR}/generated/harness-manifest.json")
execute_process(COMMAND "${Python3_EXECUTABLE}" "${CMAKE_SOURCE_DIR}/tools/build_harness_manifest.py" "${harness_manifest}"
    RESULT_VARIABLE harness_manifest_result)
if(NOT harness_manifest_result EQUAL 0)
    message(FATAL_ERROR "Harness manifest generation failed")
endif()
add_custom_target(harness-metadata
    COMMAND "${Python3_EXECUTABLE}" "${CMAKE_SOURCE_DIR}/tools/build_harness_manifest.py" "${harness_manifest}")
add_dependencies(interleave-harness harness-metadata)
install(TARGETS interleave-harness EXPORT InterleaveHarnessTargets ARCHIVE DESTINATION "${CMAKE_INSTALL_LIBDIR}")
install(FILES native/process/harness.hpp native/process/protocol.hpp native/process/state.hpp
    DESTINATION "${CMAKE_INSTALL_INCLUDEDIR}/interleave")
install(FILES "${harness_manifest}" LICENSE DESTINATION "${CMAKE_INSTALL_DATADIR}/interleave-harness")
install(FILES .cache/json/LICENSE.MIT DESTINATION "${CMAKE_INSTALL_DATADIR}/interleave-harness" RENAME JSON-LICENSE.MIT)
install(FILES cmake/InterleaveApplication.cmake cmake/application_main.cpp.in tools/application_metadata.py
    cmake/qnx-x86_64.cmake
    DESTINATION "${CMAKE_INSTALL_DATADIR}/interleave-harness")
set(package_dir "${CMAKE_INSTALL_LIBDIR}/cmake/InterleaveHarness")
configure_package_config_file(cmake/InterleaveHarnessConfig.cmake.in
    "${CMAKE_BINARY_DIR}/InterleaveHarnessConfig.cmake" INSTALL_DESTINATION "${package_dir}"
    PATH_VARS CMAKE_INSTALL_DATADIR)
write_basic_package_version_file("${CMAKE_BINARY_DIR}/InterleaveHarnessConfigVersion.cmake"
    VERSION "${PROJECT_VERSION}" COMPATIBILITY SameMinorVersion)
install(EXPORT InterleaveHarnessTargets NAMESPACE interleave:: DESTINATION "${package_dir}")
install(FILES "${CMAKE_BINARY_DIR}/InterleaveHarnessConfig.cmake"
    "${CMAKE_BINARY_DIR}/InterleaveHarnessConfigVersion.cmake" DESTINATION "${package_dir}")
add_custom_target(verify-score
    COMMAND "${Python3_EXECUTABLE}" "${CMAKE_SOURCE_DIR}/tools/fetch_dependencies.py" --check
    WORKING_DIRECTORY "${CMAKE_SOURCE_DIR}")
add_dependencies(interleave-harness verify-score)
set(metadata "${CMAKE_BINARY_DIR}/generated/build_metadata.hpp")
execute_process(COMMAND "${Python3_EXECUTABLE}" "${CMAKE_SOURCE_DIR}/tools/build_metadata.py" "${metadata}"
    RESULT_VARIABLE metadata_result)
if(NOT metadata_result EQUAL 0)
    message(FATAL_ERROR "Source manifest generation failed")
endif()
file(WRITE "${CMAKE_BINARY_DIR}/target-platform.json"
    "{\"schema_version\":1,\"system\":\"${CMAKE_SYSTEM_NAME}\",\"architecture\":\"${CMAKE_SYSTEM_PROCESSOR}\"}\n")
add_custom_target(build-metadata
    COMMAND "${Python3_EXECUTABLE}" "${CMAKE_SOURCE_DIR}/tools/build_metadata.py" "${metadata}")
add_executable(interleave-control-probe native/process/control_probe.cpp)
add_dependencies(interleave-control-probe verify-score)
target_include_directories(interleave-control-probe SYSTEM PRIVATE "${CMAKE_SOURCE_DIR}/.cache/json/single_include")
target_link_libraries(interleave-control-probe PRIVATE Threads::Threads)
target_compile_options(interleave-control-probe PRIVATE -Wall -Wextra -Werror)

foreach(variant before after)
    set(score_root "${CMAKE_SOURCE_DIR}/.cache/score/${variant}")
    set(registry "score/mw/com/impl/bindings/lola/rollback_synchronization.cpp")
    if(NOT EXISTS "${score_root}/${registry}" OR NOT EXISTS "${CMAKE_SOURCE_DIR}/.cache/json/single_include/nlohmann/json.hpp")
        message(FATAL_ERROR "Run python3 tools/fetch_dependencies.py before configuring")
    endif()
    add_executable(interleave-process-${variant} native/process/default_application.cpp "${score_root}/${registry}")
    add_dependencies(interleave-process-${variant} verify-score build-metadata)
    target_include_directories(interleave-process-${variant} PRIVATE
        benchmarks/score/adapters "${score_root}" "${CMAKE_BINARY_DIR}/generated")
    target_include_directories(interleave-process-${variant} SYSTEM PRIVATE "${CMAKE_SOURCE_DIR}/.cache/json/single_include")
    target_link_libraries(interleave-process-${variant} PRIVATE interleave-harness)
    target_compile_options(interleave-process-${variant} PRIVATE -Wall -Wextra -Werror)
    if(variant STREQUAL "after")
        target_compile_definitions(interleave-process-${variant} PRIVATE FIXED_REVISION)
    endif()
endforeach()

if(CMAKE_SYSTEM_NAME STREQUAL "QNX")
    add_executable(interleave-checkpoint-probe native/qnx/checkpoint_probe.c native/qnx/checkpoint.c)
    target_link_libraries(interleave-checkpoint-probe PRIVATE Threads::Threads)
    target_compile_options(interleave-checkpoint-probe PRIVATE -Wall -Wextra -Werror)
else()
    foreach(variant before after)
        set(score_root "${CMAKE_SOURCE_DIR}/.cache/score/${variant}")
        set(registry "score/mw/com/impl/bindings/lola/rollback_synchronization.cpp")
        if(NOT EXISTS "${score_root}/${registry}")
            message(FATAL_ERROR "Run python3 tools/fetch_score.py before configuring")
        endif()
        add_executable(interleave-trial-${variant} native/host/trial.cpp "${score_root}/${registry}")
        add_dependencies(interleave-trial-${variant} verify-score)
        target_include_directories(interleave-trial-${variant} PRIVATE benchmarks/score/adapters "${score_root}")
        target_link_libraries(interleave-trial-${variant} PRIVATE Threads::Threads)
        target_compile_options(interleave-trial-${variant} PRIVATE -Wall -Wextra -Werror)
        if(variant STREQUAL "after")
            target_compile_definitions(interleave-trial-${variant} PRIVATE FIXED_REVISION)
        endif()
    endforeach()
endif()

