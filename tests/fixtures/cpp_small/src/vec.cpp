#include "geo/vec.hpp"

namespace geo {

Vec3::Vec3(double x, double y, double z) : x(x), y(y), z(z) {}

double Vec3::dot(const Vec3& o) const { return x * o.x + y * o.y + z * o.z; }

double length(const Vec3& v) { return v.norm(); }

double length(double x, double y) { return length(Vec3{x, y, 0.0}); }

}  // namespace geo
