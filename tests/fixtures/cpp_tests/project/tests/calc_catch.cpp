#include "catch_amalgamated.hpp"
#include "calc.h"

TEST_CASE("adds two numbers", "[calc]") {
    REQUIRE(add(2, 3) == 5);
}

TEST_CASE("divides by zero", "[calc][!throws]") {
    SECTION("throws") {
        REQUIRE_THROWS(divide(1, 0));
    }
    SECTION("wrong on purpose") {
        CHECK(divide(9, 3) == 4);
    }
}

TEST_CASE("hidden test", "[.]") {
    REQUIRE(true);
}

TEST_CASE("skips for now") {
    SKIP("not today");
}

TEST_CASE("throws unexpectedly") {
    CHECK(divide(1, 0) == 1);
}
