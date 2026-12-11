#include <catch2/catch_test_macros.hpp>

#include "calc.h"

TEST_CASE("adds") { REQUIRE(add(1, 2) == 3); }

TEST_CASE("subs") { REQUIRE(sub(2, 1) == 2); }

TEST_CASE("later") {
  SKIP("on purpose");
  REQUIRE(add(0, 0) == 0);
}
