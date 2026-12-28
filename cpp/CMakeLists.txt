cmake_minimum_required(VERSION 3.20)
project(axo_cpp LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

option(AXO_BUILD_TESTS "Build C++ unit tests" ON)
option(AXO_NATIVE_ARCH "Enable -march=native for local non-MSVC builds" OFF)
option(AXO_ENABLE_SANITIZERS "Enable AddressSanitizer and UndefinedBehaviorSanitizer" OFF)

find_package(Threads REQUIRED)
find_package(Eigen3 3.3 QUIET NO_MODULE)

if(Eigen3_FOUND)
  message(STATUS "Using installed Eigen3: ${EIGEN3_VERSION_STRING}")
  set(AXO_EIGEN_TARGET Eigen3::Eigen)
else()
  include(FetchContent)
  FetchContent_Declare(
    Eigen
    GIT_REPOSITORY https://gitlab.com/libeigen/eigen.git
    GIT_TAG 3.4.0
    GIT_SHALLOW TRUE
  )
  set(EIGEN_BUILD_DOC OFF CACHE BOOL "" FORCE)
  set(BUILD_TESTING OFF CACHE BOOL "" FORCE)
  FetchContent_MakeAvailable(Eigen)
  set(AXO_EIGEN_TARGET "")
endif()

function(axo_apply_warnings target)
  target_compile_options(${target} PRIVATE
    $<$<CXX_COMPILER_ID:MSVC>:/W4 /permissive- /EHsc>
    $<$<NOT:$<CXX_COMPILER_ID:MSVC>>:-Wall -Wextra -Wpedantic -O3>
  )
  if(AXO_NATIVE_ARCH AND NOT MSVC)
    target_compile_options(${target} PRIVATE -march=native)
  endif()
  if(AXO_ENABLE_SANITIZERS AND NOT MSVC)
    target_compile_options(${target} PRIVATE -fsanitize=address,undefined -fno-omit-frame-pointer -O1 -g)
    target_link_options(${target} PRIVATE -fsanitize=address,undefined)
  endif()
endfunction()

add_library(axo_core STATIC
  src/transforms.cpp
  src/anomaly_detector.cpp
)
target_include_directories(axo_core PUBLIC
  ${CMAKE_CURRENT_SOURCE_DIR}/include
)
if(AXO_EIGEN_TARGET)
  target_link_libraries(axo_core PUBLIC ${AXO_EIGEN_TARGET})
else()
  target_include_directories(axo_core PUBLIC ${eigen_SOURCE_DIR})
endif()
axo_apply_warnings(axo_core)

add_executable(axo_bridge src/bridge_server.cpp)
target_link_libraries(axo_bridge PRIVATE axo_core Threads::Threads)
axo_apply_warnings(axo_bridge)
if(WIN32)
  target_link_libraries(axo_bridge PRIVATE ws2_32)
endif()

if(AXO_BUILD_TESTS)
  enable_testing()
  add_executable(axo_tests tests/axo_tests.cpp)
  target_link_libraries(axo_tests PRIVATE axo_core Threads::Threads)
  axo_apply_warnings(axo_tests)
  add_test(NAME axo_unit_tests COMMAND axo_tests)
endif()
