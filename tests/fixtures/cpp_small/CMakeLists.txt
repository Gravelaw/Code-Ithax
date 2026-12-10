cmake_minimum_required(VERSION 3.20)
project(cpp_small CXX)
add_executable(cpp_small src/main.cpp src/vec.cpp)
target_include_directories(cpp_small PRIVATE include)
