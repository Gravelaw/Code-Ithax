// Helpers for a generated C++ block stub (RUN-01, RUN-04, ADR-63): show a value as type, repr and JSON,
// and write the run's answer to a file. Needs C++17 and only the standard library.
#pragma once
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <exception>
#include <fstream>
#include <iterator>
#include <sstream>
#include <string>
#include <string_view>
#include <type_traits>
#include <typeinfo>
#include <tuple>
#include <utility>
#if defined(__GNUG__)
#include <cxxabi.h>
#endif

namespace codeithax_block {

inline std::string demangle(const char* name) {
#if defined(__GNUG__)
  int status = 0;
  char* out = abi::__cxa_demangle(name, nullptr, nullptr, &status);
  if (status == 0 && out) {
    std::string s(out);
    std::free(out);
    return s;
  }
#endif
  return name;
}

inline std::string quote(std::string_view s) {
  std::string out = "\"";
  for (unsigned char c : s) {
    switch (c) {
      case '"': out += "\\\""; break;
      case '\\': out += "\\\\"; break;
      case '\n': out += "\\n"; break;
      case '\r': out += "\\r"; break;
      case '\t': out += "\\t"; break;
      default:
        if (c < 0x20) {
          char buf[8];
          std::snprintf(buf, sizeof buf, "\\u%04x", c);
          out += buf;
        } else {
          out += static_cast<char>(c);
        }
    }
  }
  return out + "\"";
}

template <class T, class = void>
struct iterable : std::false_type {};
template <class T>
struct iterable<T, std::void_t<decltype(std::begin(std::declval<const T&>())), decltype(std::end(std::declval<const T&>()))>>
    : std::true_type {};
template <class T>
struct is_pair : std::false_type {};
template <class A, class B>
struct is_pair<std::pair<A, B>> : std::true_type {};

template <class T>
constexpr bool stringy = std::is_convertible_v<const T&, std::string_view> && !std::is_same_v<T, std::nullptr_t>;

// repr: how the value reads; json: set only while the value is a JSON value that reads back the same.
template <class T>
std::string show(const T& v, bool& json, int depth = 0) {
  if (depth > 50) {
    json = false;
    return "...";
  }
  if constexpr (std::is_same_v<T, bool>) {
    return v ? "true" : "false";
  } else if constexpr (std::is_same_v<T, std::nullptr_t>) {
    return "null";
  } else if constexpr (std::is_same_v<T, char>) {
    json = false;
    return quote(std::string(1, v));
  } else if constexpr (std::is_arithmetic_v<T>) {
    std::ostringstream os;
    if constexpr (std::is_floating_point_v<T>) {
      if (!std::isfinite(v)) json = false;
      os.precision(17);
    }
    os << +v;
    return os.str();
  } else if constexpr (stringy<T>) {
    if constexpr (std::is_pointer_v<T>) {
      if (v == nullptr) return "null";  // a null C string reads as null, never as text
    }
    return quote(std::string_view(v));
  } else if constexpr (is_pair<T>::value) {
    json = false;
    return "(" + show(v.first, json, depth + 1) + ", " + show(v.second, json, depth + 1) + ")";
  } else if constexpr (iterable<T>::value) {
    std::string out = "[";
    bool first = true;
    for (const auto& x : v) {
      if (!first) out += ", ";
      first = false;
      out += show(x, json, depth + 1);
    }
    return out + "]";
  } else {
    json = false;
    return "<" + demangle(typeid(T).name()) + ">";
  }
}

class Answer {
 public:
  explicit Answer(const char* path) : path_(path) {}

  template <class F>
  void returned(F&& f) {
    using R = decltype(f());
    if constexpr (std::is_void_v<R>) {
      f();
      text_ = R"({"status": "returned", "value": {"type": "void", "repr": "void"}})";
    } else {
      decltype(auto) got = f();
      using T = std::remove_cv_t<std::remove_reference_t<decltype(got)>>;
      bool json = true;
      std::string repr = show(static_cast<const T&>(got), json);
      std::string type = demangle(typeid(T).name());
      text_ = "{\"status\": \"returned\", \"value\": {\"type\": " + quote(type) + ", \"repr\": " +
              quote(repr.substr(0, 10000)) + (json && repr.size() <= 100000 ? ", \"json\": " + repr : "") + "}}";
    }
  }

  void raised(const char* phase, const std::string& type, const std::string& message) {
    text_ = std::string("{\"status\": \"raised\", \"error\": {\"phase\": ") + quote(phase) + ", \"type\": " +
            quote(type) + ", \"message\": " + quote(message.substr(0, 10000)) + ", \"traceback\": \"\"}}";
  }

  [[noreturn]] void finish() {
    std::fflush(stdout);
    std::fflush(stderr);
    std::ofstream(path_) << text_;
    std::_Exit(0);  // the answer is written: a thread or static destructor never holds the run open
  }

 private:
  const char* path_;
  std::string text_ = R"({"status": "crashed"})";
};

// The parameter types of a function or member function pointer, so arguments are declared with types
// as the compiler resolved them in the block's own scope (a namespace's or class's own type names).
template <class F>
struct fn;
template <class R, class... A>
struct fn<R (*)(A...)> { using args = std::tuple<A...>; };
template <class R, class... A>
struct fn<R (*)(A...) noexcept> { using args = std::tuple<A...>; };
template <class R, class... A>
struct fn<R (*)(A..., ...)> { using args = std::tuple<A...>; };
template <class R, class... A>
struct fn<R (*)(A..., ...) noexcept> { using args = std::tuple<A...>; };
#define CODEITHAX_BLOCK_MEMBER(QUALS)                       \
  template <class R, class C, class... A>                  \
  struct fn<R (C::*)(A...) QUALS> { using args = std::tuple<A...>; }; \
  template <class R, class C, class... A>                  \
  struct fn<R (C::*)(A...) QUALS noexcept> { using args = std::tuple<A...>; };
CODEITHAX_BLOCK_MEMBER()
CODEITHAX_BLOCK_MEMBER(const)
CODEITHAX_BLOCK_MEMBER(&)
CODEITHAX_BLOCK_MEMBER(const&)
CODEITHAX_BLOCK_MEMBER(&&)
#undef CODEITHAX_BLOCK_MEMBER
template <class F, std::size_t I>
using param_t = std::tuple_element_t<I, typename fn<F>::args>;
template <class T>
using value_t = std::remove_cv_t<std::remove_reference_t<T>>;

inline std::string current_type() {
#if defined(__GNUG__)
  if (auto* t = abi::__cxa_current_exception_type()) return demangle(t->name());
#endif
  return "unknown";
}

}  // namespace codeithax_block
