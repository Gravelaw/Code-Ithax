// A test program without a framework: CTest runs it once per test, naming the check.
#include <cstring>

#include "calc.h"

int main(int argc, char** argv) {
  if (argc < 2) return 2;
  if (std::strcmp(argv[1], "add") == 0) return add(1, 2) == 3 ? 0 : 1;
  if (std::strcmp(argv[1], "sub") == 0) return sub(2, 1) == 2 ? 0 : 1;  // fails on purpose
  if (std::strcmp(argv[1], "later") == 0) return 77;  // skipped on purpose
  return 2;
}
