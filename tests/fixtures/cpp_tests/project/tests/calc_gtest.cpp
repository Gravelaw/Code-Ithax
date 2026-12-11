#include <gtest/gtest.h>
#include "calc.h"

TEST(Calc, Adds) {
    EXPECT_EQ(add(2, 3), 5);
}

TEST(Calc, DividesBadly) {
    EXPECT_EQ(divide(7, 2), 4);
}

TEST(Calc, DISABLED_Later) {
    EXPECT_EQ(add(1, 1), 2);
}

TEST(Calc, Skips) {
    GTEST_SKIP() << "not today";
}

class Fixture : public ::testing::TestWithParam<int> {};
TEST_P(Fixture, Positive) {
    EXPECT_GT(add(GetParam(), 1), 0);
}
INSTANTIATE_TEST_SUITE_P(Small, Fixture, ::testing::Values(1, 2));

TEST(Calc, Throws) {
    EXPECT_EQ(divide(1, 0), 1);
}
