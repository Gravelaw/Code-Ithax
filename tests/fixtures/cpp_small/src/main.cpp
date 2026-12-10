#include <cstdio>

#include "geo/vec.hpp"
#include "shapes.hpp"

namespace {

double unit_area() {
  shapes::Circle c(1.0);
  return c.area();
}

}  // namespace

int main() {
  geo::Vec3 v(3.0, 4.0, 0.0);
  std::printf("%f %f\n", v.norm(), unit_area());
  return geo::length(v) > 4.0 ? 0 : 1;
}
