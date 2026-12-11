#include <gtest/gtest.h>

#include "calc.h"

TEST(Calc, Adds) { EXPECT_EQ(add(1, 2), 3); }

TEST(Calc, Subs) { EXPECT_EQ(sub(2, 1), 2) << "on purpose"; }

TEST(Calc, Later) {
  GTEST_SKIP() << "on purpose";
  EXPECT_EQ(add(0, 0), 0);
}
