cmake_minimum_required(VERSION 3.20)
project(vision_ort_infer CXX)
# WP-VIS-002: C++ ONNX Runtime inference for the Vision ONNX ModelPackages.
# Configure with -DORT_ROOT=<extracted onnxruntime-linux-x64-<version>>.
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
if(NOT ORT_ROOT)
  message(FATAL_ERROR "ORT_ROOT must point to an extracted ONNX Runtime C++ release")
endif()
add_executable(ort_infer main.cpp)
target_include_directories(ort_infer PRIVATE ${ORT_ROOT}/include)
target_link_libraries(ort_infer PRIVATE ${ORT_ROOT}/lib/libonnxruntime.so)
set_target_properties(ort_infer PROPERTIES BUILD_RPATH ${ORT_ROOT}/lib)
target_compile_options(ort_infer PRIVATE -O2 -Wall -Wextra -Werror)
