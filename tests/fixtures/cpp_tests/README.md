# C++ test reports

`project/` is a small CMake project with GoogleTest and Catch2 tests; `reports/` holds what real runs
of it wrote, read by `tests/unit/test_cpp_test_formats.py`. The tests fail, skip and throw on purpose.

Recorded in `/tmp/cs` (the paths inside the reports) with GoogleTest 1.14 (Ubuntu `libgtest-dev`),
Catch2 3.7.1 (`extras/catch_amalgamated.{hpp,cpp}` copied into `tests/`, not kept here), CMake 3.28,
clang 18 and gcc 13:

```bash
CXX=clang++ cmake -S . -B build -G Ninja -DCMAKE_CXX_FLAGS="-fprofile-instr-generate -fcoverage-mapping"
cmake --build build && cd build
./calc_gtest --gtest_list_tests --gtest_output=json:gtest-list.json
./calc_gtest --gtest_output=json:gtest-run.json
./calc_gtest --gtest_filter=Calc.Adds --gtest_also_run_disabled_tests --gtest_output=json:gtest-one.json
./calc_catch --list-tests --reporter json --verbosity high > catch-list.json
./calc_catch --reporter json::out=catch-run.json
ctest -N --show-only=json-v1 > ctest-list.json; ctest --output-junit ctest-run.xml
LLVM_PROFILE_FILE=adds.profraw ./calc_gtest --gtest_filter=Calc.Adds
llvm-profdata merge -sparse adds.profraw -o adds.profdata
llvm-cov export -format=lcov -instr-profile=adds.profdata ./calc_gtest \
  -sources ../src/calc.cpp ../tests/calc_gtest.cpp > llvm-adds.lcov
# gcc build (-DCMAKE_CXX_FLAGS=--coverage in bgcc/), after ./calc_gtest --gtest_filter=Calc.Adds:
gcov --json-format --stdout CMakeFiles/calc.dir/src/calc.cpp.gcda > gcov-adds.json
```

`tests/unit/test_cpp_test_adapters.py::test_the_fixture_project_for_real` builds and runs this project
when CMake, Ninja, clang with its LLVM tools and GoogleTest are installed and
`CODEITHAX_CATCH2_AMALGAMATED` names a folder with Catch2's `catch_amalgamated.{hpp,cpp}`.
