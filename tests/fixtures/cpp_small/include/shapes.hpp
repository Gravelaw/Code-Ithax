#pragma once
#include "geo/vec.hpp"

namespace shapes {

constexpr double kPi = 3.14159;

class Shape {
 public:
  virtual ~Shape() = default;
  virtual double area() const = 0;
};

class Circle : public Shape {
 public:
  explicit Circle(double r) : r_(r) {}
  double area() const override { return kPi * square(r_); }

 private:
  static double square(double v) { return v * v; }
  double r_;
};

}  // namespace shapes
