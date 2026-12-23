"""Run one C++ function or method through a generated stub (RUN-01, RUN-03, RUN-04, ADR-63)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.core.trust import set_trusted
from codeithax.runner import cpp_blocks
from codeithax.runner.jobs import JobFailed
from codeithax.runner.limits import Limits, RunResult
from codeithax.services.blocks import _overload_key
from codeithax.services.core import Services

CXX = cpp_blocks.default_compiler()
needs_cxx = pytest.mark.skipif(CXX is None, reason="no C++ compiler on PATH")

SHOP = r"""#include <cstdio>
#include <cstring>
#include <map>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

std::string echo(std::string_view s) { return std::string(s) + "!"; }
size_t clen(const char* s) { return std::strlen(s); }
int unnamed(std::string, const int) { return 7; }
std::string raw() { return "\xff\xfe"; }
int take(std::vector<int>&& v) { return static_cast<int>(v.size()); }
int sum(int n, ...) { return n; }
const char* nul() { return nullptr; }
template <class T>
T twice(T v) { return v + v; }

namespace shop {
int add(int a, int b) {
  std::printf("adding\n");
  return a + b;
}
double add(double a, double b) { return a + b + 0.5; }
struct Item {
  int n;
};
int price(const Item& i) { return i.n * 10; }

class Cart {
 public:
  explicit Cart(std::string owner) : owner_(owner) {}
  std::string greet(const std::string& word) const { return word + ", " + owner_; }
  static int zero() { return 0; }
  inline static int tri(int n) { return n * 3; }
  inline static int tri(double) { return 1; }
  void touch() {}
  int peek() { return 1; }
  int peek() const { return 2; }
  int moved() && { return 7; }
  struct Line {
    int q;
  };
  int count(Line l) const { return l.q; }
  int total(std::vector<int> prices, int tax = 0) const { int t = tax; for (int p : prices) t += p; return t; }

 private:
  std::string owner_;
};
}  // namespace shop

static int checked(int x) {
  if (x < 0) throw std::invalid_argument("negative");
  return x * LEVEL;
}

std::map<std::string, int> counts() { return {{"a", 1}}; }
int crash() {
  volatile int* p = nullptr;
  return *p;
}
void spin() {
  for (volatile int i = 0;; i = i + 1) {
  }
}

int main() { return 0; }
"""


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=2)
    yield s
    s.close()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "pröj"  # a folder name an #include must spell as it is
    (root / "src").mkdir(parents=True)
    (root / "src" / "shop.cpp").write_text(SHOP)
    (root / "build").mkdir()
    entry = {
        "directory": str(root / "build"),
        "file": "../src/shop.cpp",
        "arguments": [
            CXX or "c++",
            "-DLEVEL=2",
            "-std=c++11",
            "-c",
            "../src/shop.cpp",
            "-o",
            "shop.o",
            "-MD",
            "-MF",
            "shop.d",
        ],
    }
    token = "ghp_" + "abcdefghijklmnopqrstuvwxyz0123"
    (root / "src" / "bad.cpp").write_text(f'int broken() {{ return undefined_name + sizeof("{token}"); }}\n')
    (root / "src" / "msvc.cpp").write_text("int m() { return 1; }\n")
    # #225 review: a static method defined out of line (no `static` there) and a class with no default
    (root / "src" / "k.hpp").write_text(
        "#include <string>\nstruct K {\n  explicit K(int n) : n_(n) {}\n  static int mk(int n);\n  int get() const;\n"
        "  int put(int v);\n  int put(const char* s);\n  static int dbl(int n);\n  static int dbl(double d);\n"
        "  static int sp(std::string const& s);\n"
        "  int n_;\n};\n"
    )
    (root / "src" / "k.cpp").write_text(
        '#include "k.hpp"\nint K::mk(int n) { return n * 2; }\nint K::get() const { return n_; }\n'
        "int K::put(int v) { return v + n_; }\n"
        "int K::dbl(int n) { return n * 2; }\n"
        "int K::sp(const std::string& s) { return static_cast<int>(s.size()); }\n"
    )  # put(const char*) is declared in the header only
    # #225 review: a main with no return statement, in a file built with -Werror
    (root / "src" / "strict.cpp").write_text("int one() { return 1; }\nint main() {}\n")
    strict = {
        "directory": str(root),
        "file": "src/strict.cpp",
        "arguments": [CXX or "c++", "-Wall", "-Werror", "-c", "src/strict.cpp"],
    }
    # A call into another file, and a function beside it that needs nothing else
    (root / "src" / "link.cpp").write_text(
        "int other();\nint linked() { return other(); }\nint alone() { return 1; }\n"
    )
    msvc = {"directory": str(root), "file": "src/msvc.cpp", "command": "cl.exe /c src/msvc.cpp"}
    (root / "build" / "compile_commands.json").write_text(json.dumps([entry, msvc, strict]))
    set_trusted(root, True)
    return root


def _open(services: Services, project: Path) -> str:
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    return wid


def _id(services: Services, wid: str, qualname: str, signature: str = "", path: str = "") -> str:
    found = [
        r["id"]
        for r in services.search_symbols(wid, qualname.rsplit("::", 1)[-1])["items"]
        if r["qualname"] == qualname and signature in (r["signature"] or "") and r["path"].endswith(path)
    ]
    assert len(found) == 1, found
    return str(found[0])


def _run(services: Services, wid: str, symbol: str, **kw: Any) -> dict[str, Any]:
    job = services.start_block_run(wid, symbol, **kw)["job_id"]
    services.jobs.wait(job, timeout=300)
    got = services.job_status(wid, job)
    assert got["state"] == "done", got
    return dict(got["result"])


@needs_cxx
def test_cpp_functions_and_methods_build_and_run(project: Path, services: Services) -> None:
    wid = _open(services, project)
    add_int = _run(services, wid, _id(services, wid, "shop::add", "int add"), inputs={"args": [1, 2]})
    assert add_int["status"] == "returned", add_int.get("build")
    assert add_int["value"] == {"type": "int", "repr": "3", "json": 3}
    assert add_int["stdout"] == "adding\n"
    add_double = _run(services, wid, _id(services, wid, "shop::add", "double add"), inputs={"args": [1, 2]})
    assert add_double["value"]["json"] == 3.5  # the overload asked for, by its parameter types
    greet = _run(services, wid, _id(services, wid, "shop::Cart::greet"), inputs={"args": ["hi"], "init_args": ["ann"]})
    assert greet["value"]["json"] == "hi, ann"
    assert _run(services, wid, _id(services, wid, "shop::Cart::zero"))["value"]["json"] == 0  # static
    touch = _run(services, wid, _id(services, wid, "shop::Cart::touch"), inputs={"init_args": ["x"]})
    assert touch["value"] == {"type": "void", "repr": "void"}
    total = _run(services, wid, _id(services, wid, "shop::Cart::total"), inputs={"args": [[1, 2]], "init_args": ["x"]})
    assert total["value"]["json"] == 3  # a default argument left out; an array as a std::vector
    assert _run(services, wid, _id(services, wid, "checked"), inputs={"args": [3]})["value"]["json"] == 6  # -DLEVEL
    # #225 review: views and C strings see live text; any UTF-8; unnamed qualified parameters
    long = "x" * 100 + " 😀"
    assert _run(services, wid, _id(services, wid, "echo"), inputs={"args": [long]})["value"]["json"] == long + "!"
    assert _run(services, wid, _id(services, wid, "clen"), inputs={"args": ['a\tb"?']})["value"]["json"] == 5
    assert _run(services, wid, _id(services, wid, "unnamed"), inputs={"args": ["s", 1]})["value"]["json"] == 7
    raw = _run(services, wid, _id(services, wid, "raw"))
    assert raw["status"] == "returned" and raw["value"]["type"].startswith("std::")
    counts = _run(services, wid, _id(services, wid, "counts"))["value"]
    assert "json" not in counts and counts["repr"] == '[("a", 1)]'
    # #225 second review: parameter types of the block's namespace and class; T&& parameters; C varargs
    assert _run(services, wid, _id(services, wid, "shop::price"), inputs={"args": [[3]]})["value"]["json"] == 30
    line = _run(services, wid, _id(services, wid, "shop::Cart::count"), inputs={"args": [[4]], "init_args": ["x"]})
    assert line["value"]["json"] == 4
    assert _run(services, wid, _id(services, wid, "take"), inputs={"args": [[1, 2, 3]]})["value"]["json"] == 3
    assert _run(services, wid, _id(services, wid, "sum"), inputs={"args": [5]})["value"]["json"] == 5
    # #225 third review: a null C string, out-of-line static and plain methods, a main with no return
    assert _run(services, wid, _id(services, wid, "nul"))["value"] == {
        "type": "char const*",
        "repr": "null",
        "json": None,
    }
    assert _run(services, wid, _id(services, wid, "K::mk", path=".cpp"), inputs={"args": [4]})["value"]["json"] == 8
    assert (
        _run(services, wid, _id(services, wid, "K::get", path=".cpp"), inputs={"init_args": [5]})["value"]["json"] == 5
    )
    put = _run(services, wid, _id(services, wid, "K::put", path=".cpp"), inputs={"args": [1], "init_args": [5]})
    assert put["value"]["json"] == 6, put.get("build")  # an overload declared only in the header
    # #373 review: `static` after another specifier, in a class made with an argument
    tri = _run(services, wid, _id(services, wid, "shop::Cart::tri", "int n"), inputs={"args": [4]})
    assert tri["status"] == "returned" and tri["value"]["json"] == 12, tri
    # #231 review: const overloads count as overloads; an overloaded static method defined out of line
    peek = _run(services, wid, _id(services, wid, "shop::Cart::peek", "const"), inputs={"init_args": ["x"]})
    assert peek["value"]["json"] == 2, peek.get("build")  # the const overload asked for
    plain = [r["id"] for r in services.search_symbols(wid, "peek")["items"] if r["signature"] == "int peek()"]
    assert _run(services, wid, plain[0], inputs={"init_args": ["x"]})["value"]["json"] == 1
    moved = _run(services, wid, _id(services, wid, "shop::Cart::moved"), inputs={"init_args": ["x"]})
    assert moved["value"]["json"] == 7, moved.get("build")  # an &&-qualified method gets an rvalue
    dbl = _run(services, wid, _id(services, wid, "K::dbl", path=".cpp"), inputs={"args": [3]})
    assert dbl["value"]["json"] == 6, dbl.get("build")
    # #231 review: `T const&` in the header and `const T&` in the definition are one function
    sp = _run(services, wid, _id(services, wid, "K::sp", path=".cpp"), inputs={"args": ["abc"]})
    assert sp["value"]["json"] == 3, sp.get("build")
    one = _run(services, wid, _id(services, wid, "one"))
    assert one["status"] == "returned", one.get("build")


@needs_cxx
def test_cpp_raises_crashes_limits_and_refusals(project: Path, services: Services) -> None:
    wid = _open(services, project)
    checked = _run(services, wid, _id(services, wid, "checked"), inputs={"args": [-1]})
    assert checked["status"] == "raised", checked.get("build")
    assert checked["error"] == {
        "phase": "call",
        "type": "std::invalid_argument",
        "message": "negative",
        "traceback": "",
    }
    crashed = _run(services, wid, _id(services, wid, "crash"))
    assert crashed["status"] == "crashed", crashed
    if sys.platform == "win32":  # ADR-68: no sanitized run on Windows
        assert "sanitized" not in crashed, crashed
    assert crashed.get("sanitized") or sys.platform != "linux", crashed  # GCC and Clang there carry the runtimes
    if crashed.get("sanitized"):  # ADR-68: the sanitizers' report is the error
        err = crashed["error"]
        ubsan = "UndefinedBehaviorSanitizer: load of null pointer of type 'volatile int'"
        if sys.platform == "linux":  # GCC and LLVM Clang: UBSan sees the null load first
            assert err["type"] == ubsan, err
        else:  # Apple Clang leaves the null load to ASan, which reports the fault
            assert err["type"] in (ubsan, "AddressSanitizer: SEGV"), err
        assert err["phase"] == "call", err
        assert "shop.cpp" in err["traceback"] and err.get("error_id"), err
        frames = services.get_error(wid, err["error_id"])["frames"]
        assert frames[-1]["symbol_id"] == _id(services, wid, "crash"), frames  # the block's own code, innermost
        assert not any("stub.cpp" in f["file"] or "codeithax_block" in f["file"] for f in frames), frames
    assert _run(services, wid, _id(services, wid, "spin"), timeout_s=1)["status"] == "timeout"
    linked = _run(services, wid, _id(services, wid, "linked"))
    assert linked["status"] == "build_failed" and "other()" in linked["build"]
    alone = _run(services, wid, _id(services, wid, "alone"))
    if sys.platform == "win32":  # PE linkers resolve every reference before dropping unused code (ADR-63)
        assert alone["status"] == "build_failed" and "other()" in alone["build"]
    else:
        assert alone["status"] == "returned" and alone["value"]["json"] == 1

    bad = _run(services, wid, _id(services, wid, "broken"))  # #225 review: compiler output is redacted
    assert bad["status"] == "build_failed" and "undefined_name" in bad["build"]
    assert "ghp_abcdefghijklmnop" not in json.dumps(bad) and "[redacted]" in bad["build"]
    job = services.start_block_run(wid, _id(services, wid, "m"))["job_id"]
    services.jobs.wait(job, timeout=60)
    msvc = services.job_status(wid, job)
    assert msvc["state"] == "failed" and "MSVC" in json.dumps(msvc)
    with pytest.raises(CodeIthaxError, match="NUL"):
        services.start_block_run(wid, _id(services, wid, "clen"), inputs={"args": ["a\u0000b"]})
    with pytest.raises(CodeIthaxError, match="not objects"):
        services.start_block_run(wid, _id(services, wid, "checked"), inputs={"args": [{"a": 1}]})
    with pytest.raises(CodeIthaxError, match="kwargs"):
        services.start_block_run(wid, _id(services, wid, "checked"), inputs={"kwargs": {"x": 1}})
    with pytest.raises(CodeIthaxError, match="valid Unicode"):
        services.start_block_run(wid, _id(services, wid, "clen"), inputs={"args": ["a\ud800"]})
    with pytest.raises(CodeIthaxError, match="template"):
        services.start_block_run(wid, _id(services, wid, "twice"), inputs={"args": [1]})
    with pytest.raises(CodeIthaxError, match="main is the program"):
        services.start_block_run(wid, _id(services, wid, "main", path="shop.cpp"))
    with pytest.raises(CodeIthaxError, match="constructor"):
        services.start_block_run(wid, _id(services, wid, "shop::Cart::Cart"), inputs={"args": ["x"]})


def test_no_compiler_fails_the_job(project: Path, services: Services, monkeypatch: pytest.MonkeyPatch) -> None:
    (project / "build" / "compile_commands.json").unlink()
    monkeypatch.setattr(cpp_blocks, "default_compiler", lambda: None)
    wid = _open(services, project)
    job = services.start_block_run(wid, _id(services, wid, "counts"))["job_id"]
    services.jobs.wait(job, timeout=60)
    got = services.job_status(wid, job)
    assert got["state"] == "failed" and "no C++ compiler" in json.dumps(got)


def test_stub_parts() -> None:
    p = cpp_blocks.parameters
    assert p("int add(int a, int b)", "add") == ["int", "int"]
    assert p("std::string greet(const std::string& w) const", "greet") == ["const std::string&"]
    assert p("int f(unsigned int, std::map<int, long> m = {}, char)", "f") == [
        "unsigned int",
        "std::map<int, long>",
        "char",
    ]
    assert p("void g()", "g") == [] and p("void g(void)", "g") == []
    assert p("int u(unsigned n, signed s, unsigned int k, unsigned long)", "u") == [
        "unsigned",
        "signed",
        "unsigned int",
        "unsigned long",
    ]  # #225 review
    assert p("int h(int (*cb)(int))", "h") is None and p("int v(int n, ...)", "v") is None
    assert p("int f(std::string, const Foo, ns::T<int> t, int xs[])", "f") is None  # an array: auto
    assert p("int f(std::string, const Foo, ns::T<int> t, Bar* b)", "f") == [
        "std::string",
        "const Foo",
        "ns::T<int>",
        "Bar*",
    ]
    key = _overload_key  # #231 review: one function, two spellings
    assert key("int f(const int n)", "f") == key("int f(int n)", "f")
    assert key("int f(char const* s)", "f") == key("int f(const char* s)", "f") != key("int f(char* s)", "f")
    assert key("int p()", "p") != key("int p() const", "p")
    assert key("int v(int, ...)", "v", "cpp:a.hpp:v#92cf") == key("int v(int n, ...)", "v", "cpp:a.cpp:v#92cf")
    # #236 review: top-level cv only, and spaces inside template arguments do not count
    assert key("int f(char* const s)", "f") == key("int f(char* s)", "f") != key("int f(const char* s)", "f")
    assert key("int f(const char* const s)", "f") == key("int f(const char* s)", "f")
    assert key("int f(const std::vector<int*> v)", "f") == key("int f(std::vector<int*> v)", "f")
    assert key("int f(std::map<int, int> m)", "f") == key("int f(std::map<int,int> m)", "f")
    assert key("int f(const K&& k)", "f") == key("int f(K const&& k)", "f") != key("int f(K&& k)", "f")
    lit = cpp_blocks.literal
    assert lit([1, "a", True, None, 2.5]) == '{1, "a", true, nullptr, 2.5}'
    assert lit('q"\\?\n😀') == '"q\\"\\\\\\?\\012😀"'
    with pytest.raises(ValueError):
        lit({"a": 1})


def test_compile_command_keeps_flags_and_drops_outputs(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    src = tmp_path / "src" / "a.cpp"
    src.write_text("int f() { return 1; }\n")
    entry = {"directory": str(tmp_path), "command": "g++ -Iinc -DX=1 -c -o a.o -MF a.d src/a.cpp", "file": "src/a.cpp"}
    (tmp_path / "compile_commands.json").write_text(json.dumps([entry]))
    got = cpp_blocks.compile_command(tmp_path, src)
    assert got == (["g++", "-Iinc", "-DX=1"], tmp_path)
    assert cpp_blocks.compile_command(tmp_path, tmp_path / "src" / "other.cpp") is None


def test_build_command_sets_cpp17_only_when_needed(tmp_path: Path) -> None:
    """#225 review: no standard or an old one gets -std=c++17 after it; a newer one is kept."""
    src = tmp_path / "a.cpp"
    src.write_text("int f() { return 1; }\n")
    for flags, added in (([], True), (["-std=c++11"], True), (["-std=gnu++20"], False), (["-std=c++17"], False)):
        entry = {"directory": str(tmp_path), "arguments": ["g++", *flags, "-c", "a.cpp"], "file": "a.cpp"}
        (tmp_path / "compile_commands.json").write_text(json.dumps([entry]))
        cmd, _ = cpp_blocks.build_command(tmp_path, src)
        assert cmd == ["g++", *flags, *(["-std=c++17"] if added else [])]
    entry = {"directory": str(tmp_path), "arguments": ["C:\\VS\\bin\\clang-cl.exe", "/c", "a.cpp"], "file": "a.cpp"}
    (tmp_path / "compile_commands.json").write_text(json.dumps([entry]))
    with pytest.raises(LookupError, match="MSVC"):
        cpp_blocks.build_command(tmp_path, src)


@needs_cxx
def test_a_stop_during_the_build_stops_the_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """#225 review: a job stopped while the compiler runs answers ``stopped``, and nothing is run."""
    (tmp_path / "a.cpp").write_text("int f() { return 1; }\n")
    calls: list[list[str]] = []

    def killed(cmd: list[str], *_: Any, **__: Any) -> RunResult:
        calls.append(cmd)
        return RunResult(returncode=None, stdout=b"", stderr=b"", timed_out=True)

    monkeypatch.setattr(cpp_blocks, "run_limited", killed)
    block = cpp_blocks.CppBlock(tmp_path / "a.cpp", "f", "int f()", False, False)
    got = cpp_blocks.run_cpp_block(tmp_path, block, Limits(), stop=lambda: True)
    assert got["status"] == "stopped" and len(calls) == 1


CORE = "int helper(int x) { return x + 1; }\nint app_hook();\nint with_hook(int x) { return x + app_hook(); }\n"


def _cmake_project(root: Path, generator: str = "Ninja") -> None:
    (root / "src").mkdir(parents=True)
    (root / "vendor").mkdir()
    (root / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.16)\nproject(p CXX)\nset(CMAKE_EXPORT_COMPILE_COMMANDS ON)\n"
        "enable_testing()\nadd_executable(fake_test src/fake_core.cpp src/fake_main.cpp)\n"
        "add_library(core STATIC src/core.cpp)\n"
        "add_library(ext STATIC IMPORTED)\n"
        "set_target_properties(ext PROPERTIES IMPORTED_LOCATION ${CMAKE_SOURCE_DIR}/vendor/libext.a)\n"
        "add_executable(app src/main.cpp src/calc.cpp src/hooks.cpp)\ntarget_link_libraries(app core ext)\n"
    )
    (root / "src" / "core.cpp").write_text(CORE)
    # #247 review: a library function that calls back into the block's own target
    (root / "src" / "hooks.cpp").write_text("int app_hook() { return 5; }\n")
    # #247 review: a test's fake of the same function, in a target listed before the block's own
    (root / "src" / "fake_core.cpp").write_text("int helper(int) { return 999; }\n")
    (root / "src" / "fake_main.cpp").write_text("int helper(int);\nint main() { return helper(0) == 999 ? 0 : 1; }\n")
    (root / "src" / "calc.cpp").write_text(
        "int helper(int);\nint ext_bonus();\nint calc(int x) { return helper(x) * 2 + ext_bonus(); }\n"
        "int with_hook(int);\nint via_hook(int x) { return with_hook(x); }\n"
        "int crash_after(int x) {\n  volatile int* p = nullptr;\n  return helper(x) + *p;\n}\n"
    )
    (root / "src" / "main.cpp").write_text("int calc(int);\nint main() { return calc(1) == 104 ? 0 : 1; }\n")
    # a library from outside the project: in the target's link.txt, not in the compilation database
    (root / "vendor" / "ext.cpp").write_text("int ext_bonus() { return 100; }\n")
    subprocess.run([CXX or "c++", "-c", "ext.cpp", "-o", "ext.o"], cwd=root / "vendor", check=True)
    subprocess.run(["ar", "rcs", "libext.a", "ext.o"], cwd=root / "vendor", check=True)
    subprocess.run(["cmake", "-S", ".", "-B", "build", "-G", generator], cwd=root, check=True, capture_output=True)
    subprocess.run(["cmake", "--build", "build"], cwd=root, check=True, capture_output=True)


@needs_cxx
@pytest.mark.skipif(
    sys.platform == "win32" or not (shutil.which("cmake") and shutil.which("ar")),
    reason="needs CMake and ar with GCC or Clang",
)
@pytest.mark.parametrize("generator", ["Ninja", "Unix Makefiles"])
def test_a_block_that_calls_other_files_links_the_projects_code(
    generator: str, tmp_path: Path, services: Services
) -> None:
    """ADR-66: a link error is retried against the project's objects (one archive, so the target's own
    main stays out) and the libraries its target links (link.txt or build.ninja), after the build."""
    if not shutil.which("ninja" if generator == "Ninja" else "make"):
        pytest.skip(f"no {generator} build tool")
    root = tmp_path / "linked"
    _cmake_project(root, generator)
    set_trusted(root, True)
    wid = _open(services, root)
    got = _run(services, wid, _id(services, wid, "calc", path="calc.cpp"), inputs={"args": [3]})
    assert got["status"] == "returned" and got["value"]["json"] == 108, got.get("build")
    assert got["linked"] == 5  # main.cpp's, hooks.cpp's, core.cpp's and the fake's two; calc.cpp's is the stub's
    hooked = _run(services, wid, _id(services, wid, "via_hook", path="calc.cpp"), inputs={"args": [1]})
    assert hooked["status"] == "returned" and hooked["value"]["json"] == 6, hooked.get("build")
    # #249 review: a crash in a block that links the project's code is sanitized with that code linked
    crash_id = _id(services, wid, "crash_after", path="calc.cpp")
    crashed = _run(services, wid, crash_id, inputs={"args": [1]})
    assert crashed["status"] == "crashed" and crashed["linked"] == 5, crashed
    assert crashed.get("sanitized") or sys.platform != "linux", crashed
    if crashed.get("sanitized"):
        frames = services.get_error(wid, crashed["error"]["error_id"])["frames"]
        assert frames[-1]["symbol_id"] == crash_id, frames
    # the build runs first, so a changed file in another target is what the block calls
    (root / "src" / "core.cpp").write_text(CORE.replace("x + 1;", "x + 10;"))
    again = _run(services, wid, _id(services, wid, "calc", path="calc.cpp"), inputs={"args": [3]})
    assert again["status"] == "returned" and again["value"]["json"] == 126, again.get("build")
    # a block that needs only its own file is built once, with nothing linked
    (root / "src" / "calc.cpp").write_text(
        "int helper(int);\nint ext_bonus();\nint calc(int x) { return helper(x) * 2 + ext_bonus(); }\n"
        "int own(int x) { return -x; }\n"
    )
    wid = _open(services, root)
    own = _run(services, wid, _id(services, wid, "own"), inputs={"args": [3]})
    assert own["value"]["json"] == -3 and "linked" not in own, own
    # a build that fails is the answer, with its output
    (root / "src" / "core.cpp").write_text("int helper(int x) { return x + ; }\n")
    failed = _run(services, wid, _id(services, wid, "calc", path="calc.cpp"), inputs={"args": [3]})
    assert failed["status"] == "build_failed" and "the project's build, run to link its code, failed" in failed["build"]


def test_project_code_reads_outputs_and_link_txt(tmp_path: Path) -> None:
    build = tmp_path / "build"
    t = build / "CMakeFiles" / "app.dir" / "src"
    t.mkdir(parents=True)
    (t / "a.cpp.o").write_bytes(b"")
    other = build / "CMakeFiles" / "fake.dir" / "c.cpp.o"
    other.parent.mkdir(parents=True)
    other.write_bytes(b"")
    libz = (tmp_path / "x" / "libz.so").as_posix()  # absolute on every system, with no backslash to unquote
    (build / "CMakeFiles" / "app.dir" / "link.txt").write_text(
        "/usr/bin/c++ -g CMakeFiles/app.dir/src/a.cpp.o CMakeFiles/app.dir/src/b.cpp.o -o app "
        f"libcore.a {libz} -lm -pthread -Wl,-rpath,/opt/x -framework Foundation\n"
    )
    (tmp_path / "src").mkdir()
    for n in ("a", "b", "c"):
        (tmp_path / "src" / f"{n}.cpp").write_text("")
    entries = [
        {
            "directory": str(build),
            "file": str(tmp_path / "src" / f"{n}.cpp"),
            "output": f"CMakeFiles/app.dir/src/{n}.cpp.o",
            "command": f"c++ -c ../src/{n}.cpp -o x.o",
        }
        for n in ("a", "b")
    ] + [{"directory": str(build), "file": str(tmp_path / "src" / "c.cpp"), "output": str(other), "command": "c++"}]
    (build / "compile_commands.json").write_text(json.dumps(entries))
    code = cpp_blocks.project_code(tmp_path, tmp_path / "src" / "b.cpp")
    assert code is not None and code.own == [t / "a.cpp.o"] and code.objects == [other]  # b's own left out
    assert code.libraries == [
        str(build / "libcore.a"), libz, "-lm", "-pthread", "-Wl,-rpath,/opt/x", "-framework", "Foundation"
    ]  # fmt: skip
    # #247 review: a shared library target's own output is not a library it links
    (build / "CMakeFiles" / "app.dir" / "link.txt").write_text(
        "/usr/bin/c++ -fPIC -shared -Wl,-soname,libfoo.so -o libfoo.so CMakeFiles/app.dir/src/a.cpp.o -lm\n"
    )
    assert cpp_blocks.project_code(tmp_path, tmp_path / "src" / "b.cpp").libraries == ["-lm"]  # type: ignore[union-attr]
    (build / "CMakeFiles" / "app.dir" / "link.txt").write_text("/usr/bin/c++ -olibbar.so a.o libz.a\n")
    assert cpp_blocks.project_code(tmp_path, tmp_path / "src" / "b.cpp").libraries == [str(build / "libz.a")]  # type: ignore[union-attr]
    # a static library target is archived, not linked: its own libraries are on its users' link lines
    (build / "CMakeFiles" / "app.dir" / "link.txt").write_text("/usr/bin/ar qc libapp.a CMakeFiles/app.dir/a.o\n")
    assert cpp_blocks.project_code(tmp_path, tmp_path / "src" / "b.cpp").libraries == []  # type: ignore[union-attr]
    other.unlink()
    assert cpp_blocks.project_code(tmp_path, tmp_path / "src" / "a.cpp") is None  # no other object exists
    assert cpp_blocks.needs_other_files("x.cpp:(.text+0x9): undefined reference to `other()'")
    assert cpp_blocks.needs_other_files("ld.lld: error: undefined symbol: other()")
    assert not cpp_blocks.needs_other_files("error: 'x' was not declared in this scope")


def test_a_stop_during_the_projects_build_is_a_stop(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """#247 review: a stop while the project builds answers ``stopped``, not a build failure."""
    from codeithax.services import blocks as blocks_service

    stopped = [False]

    def build(root: Path, opts: Any) -> list[str]:
        stopped[0] = True
        raise RuntimeError("build stopped")

    monkeypatch.setattr(blocks_service, "cpp_build", build)
    ctx = type("Ctx", (), {"cancelled": lambda self: stopped[0], "progress": lambda self, *a: None})()
    ws = type("Ws", (), {"root": tmp_path})()
    alone = {"status": "build_failed", "build": "undefined reference to `other()'"}
    got = blocks_service._with_project_code(ws, ctx, None, None, alone)  # type: ignore[arg-type]
    assert got["status"] == "stopped", got
    stopped[0] = False
    monkeypatch.setattr(blocks_service, "cpp_build", lambda root, opts: (_ for _ in ()).throw(RuntimeError("bad")))
    got = blocks_service._with_project_code(ws, ctx, None, None, alone)  # type: ignore[arg-type]
    assert got["status"] == "build_failed" and got["build"].endswith("failed: bad"), got
    # #247 review: a build program that cannot start is the environment's fault, as no compiler is
    gone = RuntimeError(f"{blocks_service.CANNOT_START}: no such program")
    monkeypatch.setattr(blocks_service, "cpp_build", lambda root, opts: (_ for _ in ()).throw(gone))
    with pytest.raises(JobFailed) as failed:
        blocks_service._with_project_code(ws, ctx, None, None, alone)  # type: ignore[arg-type]
    assert failed.value.cause == "environment"


@pytest.mark.skipif(sys.platform == "win32", reason="fake programs are shell scripts")
def test_the_archiver_of_the_compilers_toolchain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """#247 review: the ``ar`` beside the compiler with its prefix, else ``ar`` or ``llvm-ar`` on PATH;
    none is a LookupError (a job failure, ``environment``)."""

    def program(folder: Path, name: str) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text("#!/bin/sh\n")
        (folder / name).chmod(0o755)
        return folder / name

    cross, path = tmp_path / "cross", tmp_path / "path"
    path.mkdir()
    monkeypatch.setattr(cpp_blocks, "safe_env", lambda extra=None: {"PATH": str(path)})
    mingw = program(cross, "x86_64-w64-mingw32-g++")
    arm = program(cross, "aarch64-linux-gnu-g++-12")
    assert cpp_blocks.archiver(str(mingw)) is None and cpp_blocks.archiver("c++") is None
    llvm = program(path, "llvm-ar")
    assert cpp_blocks.archiver("clang++-17") == str(llvm)
    plain = program(path, "ar")
    assert cpp_blocks.archiver(str(mingw)) == str(plain)  # no prefixed one: ar on PATH
    assert cpp_blocks.archiver("g++") == str(plain)
    prefixed = program(cross, "x86_64-w64-mingw32-ar")
    assert cpp_blocks.archiver(str(mingw)) == str(prefixed)
    assert cpp_blocks.archiver(str(arm)) == str(plain)
    aarch = program(cross, "aarch64-linux-gnu-ar")
    assert cpp_blocks.archiver(str(arm)) == str(aarch)
    # beside the compiler before PATH, for an unprefixed one too
    near = program(cross, "ar")
    assert cpp_blocks.archiver(str(program(cross, "clang++"))) == str(near)

    monkeypatch.setattr(cpp_blocks, "archiver", lambda compiler: None)
    monkeypatch.setattr(cpp_blocks, "build_command", lambda root, file: (["c++"], tmp_path))
    block = cpp_blocks.CppBlock(tmp_path / "f.cpp", "f", "int f()", False, False)
    with pytest.raises(LookupError, match="needs ar"):
        cpp_blocks.run_cpp_block(tmp_path, block, Limits(), code=cpp_blocks.ProjectCode([], [], [tmp_path / "o.o"]))


def test_a_stop_while_archiving_is_a_stop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """#247 review: a stop while ``ar`` builds the project's archive answers ``stopped``."""
    (tmp_path / "f.cpp").write_text("int other();\nint f() { return other(); }\n")
    stopped = [False]

    def run(cmd: list[str], cwd: Path, limits: Limits, env: Any = None, stop: Any = None) -> RunResult:
        stopped[0] = True  # the stop comes while ar runs
        return RunResult(returncode=-9, stdout=b"", stderr=b"", duration_s=0.1, timed_out=True)

    monkeypatch.setattr(cpp_blocks, "run_limited", run)
    monkeypatch.setattr(cpp_blocks, "archiver", lambda compiler: "ar")
    monkeypatch.setattr(cpp_blocks, "build_command", lambda root, file: (["c++"], tmp_path))
    block = cpp_blocks.CppBlock(tmp_path / "f.cpp", "f", "int f()", False, False)
    code = cpp_blocks.ProjectCode([], [], [tmp_path / "o.o"])
    got = cpp_blocks.run_cpp_block(tmp_path, block, Limits(), stop=lambda: stopped[0], code=code)
    assert got["status"] == "stopped", got


def test_sanitizer_reports_lose_the_stub_frames_and_a_failed_sanitized_build_keeps_the_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-68: the report's stack ends in the block's code; with no sanitizer runtime (the sanitized
    build fails) or no report, the crash stands with ``sanitized`` false."""
    folder = tmp_path / "codeithax-cppblock-x"
    report = (
        "src/a.cpp:3:5: runtime error: load of null pointer of type 'int'\n"
        "    #0 0x1 in f() /p/src/a.cpp:3\n"
        f"    #1 0x2 in codeithax_block_call {folder}/stub.cpp:8\n"
        f"    #2 0x3 in returned {cpp_blocks.HEADER_DIR.as_posix()}/codeithax_block.hpp:127\n"
        "    #3 0x4 in __libc_start_main ../csu/libc-start.c:360\n"
    )
    # #249 review: a small free quarantine keeps the sanitized run's memory near the first run's
    assert "quarantine_size_mb=16" in cpp_blocks.SANITIZE_ENV["ASAN_OPTIONS"].split(":")
    kept = cpp_blocks._without_stub_frames(report, folder)
    assert "stub.cpp" not in kept and "codeithax_block.hpp" not in kept
    assert "/p/src/a.cpp:3" in kept and "libc-start.c" in kept and kept.startswith("src/a.cpp:3:5: runtime error")
    # PR 302: Apple's atos prints a frame's file without its folder, so the stub's frames go by function;
    # the block's own main (renamed) and a user function that merely mentions main stay
    apple = (
        "==1==ERROR: AddressSanitizer: SEGV on unknown address 0x000000000000\n"
        "    #0 0x100a in crash() shop.cpp:58\n"
        "    #1 0x100b in codeithax_block_user_main() shop.cpp:70\n"
        "    #2 0x100c in mainline(int) shop.cpp:80\n"
        "    #3 0x100d in auto codeithax_block_call(char const*&) stub.cpp:8\n"
        "    #4 0x100e in shop::codeithax_block_call(char const*&) stub.cpp:8\n"
        "    #5 0x100f in codeithax_block::Answer::returned(int) codeithax_block.hpp:127\n"
        "    #6 0x1010 in main stub.cpp:12\n"
        "    #7 0x1011 in main+0x40 (a.out:arm64+0x1)\n"
        "    #7 0x1013 in main::$_0::operator()() const stub.cpp:9\n"
        "    #7 0x1014 in main::{lambda()#1}::operator()() const stub.cpp:9\n"
        "    #7 0x1015 in main::run() runner.cpp:4\n"
        "    #7 0x1016 in main::$_3::operator()() const runner.cpp:9\n"
        "    #8 0x1012 in start+0x1b4c (dyld:arm64e+0xfffffffffff3a)\n"
    )
    kept = cpp_blocks._without_stub_frames(apple, folder)
    assert "crash() shop.cpp:58" in kept and "codeithax_block_user_main" in kept and "mainline" in kept, kept
    assert (
        "stub.cpp" not in kept
        and "codeithax_block.hpp" not in kept
        and "in main " not in kept
        and "in main+" not in kept
    ), kept
    assert "start+0x1b4c" in kept and "main::run() runner.cpp:4" in kept, kept  # a project's `main::`
    assert "main::$_3::operator()() const runner.cpp:9" in kept, kept  # a project's own lambda (PR 311 review)
    assert "main::$_0" not in kept and "main::{lambda" not in kept, kept
    linked = tmp_path / "link"
    try:  # Windows without the symlink privilege cannot make one (PR 302 review)
        linked.symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        linked = None
    if linked is not None:
        via = f"    #0 0x1 in helper() {tmp_path / 'codeithax-cppblock-x' / 'extra.cpp'}:3\n"
        assert cpp_blocks._without_stub_frames(via, linked / "codeithax-cppblock-x") == ""  # /var vs /private/var

    from codeithax.services import blocks as blocks_service

    crash = {"status": "crashed", "stdout": "", "stderr": "", "duration_ms": 1, "exit_code": -11}
    ctx = type("Ctx", (), {"cancelled": lambda self: False})()
    ws = type("Ws", (), {"root": tmp_path})()
    for again, why in (
        ({"status": "build_failed", "build": "cannot find -lasan", "stderr": ""}, "sanitized build failed"),
        ({"status": "returned", "value": {"json": 1}, "stderr": ""}, "printed no sanitizer report"),
        # #249 review: the sanitizers' extra memory can hit the run's limit; the answer says so
        ({"status": "memory", "stdout": "", "stderr": "", "duration_ms": 5, "exit_code": None}, "memory limit"),
        ({"status": "timeout", "stdout": "", "stderr": "", "duration_ms": 5, "exit_code": None}, "time limit"),
    ):
        monkeypatch.setattr(blocks_service, "run_cpp_block", lambda *a, again=again, **k: again)
        got = blocks_service._sanitized(ws, ctx, None, None, crash)  # type: ignore[arg-type]
        note = got.pop("sanitize_note")
        assert got == {**crash, "sanitized": False}, got
        assert why in note, note
    # #249 review: a stop while it runs sanitized is the job's stop
    stopped = {"status": "stopped", "stdout": "", "stderr": "", "duration_ms": 0, "exit_code": None}
    monkeypatch.setattr(blocks_service, "run_cpp_block", lambda *a, **k: stopped)
    assert blocks_service._sanitized(ws, ctx, None, None, crash) == stopped  # type: ignore[arg-type]


def test_a_stopped_crash_is_not_run_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """#249 review: after a stop, a crash is not built and run again with the sanitizers (ADR-68)."""
    from codeithax.services import blocks as blocks_service

    calls: list[bool] = []

    def run(*a: Any, sanitize: bool = False, **k: Any) -> dict[str, Any]:
        calls.append(sanitize)
        return {"status": "crashed", "stdout": "", "stderr": "", "duration_ms": 1, "exit_code": -11}

    monkeypatch.setattr(blocks_service, "run_cpp_block", run)
    root = tmp_path / "p"
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.cpp").write_text("int f() { return *(volatile int*)0; }\n")
    set_trusted(root, True)
    s = Services(workers=1)
    try:
        wid = _open(s, root)
        job = s.start_block_run(wid, _id(s, wid, "f"))["job_id"]
        s.jobs.wait(job, timeout=60)
        assert s.job_status(wid, job)["result"].get("sanitized") is (None if sys.platform == "win32" else False)
        assert calls == ([False, True] if sys.platform != "win32" else [False])
        calls.clear()
        ctx = type("Ctx", (), {"cancelled": lambda self: True, "progress": lambda self, *a: None})()
        got = blocks_service.run(s.workspaces.get(wid), ctx, _id(s, wid, "f"), {}, Limits())  # type: ignore[arg-type]
        assert calls == [False] and "sanitized" not in got, got
    finally:
        s.close()
