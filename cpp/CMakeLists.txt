cmake_minimum_required(VERSION 3.20)
project(axo_cpp LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

include(FetchContent)
FetchContent_Declare(
  Eigen
  GIT_REPOSITORY https://gitlab.com/libeigen/eigen.git
  GIT_TAG 3.4.0
)
set(EIGEN_BUILD_DOC OFF CACHE BOOL "" FORCE)
set(BUILD_TESTING OFF CACHE BOOL "" FORCE)
FetchContent_MakeAvailable(Eigen)

add_library(axo_core STATIC
  src/transforms.cpp
  src/anomaly_detector.cpp
)
target_include_directories(axo_core PUBLIC
  ${CMAKE_CURRENT_SOURCE_DIR}/include
  ${eigen_SOURCE_DIR}
)
target_compile_options(axo_core PRIVATE
  $<$<CXX_COMPILER_ID:MSVC>:/W4 /permissive->
  $<$<NOT:$<CXX_COMPILER_ID:MSVC>>:-Wall -Wextra -Wpedantic -O3>
)

add_executable(axo_bridge src/bridge_server.cpp)
target_link_libraries(axo_bridge PRIVATE axo_core)
target_compile_options(axo_bridge PRIVATE
  $<$<CXX_COMPILER_ID:MSVC>:/W4 /permissive->
  $<$<NOT:$<CXX_COMPILER_ID:MSVC>>:-Wall -Wextra -Wpedantic -O3>
)
if(NOT MSVC)
  target_compile_options(axo_bridge PRIVATE -march=native)
  target_compile_options(axo_core PRIVATE -march=native)
endif()

if(WIN32)
  target_link_libraries(axo_bridge PRIVATE ws2_32)
endif()
