#pragma once
#include <cmath>

namespace geo {

/// A point or direction in space.
class Vec3 {
 public:
  Vec3(double x, double y, double z);
  double dot(const Vec3& o) const;
  double norm() const { return std::sqrt(dot(*this)); }

  double x, y, z;
};

double length(const Vec3& v);
double length(double x, double y);

}  // namespace geo
