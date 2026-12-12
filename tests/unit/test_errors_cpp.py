# ruff: noqa: E501  (the reports are real output, long lines and all)
"""C and C++ crash reports: sanitizer reports, gdb and lldb backtraces (TRACE-02, -03; ADR-50 addendum 2).

The reports below are real output (GCC 13 AddressSanitizer and UndefinedBehaviorSanitizer, gdb 15, lldb 18
on Linux), with only the build folder renamed and some gdb frames left out; TSAN follows the format
ThreadSanitizer documents.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from codeithax.errors import cpp
from codeithax.services.core import Services

CART = """\
#include <cstdio>
#include <vector>
namespace shop {
struct Cart {
  int total(const std::vector<int>& v, int n) {
    int* p = new int[2];
    int s = p[n];
    delete[] p;
    return s + v.at(0);
  }
};
int checkout(int n) {
  Cart c;
  std::vector<int> v{1};
  return c.total(v, n);
}
}
int main(int argc, char**) {
  std::printf("%d\\n", shop::checkout(argc + 4));
}
"""

BOX = """\
#include <stdexcept>
#include <cstdlib>
namespace shop {
template <typename T> struct Box { T v; T get() const { if (v < 0) std::abort(); return v; } };
int price(int n) { Box<int> b{n}; return b.get(); }
}
int main(int argc, char**) { return shop::price(-argc); }
"""

SUM = """\
#include <climits>
#include <cstdio>
namespace shop { int add(int a, int b) { return a + b; } int sum(int n) { return add(INT_MAX, n); } }
int main(int argc, char**) { std::printf("%d\\n", shop::sum(argc)); }
"""

ASAN = """\
=================================================================
==531==ERROR: AddressSanitizer: heap-buffer-overflow on address 0x502000000044 at pc 0x55c3fb95e7a7 bp 0x7ffeb13b8c90 sp 0x7ffeb13b8c80
READ of size 4 at 0x502000000044 thread T0
    #0 0x55c3fb95e7a6 in shop::Cart::total(std::vector<int, std::allocator<int> > const&, int) /home/dev/shop/src/cart.cpp:7
    #1 0x55c3fb95e5b3 in shop::checkout(int) /home/dev/shop/src/cart.cpp:15
    #2 0x55c3fb95e6d2 in main /home/dev/shop/src/cart.cpp:19
    #3 0x7f799dc2a1c9 in __libc_start_call_main ../sysdeps/nptl/libc_start_call_main.h:58
    #4 0x7f799dc2a28a in __libc_start_main_impl ../csu/libc-start.c:360
    #5 0x55c3fb95e364 in _start (/home/dev/shop/build/asan+0x1364) (BuildId: 5ccad28d4a3da9f0d2cf55438472f3013e4b0271)

0x502000000044 is located 12 bytes after 8-byte region [0x502000000030,0x502000000038)
allocated by thread T0 here:
    #0 0x7f799e4fe6c8 in operator new[](unsigned long) ../../../../src/libsanitizer/asan/asan_new_delete.cpp:98
    #1 0x55c3fb95e756 in shop::Cart::total(std::vector<int, std::allocator<int> > const&, int) /home/dev/shop/src/cart.cpp:6
    #2 0x55c3fb95e5b3 in shop::checkout(int) /home/dev/shop/src/cart.cpp:15
    #3 0x55c3fb95e6d2 in main /home/dev/shop/src/cart.cpp:19
    #4 0x7f799dc2a1c9 in __libc_start_call_main ../sysdeps/nptl/libc_start_call_main.h:58
    #5 0x7f799dc2a28a in __libc_start_main_impl ../csu/libc-start.c:360
    #6 0x55c3fb95e364 in _start (/home/dev/shop/build/asan+0x1364) (BuildId: 5ccad28d4a3da9f0d2cf55438472f3013e4b0271)

SUMMARY: AddressSanitizer: heap-buffer-overflow /home/dev/shop/src/cart.cpp:7 in shop::Cart::total(std::vector<int, std::allocator<int> > const&, int)
"""

GDB = """\
#0  __pthread_kill_implementation (no_tid=0, signo=6, threadid=<optimized out>) at ./nptl/pthread_kill.c:44
#1  __pthread_kill_internal (signo=6, threadid=<optimized out>) at ./nptl/pthread_kill.c:78
#2  __GI___pthread_kill (threadid=<optimized out>, signo=signo@entry=6) at ./nptl/pthread_kill.c:89
#3  0x00007ffff7c4527e in __GI_raise (sig=sig@entry=6) at ../sysdeps/posix/raise.c:26
#4  0x00007ffff7c288ff in __GI_abort () at ./stdlib/abort.c:79
#5  0x00005555555551f1 in shop::Box<int>::get (this=0x7fffffffa5b4) at b.cpp:4
#6  0x0000555555555199 in shop::price (n=-1) at b.cpp:5
#7  0x00005555555551ce in main (argc=1) at b.cpp:7
"""

LLDB = """\
* thread #1, name = 'b', stop reason = signal SIGABRT
    frame #0: 0x00007ffff7c9ebec libc.so.6`__GI___pthread_kill [inlined] __pthread_kill_implementation(no_tid=0, signo=6, threadid=<unavailable>) at pthread_kill.c:44:76
(lldb) bt
* thread #1, name = 'b', stop reason = signal SIGABRT
  * frame #0: 0x00007ffff7c9ebec libc.so.6`__GI___pthread_kill [inlined] __pthread_kill_implementation(no_tid=0, signo=6, threadid=<unavailable>) at pthread_kill.c:44:76
    frame #1: 0x00007ffff7c9eba8 libc.so.6`__GI___pthread_kill [inlined] __pthread_kill_internal(signo=6, threadid=<unavailable>) at pthread_kill.c:78:10
    frame #2: 0x00007ffff7c9eba8 libc.so.6`__GI___pthread_kill(threadid=<unavailable>, signo=6) at pthread_kill.c:89:10
    frame #3: 0x00007ffff7c4527e libc.so.6`__GI_raise(sig=6) at raise.c:26:13
    frame #4: 0x00007ffff7c288ff libc.so.6`__GI_abort at abort.c:79:7
    frame #5: 0x00005555555551f1 b`shop::Box<int>::get(this=0x00007fffffffa5d4) const at b.cpp:4:78
    frame #6: 0x0000555555555199 b`shop::price(n=-1) at b.cpp:5:47
    frame #7: 0x00005555555551ce b`main(argc=1, (null)=0x00007fffffffa728) at b.cpp:7:48
    frame #8: 0x00007ffff7c2a1ca libc.so.6`__libc_start_call_main(main=(b`main at b.cpp:7:28), argc=1, argv=0x00007fffffffa728) at libc_start_call_main.h:58:16
    frame #9: 0x00007ffff7c2a28b libc.so.6`__libc_start_main_impl(main=(b`main at b.cpp:7:28), argc=1, argv=0x00007fffffffa728, init=<unavailable>, fini=<unavailable>, rtld_fini=<unavailable>, stack_end=0x00007fffffffa718) at libc-start.c:360:3
    frame #10: 0x00005555555550a5 b`_start + 37
"""

UBSAN = """\
c.cpp:3:53: runtime error: signed integer overflow: 2147483647 + 1 cannot be represented in type 'int'
    #0 0x55efd0d7c1a4 in shop::add(int, int) /home/dev/shop/src/c.cpp:3
    #1 0x55efd0d7c1ca in shop::sum(int) /home/dev/shop/src/c.cpp:3
    #2 0x55efd0d7c1e9 in main /home/dev/shop/src/c.cpp:4
    #3 0x7f5eb9c2a1c9 in __libc_start_call_main ../sysdeps/nptl/libc_start_call_main.h:58
    #4 0x7f5eb9c2a28a in __libc_start_main_impl ../csu/libc-start.c:360
    #5 0x55efd0d7c0a4 in _start (/home/dev/shop/src/ub+0x10a4) (BuildId: 0c643aed0fa1794f0e7203ba03721cedee76b87f)

"""

TSAN = """\
WARNING: ThreadSanitizer: data race (pid=4242)
  Write of size 4 at 0x7b0400000010 by thread T1:
    #0 shop::bump(int*) /home/dev/shop/src/cart.cpp:7:5 (app+0x1234)
    #1 <null> <null> (libtsan.so.2+0x3f2c)

  Previous read of size 4 at 0x7b0400000010 by main thread:
    #0 main /home/dev/shop/src/cart.cpp:19:3 (app+0x1299)
"""

GDB_THROW = """\
terminate called after throwing an instance of 'std::runtime_error'
  what():  card declined

Program received signal SIGABRT, Aborted.
__pthread_kill_implementation (no_tid=0, signo=6, threadid=<optimized out>) at ./nptl/pthread_kill.c:44
#0  __pthread_kill_implementation (no_tid=0, signo=6, threadid=<optimized out>) at ./nptl/pthread_kill.c:44
#4  0x00007ffff78288ff in __GI_abort () at ./stdlib/abort.c:79
#5  0x00007ffff7ca5ff5 in ?? () from /lib/x86_64-linux-gnu/libstdc++.so.6
#7  0x00007ffff7ca5a55 in std::terminate() () from /lib/x86_64-linux-gnu/libstdc++.so.6
#9  0x000055555555521c in shop::pay (n=1) at d.cpp:2
#10 0x0000555555555261 in main (argc=1) at d.cpp:3
"""

GDB_NO_DEBUG = """\
#4  0x00007ffff7c288ff in __GI_abort () at ./stdlib/abort.c:79
#5  0x00005555555551f1 in shop::Box<int>::get() const ()
#6  0x0000555555555199 in shop::price(int) ()
#7  0x00005555555551ce in main ()
"""


def _frames(text: str) -> list[tuple[str, int, str]]:
    got = cpp.parse(text)
    assert got is not None
    return [(f.file, f.line, f.name) for f in got.frames]


def test_sanitizer_reports_give_the_first_stack_outermost_first() -> None:
    got = cpp.parse(ASAN)
    assert got is not None
    assert got.type == "AddressSanitizer: heap-buffer-overflow"
    assert got.message.startswith("heap-buffer-overflow on address ")
    assert got.message.endswith("READ of size 4 at 0x502000000044 thread T0")
    # the "allocated by thread T0 here:" stack is left out
    assert _frames(ASAN) == [
        ("<asan>", 0, "_start"),
        ("../csu/libc-start.c", 360, "__libc_start_main_impl"),
        ("../sysdeps/nptl/libc_start_call_main.h", 58, "__libc_start_call_main"),
        ("/home/dev/shop/src/cart.cpp", 19, "main"),
        ("/home/dev/shop/src/cart.cpp", 15, "checkout"),
        ("/home/dev/shop/src/cart.cpp", 7, "total"),
    ]
    tsan = cpp.parse(TSAN)
    assert tsan is not None and tsan.type == "ThreadSanitizer: data race"
    assert [(f.file, f.line, f.name) for f in tsan.frames] == [
        ("<libtsan.so.2>", 0, "<null>"),
        ("/home/dev/shop/src/cart.cpp", 7, "bump"),
    ]


def test_ubsan_reports_with_and_without_a_stack() -> None:
    got = cpp.parse(UBSAN)
    assert got is not None
    assert (got.type, got.message) == (
        "UndefinedBehaviorSanitizer: signed integer overflow",
        "signed integer overflow: 2147483647 + 1 cannot be represented in type 'int'",
    )
    assert [f[2] for f in _frames(UBSAN)][-3:] == ["main", "sum", "add"]
    alone = UBSAN.split("\n", 1)[0] + "\n"
    assert _frames(alone) == [("c.cpp", 3, "")]


def test_debugger_backtraces_give_signal_frames_and_names() -> None:
    gdb = cpp.parse(GDB)
    assert gdb is not None and (gdb.type, gdb.message) == ("backtrace", "")
    assert _frames(GDB)[:3] == [("b.cpp", 7, "main"), ("b.cpp", 5, "price"), ("b.cpp", 4, "get")]
    lldb = cpp.parse(LLDB)
    assert lldb is not None and lldb.type == "SIGABRT"
    # the stopped frame lldb prints alone before `bt` is not the stack
    frames = _frames(LLDB)
    assert len(frames) == 11
    assert frames[0] == ("<b>", 0, "_start")
    assert frames[3:6] == [("b.cpp", 7, "main"), ("b.cpp", 5, "price"), ("b.cpp", 4, "get")]
    assert frames[-1] == ("pthread_kill.c", 44, "__pthread_kill_implementation")  # after "[inlined]"
    thrown = cpp.parse(GDB_THROW)
    assert thrown is not None and (thrown.type, thrown.message) == ("std::runtime_error", "card declined")
    assert _frames(GDB_THROW)[:2] == [("d.cpp", 3, "main"), ("d.cpp", 2, "pay")]
    assert ("<libstdc++.so.6>", 0, "terminate") in _frames(GDB_THROW)
    assert _frames(GDB_NO_DEBUG)[:3] == [("<unknown>", 0, "main"), ("<unknown>", 0, "price"), ("<unknown>", 0, "get")]


@pytest.mark.parametrize(
    ("raw", "name"),
    [
        ("shop::Cart::total(std::vector<int, std::allocator<int> > const&, int)", "total"),
        ("operator new[](unsigned long)", "operator new[]"),
        ("shop::Box<int>::operator()(int) const", "operator()"),
        ("shop::Box<int>::operator<(shop::Box<int> const&) const", "operator<"),
        ("std::vector<int>::push_back<int>", "push_back"),
        ("_start + 37", "_start"),
        ("_ZN4shop5priceEi", "price"),  # mangled: read for its name (ADR-50 addendum 5)
        ("_ZN4shopplERKNS_4CartES2_", "_ZN4shopplERKNS_4CartES2_"),  # an operator is kept as printed
    ],
)
def test_names_lose_scope_templates_and_parameters(raw: str, name: str) -> None:
    assert cpp._name(raw) == name


def test_text_without_a_cpp_report_is_none() -> None:
    assert cpp.parse("just words\n#hashtag\n") is None
    assert cpp.parse("==1==ERROR: AddressSanitizer: SEGV on unknown address\n") is None  # no stack
    assert cpp.parse("Changes\n#12 Fix the login bug\n#13 Faster search (2x)\n") is None


def test_ubsan_line_with_an_overlong_frame_below_keeps_its_own_frame() -> None:
    text = "a.cpp:3:5: runtime error: x\n    #0 0x1 in f " + "x" * 10_001 + " /p/a.cpp:3:5\n"
    assert _frames(text) == [("a.cpp", 3, "")]


def test_long_lines_parse_in_linear_time() -> None:
    """Frame lines may be long and hold long whitespace runs: no pattern may search along them."""
    pad = " " * 9_900
    lines = [
        f"    #0 0x1 in f{pad}(x) const{pad}g",
        f"    #1 0x1 in f(int{pad}) const",
        f"    #2 0x1 in f{pad}+ (a",
        f"    #3 0x1 in f (a{pad}(b+0x1)",
    ]
    for head, frame in (
        ("==1==ERROR: AddressSanitizer: SEGV on unknown address", lines),
        ("Program received signal SIGSEGV, Segmentation fault.", [f"#0  f{pad}({pad}) at a.cpp:1", f"#1  g ({pad} x"]),
        ("", [f"  *{pad}frame #0: 0x1 b`f{pad}(a) at a.cpp:1", f"{pad}*{pad}x"]),
    ):
        text = "\n".join([head, *(frame * 25)]) + "\n"
        start = time.perf_counter()
        cpp.parse(text)
        assert time.perf_counter() - start < 2.0


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


def _shop(tmp_path: Path, services: Services) -> str:
    root = tmp_path / "shop"
    (root / "src").mkdir(parents=True)
    (root / "src" / "cart.cpp").write_text(CART)
    (root / "src" / "b.cpp").write_text(BOX)
    wid = str(services.open_workspace(root)["id"])
    job = services.start_index(wid)["job_id"]
    services.jobs.wait(job, timeout=120)
    assert services.job_status(wid, job)["state"] == "done"
    return wid


def test_cpp_frames_map_to_symbols_and_system_files_are_library(tmp_path: Path, services: Services) -> None:
    wid = _shop(tmp_path, services)
    err = services.trace_error(wid, ASAN)
    assert (err["lang"], err["error_type"]) == ("cpp", "AddressSanitizer: heap-buffer-overflow")
    got = [(f["state"], f["path"], f["name"]) for f in err["frames"]]
    assert got == [
        ("library", None, "_start"),
        ("library", None, "__libc_start_main_impl"),
        ("library", None, "__libc_start_call_main"),
        ("mapped", "src/cart.cpp", "main"),
        ("mapped", "src/cart.cpp", "checkout"),
        ("mapped", "src/cart.cpp", "total"),
    ]
    names = [services.get_symbol(wid, f["symbol_id"])["name"] for f in err["frames"] if f["symbol_id"]]
    assert names == ["main", "checkout", "total"]
    assert [f["edge_from_caller"] for f in err["frames"][4:]] == [True, True]


def test_bare_file_names_map_to_the_one_indexed_file_of_that_name(tmp_path: Path, services: Services) -> None:
    wid = _shop(tmp_path, services)
    err = services.trace_error(wid, LLDB)
    own = [(f["state"], f["path"], f["name"]) for f in err["frames"] if not f["is_library"]]
    assert own == [("mapped", "src/b.cpp", "main"), ("mapped", "src/b.cpp", "price"), ("mapped", "src/b.cpp", "get")]
    # pthread_kill.c, raise.c and abort.c are in no indexed path: library, as gdb's ./nptl/... paths are
    assert [f["state"] for f in services.trace_error(wid, GDB)["frames"]].count("library") == 5
    # a file name two indexed files share maps to neither
    (tmp_path / "shop" / "lib").mkdir()
    (tmp_path / "shop" / "lib" / "b.cpp").write_text(BOX)
    job = services.start_index(wid)["job_id"]
    services.jobs.wait(job, timeout=120)
    frames = services.trace_error(wid, GDB)["frames"]
    assert all(f["path"] is None for f in frames)
    assert [f["state"] for f in frames if f["file"] == "b.cpp"] == ["unmapped"] * 3


def test_relative_project_files_the_index_lacks_stay_unmapped(tmp_path: Path, services: Services) -> None:
    wid = _shop(tmp_path, services)
    err = services.trace_error(wid, "src/new.cpp:3:5: runtime error: division by zero\n")
    assert [(f["state"], f["file"]) for f in err["frames"]] == [("unmapped", "src/new.cpp")]
    built = services.trace_error(wid, "#0  f () at ../csu/libc-start.c:360\n#1  g () at /usr/include/c++/13/x.h:9\n")
    assert [f["state"] for f in built["frames"]] == ["library", "library"]
    # An absolute path never maps by name alone; an indexed file has that name, so it is not library.
    rooted = services.trace_error(wid, "#0  f () at /b.cpp:4\n#1  g () at /ci/work/src/cart.cpp:7\n")
    assert [(f["state"], f["path"]) for f in rooted["frames"]] == [("mapped", "src/cart.cpp"), ("unmapped", None)]
    other = services.trace_error(wid, "#0  f () at /ci/work/main.cpp:4\n")  # no indexed main.cpp
    assert [f["state"] for f in other["frames"]] == ["library"]


GDB_THREADS = """\
[New Thread 0x7ffff7a00640 (LWP 12)]
[New Thread 0x7ffff6e00640 (LWP 13)]
[Switching to Thread 0x7ffff7a00640 (LWP 12)]

Thread 2 "worker" received signal SIGSEGV, Segmentation fault.
0x0000555555555199 in shop::price (n=-1) at b.cpp:5
(gdb) thread apply all bt

Thread 3 (Thread 0x7ffff6e00640 (LWP 13) "idle"):
#0  0x00007ffff7c91117 in __futex_abstimed_wait_common () from /lib/x86_64-linux-gnu/libc.so.6
#1  0x00007ffff7c93a41 in pthread_cond_wait () from /lib/x86_64-linux-gnu/libc.so.6
#2  0x0000555555555300 in shop::wait_for_work () at b.cpp:20
#3  0x0000555555555320 in shop::worker_loop () at b.cpp:25
#4  0x00007ffff7c94ac3 in start_thread () from /lib/x86_64-linux-gnu/libc.so.6

Thread 2 (Thread 0x7ffff7a00640 (LWP 12) "worker"):
#0  0x0000555555555199 in shop::price (n=-1) at b.cpp:5
#1  0x00005555555551ce in main (argc=1) at b.cpp:7

Thread 1 (Thread 0x7ffff7d8a740 (LWP 11) "b"):
#0  0x00007ffff7c91117 in __futex_abstimed_wait_common () from /lib/x86_64-linux-gnu/libc.so.6
#1  0x00007ffff7c9a624 in __pthread_clockjoin_ex () from /lib/x86_64-linux-gnu/libc.so.6
#2  0x00005555555551ce in main (argc=1) at b.cpp:7
"""


def test_the_thread_that_stopped_is_traced_not_the_deepest() -> None:
    got = cpp.parse(GDB_THREADS)
    assert got is not None and got.type == "SIGSEGV"
    assert [(f.file, f.line, f.name) for f in got.frames] == [("b.cpp", 7, "main"), ("b.cpp", 5, "price")]
    # lldb: the stopped frame printed under "* thread #2" picks thread 2's stack in `bt all`
    lldb = (
        "* thread #2, name = 'worker', stop reason = signal SIGSEGV\n"
        "    frame #0: 0x0000555555555199 b`shop::price(n=-1) at b.cpp:5:3\n"
        "(lldb) bt all\n"
        "  thread #1, name = 'b'\n"
        "    frame #0: 0x00007ffff7c91117 libc.so.6`__futex_abstimed_wait_common + 103\n"
        "    frame #1: 0x00007ffff7c9a624 libc.so.6`__pthread_clockjoin_ex + 324\n"
        "    frame #2: 0x00005555555551ce b`main(argc=1) at b.cpp:7:3\n"
        "* thread #2, name = 'worker', stop reason = signal SIGSEGV\n"
        "  * frame #0: 0x0000555555555199 b`shop::price(n=-1) at b.cpp:5:3\n"
        "    frame #1: 0x00005555555551ce b`main(argc=1) at b.cpp:7:3\n"
    )
    assert [(line, name) for _, line, name in _frames(lldb)] == [(7, "main"), (5, "price")]


def test_ubsan_kinds_leave_out_the_values_of_one_run() -> None:
    a = cpp.parse(
        "a.cpp:3:5: runtime error: load of misaligned address 0x55d4c0a1 for type 'int', which requires 4 byte alignment\n"
    )
    b = cpp.parse(
        "a.cpp:3:5: runtime error: load of misaligned address 0x7ffc0012 for type 'int', which requires 4 byte alignment\n"
    )
    assert a is not None and b is not None and a.type == b.type
    assert a.type == "UndefinedBehaviorSanitizer: load of misaligned address <addr> for type 'int'"
    i = cpp.parse("a.cpp:3:5: runtime error: index 7 out of bounds for type 'int [3]'\n")
    assert i is not None and i.type == "UndefinedBehaviorSanitizer: index <n> out of bounds for type 'int [<n>]'"
    assert cpp.parse("Release notes\n#1 Release at 2024:12\n") is None


def test_cpp_library_rule_is_not_applied_to_other_languages(tmp_path: Path, services: Services) -> None:
    wid = _shop(tmp_path, services)
    py = 'Traceback (most recent call last):\n  File "internal/run.py", line 3, in go\nValueError: v\n'
    js = "TypeError: t\n    at go (internal/run.ts:3:1)\n"
    for text in (py, js):
        assert [f["state"] for f in services.trace_error(wid, text)["frames"]] == ["unmapped"]


# gdb 15 with "set print demangle off" and "set print asm-demangle off", GCC 13 -g -O0
GDB_MANGLED = """\
Program received signal SIGSEGV, Segmentation fault.
0x0000555555555397 in _ZN4shop4Cart5totalERKSt6vectorIiSaIiEEPi (this=0x7fffffffa5e7, v=std::vector of length 1, capacity 1 = {...}, p=0x0) at crash.cpp:4
4\t  int total(const std::vector<int>& v, int* p) { return v.at(0) + *p; }
#0  0x0000555555555397 in _ZN4shop4Cart5totalERKSt6vectorIiSaIiEEPi (this=0x7fffffffa5e7, v=std::vector of length 1, capacity 1 = {...}, p=0x0) at crash.cpp:4
#1  0x00005555555552c0 in _ZN4shop8checkoutEPi (p=0x0) at crash.cpp:9
#2  0x0000555555555364 in main () at crash.cpp:12
"""


def test_mangled_frame_names_are_read_for_their_function() -> None:
    got = cpp.parse(GDB_MANGLED)
    assert got is not None
    assert [(f.file, f.line, f.name) for f in got.frames] == [
        ("crash.cpp", 12, "main"),
        ("crash.cpp", 9, "checkout"),
        ("crash.cpp", 4, "total"),
    ]


@pytest.mark.parametrize(
    ("mangled", "name"),  # c++filt (GNU binutils 2.42) gives each the full name ending in this one
    [
        ("_Z3fooi", "foo"),
        ("_ZN4shop4CartC2Ev", "Cart"),
        ("_ZN4shop4CartD1Ev", "~Cart"),
        ("_ZNK3geo3Vec6lengthEv", "length"),
        ("_ZN3geo4areaIdEET_S1_", "area"),
        ("_Z3maxIiET_S0_S0_", "max"),
        ("_ZNSt6vectorIiSaIiEE9push_backERKi", "push_back"),
        ("_ZL6helperv", "helper"),
        ("_Z3fooi.cold", "foo"),
        ("_ZN5shape4areaB5cxx11Ev", "area"),
        ("_ZNKSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEE4sizeEv", "size"),
        ("_ZNSt5tupleIJiN3app4ItemEEE4swapERS2_", "swap"),  # #214 review: an argument pack in the scope
        ("_ZN1a1bIJiiEE1cEv", "c"),
        ("_ZN3app3runIZ4mainE1sEEvv", "run"),  # a local type as a template argument
        ("_ZN1a1bIZ1fvE1sE1cEv", "c"),
        ("_ZN4shop4Cart2atILi7EEEiv", "at"),  # integer and bool template arguments
        ("_ZNSt5arrayIiLm3EE4fillERKi", "fill"),
        ("_ZN1a1bILb1EE1cEv", "c"),
        ("_ZNKSt14default_deleteIZ3usevE5LocalEclEPS0_", None),  # an operator, after a local type
        ("_ZSt9terminatev", "terminate"),  # #214 review: an unscoped std:: name
        ("_ZSt20__throw_length_errorPKc", "__throw_length_error"),
        ("_ZZ4mainE1x", None),  # a local entity
        ("_ZTV3Foo", None),  # a vtable, no function
        ("_ZN3fooplERKS_", None),  # an operator
        ("_ZN3foo", None),  # cut short
        ("_Z99x", None),  # a length past the end
        ("main", None),
    ],
)
def test_demangle_reads_the_function_name(mangled: str, name: str | None) -> None:
    from codeithax.errors.demangle import function_name

    assert function_name(mangled) == name
