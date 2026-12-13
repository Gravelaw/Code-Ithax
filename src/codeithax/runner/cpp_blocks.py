"""Run one C++ function or method through a generated stub (RUN-01, RUN-04, ADR-63).

The stub is one translation unit: it includes the block's own source file, so ``static`` functions and
everything else in that file can be reached, then the helpers of ``cpp_block/codeithax_block.hpp``, and a
``main`` that declares each argument with the parameter's type from the signature, calls the block and
writes the answer to a file. It is built with the file's compiler and flags from the compilation
database (else the first of ``c++``, ``g++``, ``clang++`` on PATH, with ``-std=c++17``) and run under
the run's limits. Only what the call reaches is linked (unused sections are dropped), so a block that
itself calls code from other files fails to link: that is a ``build_failed`` answer with the compiler's
output. A ``main`` in the file is renamed so the stub's own can exist.
"""

from __future__ import annotations

import itertools
import json
import re
import shlex
import shutil
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codeithax.lang.cpp.adapter import find_compile_commands
from codeithax.runner.blocks import MAX_OUTPUT, _text
from codeithax.runner.limits import Limits, run_limited, safe_env

HEADER_DIR = Path(__file__).parent / "cpp_block"
BUILD_LIMITS = Limits(timeout_s=180.0, max_rss_mb=4096)
_DROP_WITH_VALUE = {"-o", "-MF", "-MT", "-MQ"}
_DROP = {"-c", "-MD", "-MMD", "-MP", "-M", "-MM"}
# Link only what the call reaches, so a function elsewhere in the file that needs another file's code
# does not stop the build.
_LINK_ONLY_USED = (
    ["-Wl,-dead_strip"] if sys.platform == "darwin" else ["-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections"]
)
_OLD_STD = re.compile(r"^-std=(c|gnu)\+\+(98|03|0x|11|1y|14)$")
_BUILTIN = {
    "int", "char", "short", "long", "float", "double", "bool", "unsigned", "signed", "void", "auto",
    "wchar_t", "char8_t", "char16_t", "char32_t", "size_t", "const", "volatile",
}  # fmt: skip


@dataclass
class CppBlock:
    file: Path  # absolute
    qualname: str  # with ::, without an overload tag
    signature: str
    method: bool
    static: bool
    namespace: list[str] = field(default_factory=list)  # the namespaces around it, outermost first
    overloaded: bool = False  # another function of this name in the same scope
    qualifiers: tuple[str, ...] = ()  # `const`, `volatile`, `&` or `&&` after the parameters
    args: list[Any] = field(default_factory=list)
    init_args: list[Any] = field(default_factory=list)


def literal(v: Any) -> str:
    """A JSON value as a C++ initializer: numbers and booleans as they are, strings as string literals
    (static storage, so a ``std::string``, ``std::string_view`` or ``const char*`` parameter can take one
    and a view never outlives its text), null as ``nullptr``, arrays as braced lists; objects and strings
    holding NUL have none (``ValueError``)."""
    if v is None:
        return "nullptr"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int | float):
        return repr(v)
    if isinstance(v, str):
        return _c_string(v)
    if isinstance(v, list):
        return "{" + ", ".join(literal(x) for x in v) + "}"
    raise ValueError("a C++ block takes numbers, strings, booleans, null and arrays as arguments, not objects")


def _c_string(text: str) -> str:
    """``text`` as a C++ string literal in UTF-8: control characters as three-digit octal escapes."""
    if "\0" in text:
        raise ValueError("a C++ block takes no string holding a NUL character")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as e:  # a lone surrogate, which JSON can carry and UTF-8 cannot
        raise ValueError("a C++ block takes only strings that are valid Unicode text") from e
    out = []
    for ch in text:
        if ch in '"\\':
            out.append("\\" + ch)
        elif ch == "?":
            out.append("\\?")  # never a trigraph
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\{ord(ch):03o}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def parameters(signature: str, name: str) -> list[str] | None:
    """The parameter types of ``signature`` (names and defaults left out), or None when they cannot be
    read: then each argument is declared with ``auto``."""
    m = re.search(rf"\b{re.escape(name)}\s*\(", signature)
    if not m:
        return None
    depth, start, parts, i = 0, m.end(), [], m.end()
    while i < len(signature):
        c = signature[i]
        if c in "(<[{":
            depth += 1
        elif c in ")>]}":
            if depth == 0 and c == ")":
                parts.append(signature[start:i])
                break
            depth -= 1
        elif c == "," and depth == 0:
            parts.append(signature[start:i])
            start = i + 1
        i += 1
    else:
        return None
    if len(parts) == 1 and parts[0].strip() in {"", "void"}:
        return []
    out = []
    for p in parts:
        p = _top_level_cut(p, "=").strip()
        if not p or "..." in p or "(" in p or "[" in p:
            return None
        words = re.match(r"^(.*?)([A-Za-z_]\w*)$", p)
        if words and _named(words.group(1).strip(), words.group(2)):
            p = words.group(1).strip()  # drop the parameter's name
        out.append(p)
    return out


def _named(head: str, last: str) -> bool:
    """Whether ``last`` is a parameter's name after the type ``head``: a type must come before it, ending
    in a name, ``*``, ``&`` or ``>``, and not in ``::`` or a lone qualifier such as ``const``."""
    if not head or last in _BUILTIN or head.endswith("::"):
        return False
    if head in {"const", "volatile", "struct", "class", "enum", "typename"}:  # `unsigned` alone is a type
        return False
    return bool(re.search(r"[\w*&>]$", head))


def _top_level_cut(text: str, ch: str) -> str:
    depth = 0
    for i, c in enumerate(text):
        if c in "(<[{":
            depth += 1
        elif c in ")>]}":
            depth -= 1
        elif c == ch and depth == 0:
            return text[:i]
    return text


def stub(block: CppBlock) -> str:
    """The stub's source text. The call is made by a function defined inside the block's namespace, so
    the names it uses resolve as in the block's own code. Arguments are declared with the types the
    compiler sees for the block's parameters (through ``decltype`` of the function), so a class's own
    type names resolve too; an overloaded name has no single type, so then its parameter types are the
    signature's text, read in the namespace. Each argument is passed with ``std::forward`` of its
    parameter type, so ``T&&`` parameters bind."""
    *owners, name = block.qualname.split("::")
    if block.qualname == "main":
        raise ValueError("main is the program itself, not a block")
    inner = owners[len(block.namespace) :]  # the classes around it, if any
    scoped = "::".join([*inner, name])  # the block's name as seen from its namespace
    if block.overloaded:
        types = parameters(block.signature, name)
        spelled = types if types is not None and len(types) == len(block.args) else None
    else:
        spelled = None
    body = []
    for i, v in enumerate(block.args):
        if not block.overloaded:
            t = f"codeithax_block::param_t<decltype(&{scoped}), {i}>"
        elif spelled is not None:
            t = spelled[i]
        else:
            t = None
        body.append(f"  {f'codeithax_block::value_t<{t}>' if t else 'auto'} a{i} = {literal(v)};")
    passed = ", ".join(
        f"std::forward<codeithax_block::param_t<decltype(&{scoped}), {i}>>(a{i})"
        if not block.overloaded
        else (f"std::forward<{spelled[i]}>(a{i})" if spelled is not None else f"a{i}")
        for i in range(len(block.args))
    )
    init = ", ".join(literal(v) for v in block.init_args)
    cv = " ".join(q for q in ("const", "volatile") if q in block.qualifiers)
    ref = "&&" if "&&" in block.qualifiers else "&"

    def obj(owner: str) -> str:  # the object as the method's qualifiers want it, so that overload is called
        return f"static_cast<{cv + ' ' if cv else ''}{owner}{ref}>(self)" if block.qualifiers else "self"

    template = ""
    if block.method and not block.overloaded:
        # The compiler says whether it is static: an out-of-line definition does not repeat `static`.
        # `Self` keeps the branch not taken from being compiled (a class built from no arguments).
        template = f"template <class Self = {'::'.join(inner)}> "
        body += [
            f"  if constexpr (std::is_member_function_pointer_v<decltype(&Self::{name})>) {{",
            f"    Self self{{{init}}};",
            '    phase = "call";',
            f"    return {obj('Self')}.{name}({passed});",
            "  } else {",
            '    phase = "call";',
            f"    return Self::{name}({passed});",
            "  }",
        ]
    elif block.method and not block.static:
        body += [
            f"  {'::'.join(inner)} self{{{init}}};",
            '  phase = "call";',
            f"  return {obj('::'.join(inner))}.{name}({passed});",
        ]
    else:
        body += ['  phase = "call";', f"  return {scoped}({passed});"]
    opening = "".join(f"namespace {n} {{ " for n in block.namespace)
    closing = "}" * len(block.namespace)
    where = "::".join(["", *block.namespace, "codeithax_block_call"])
    path = block.file.as_posix()
    if '"' in path or "\n" in path:
        raise ValueError("the block's file path holds a quote or a line break, which an #include cannot name")
    lines = [
        "#define main codeithax_block_user_main",
        f'#include "{path}"',  # a header name: no escapes, written as it is
        "#undef main",
        '#include "codeithax_block.hpp"',
        "",
        f"{opening}{template}inline auto codeithax_block_call(const char*& phase) {{",
        *body,
        f"}}{closing}",
        "",
        "int main(int, char** argv) {",
        "  codeithax_block::Answer out(argv[1]);",
        '  const char* phase = "init";',
        "  try {",
        f"    out.returned([&]() {{ return {where}{'<>' if template else ''}(phase); }});",
        "  } catch (const std::exception& e) {",
        "    out.raised(phase, codeithax_block::demangle(typeid(e).name()), e.what());",
        "  } catch (...) {",
        '    out.raised(phase, codeithax_block::current_type(), "");',
        "  }",
        "  out.finish();",
        "}",
        "",
    ]
    return "\n".join(lines)


def compile_command(root: Path, file: Path) -> tuple[list[str], Path] | None:
    """The compiler and flags for ``file`` from the compilation database, with what would write an object
    file or dependency file left out, and the folder to build in; None without an entry."""
    db = find_compile_commands(root)
    if db is None:
        return None
    try:
        entries = json.loads(db.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    for e in entries if isinstance(entries, list) else []:
        if not isinstance(e, dict) or "file" not in e:
            continue
        folder = Path(e.get("directory") or db.parent)
        src = Path(e["file"]) if Path(e["file"]).is_absolute() else folder / e["file"]
        try:
            if not src.resolve().samefile(file):
                continue
        except OSError:
            continue
        args = e.get("arguments") or shlex.split(e.get("command", ""))
        if not args:
            return None
        out, skip = [args[0]], False
        for a in args[1:]:
            if skip:
                skip = False
            elif a in _DROP_WITH_VALUE:
                skip = True
            elif a in _DROP or a.startswith(("-o", "-MF", "-MT", "-MQ")) or a == e["file"] or _same(folder, a, file):
                continue
            else:
                out.append(a)
        return out, folder
    return None


_REPORT_FRAME = re.compile(r"^\s*#\d+ ")
# The stub's own functions by name, for symbolizers that print a frame's file without its folder (Apple's
# atos: "#4 0x1 in codeithax_block_call(char const*&) stub.cpp:8"): its main, the call wrapper and the
# helper header's namespace. A block's own main is renamed codeithax_block_user_main and is kept.
_STUB_FUNCTION = re.compile(
    # the stub's main itself, and its lambdas only in stub.cpp: never a project function or lambda in a
    # namespace `main::` (PR 302 and 311 reviews)
    r"\sin\s+(?:main(?=[\s+(]|$)|main::(?:\$_|\{lambda).*\sstub\.cpp:\d|(?:auto\s+)?(?:[\w:]*::)?(?:codeithax_block_call\b|codeithax_block::))|\scodeithax_block\.hpp:\d"
)


def _without_stub_frames(report: str, folder: Path) -> str:
    """A sanitizer report with the frames of the stub and its helpers left out, so its stack ends in the
    block's own code, as a Python block's traceback leaves out the harness. A frame is the stub's by its
    folder (as given, or with links resolved: macOS prints /private/var for /var) or by its function."""
    ours = {str(folder), str(folder.resolve()), HEADER_DIR.as_posix(), str(HEADER_DIR), str(HEADER_DIR.resolve())}
    return "".join(
        line
        for line in report.splitlines(keepends=True)
        if not (_REPORT_FRAME.match(line) and (any(o in line for o in ours) or _STUB_FUNCTION.search(line)))
    )


def _archive(
    ar: str, folder: Path, name: str, objects: list[Path], cwd: Path, stop: Callable[[], bool] | None
) -> str | None:
    """``folder/<name>.a`` holding ``objects``; the tool's output when it fails."""
    if sys.platform == "darwin":  # Apple's ar reads no response file; macOS allows long commands
        listed = [str(o) for o in objects]
    else:  # a response file: a project may have more objects than a Windows command fits
        names = folder / f"{name}.txt"
        names.write_text("\n".join(_quoted(o) for o in objects), "utf-8")
        listed = [f"@{names}"]
    made = run_limited([ar, "rcs", str(folder / f"{name}.a"), *listed], cwd, BUILD_LIMITS, stop=stop)
    return None if made.returncode == 0 else _text(made.stderr + made.stdout)


def _quoted(p: Path) -> str:
    """One name in an ``ar`` response file, quoted as GNU and LLVM ``ar`` read them."""
    return '"' + str(p).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _same(folder: Path, arg: str, file: Path) -> bool:
    if arg.startswith("-"):
        return False
    p = Path(arg) if Path(arg).is_absolute() else folder / arg
    try:
        return p.exists() and p.resolve().samefile(file)
    except OSError:
        return False


# A crash is run again with these (ADR-68): memory errors and undefined behaviour stop the program with a
# report and its stack; leaks are not errors of the call.
SANITIZE_FLAGS = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer", "-fno-sanitize-recover=undefined"]
SANITIZE_ENV = {
    "ASAN_OPTIONS": "detect_leaks=0:abort_on_error=0:symbolize=1:allocator_may_return_null=1:quarantine_size_mb=16",
    "UBSAN_OPTIONS": "print_stacktrace=1:halt_on_error=1:symbolize=1",
}
_LINK_ERROR = re.compile(r"undefined reference to|undefined symbol|Undefined symbols for architecture")
_OBJECT = (".o", ".obj")
_LIB_FLAG = re.compile(r"^(-l.+|-L.+|-pthread|-Wl,-rpath,.+)$")
_LIB_FILE = re.compile(r"\.(a|so(\.\d+)*|dylib|lib)$")


def needs_other_files(build_output: str) -> bool:
    """Whether a failed build is the linker missing code from other files (GNU ld, lld, ld64)."""
    return bool(_LINK_ERROR.search(build_output))


@dataclass
class ProjectCode:
    """What a block that calls into other files links against (ADR-66): the other objects of its own
    target, the libraries that target links, and the rest of the project's objects, in that order, so
    a definition in the block's own target or its libraries wins over another target's copy (a test's
    fake, #247 review)."""

    own: list[Path]  # the other objects of the CMake target that compiles the block's file
    libraries: list[str]  # linker arguments, in the target's link line's order
    objects: list[Path]  # every other object of the project


def project_code(root: Path, file: Path) -> ProjectCode | None:
    """The object files the compilation database names as outputs that exist (the block's own file's left
    out), and, for a CMake target that compiles the file, the libraries in its ``link.txt``. None without
    a compilation database or any object."""
    db = find_compile_commands(root)
    if db is None:
        return None
    try:
        entries = json.loads(db.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    objects: list[Path] = []
    libraries: list[str] = []
    target: Path | None = None
    for e in entries if isinstance(entries, list) else []:
        if not isinstance(e, dict) or "file" not in e:
            continue
        folder = Path(e.get("directory") or db.parent)
        args = e.get("arguments") or shlex.split(e.get("command", ""))
        out = e.get("output") or next((b for a, b in itertools.pairwise(args) if a == "-o"), None)
        if not out or not str(out).endswith(_OBJECT):
            continue
        obj = Path(out) if Path(out).is_absolute() else folder / out
        src = Path(e["file"]) if Path(e["file"]).is_absolute() else folder / e["file"]
        try:
            own = src.resolve().samefile(file)
        except OSError:
            own = False
        if own:
            libraries = libraries or _target_libraries(folder, obj)
            target = target or _object_folder(obj)
        elif obj.is_file() and obj not in objects:
            objects.append(obj)
    mine = [o for o in objects if target is not None and _object_folder(o) == target]
    rest = [o for o in objects if o not in mine]
    return ProjectCode(mine, libraries, rest) if objects else None


def _object_folder(obj: Path) -> Path | None:
    """The CMake target's object folder (``CMakeFiles/<t>.dir``) that holds ``obj``, if any."""
    return next((d for d in obj.parents if d.suffix == ".dir" and d.parent.name == "CMakeFiles"), None)


def _target_libraries(folder: Path, obj: Path) -> list[str]:
    """The libraries the CMake target whose object folder (``CMakeFiles/<t>.dir``) holds ``obj`` links:
    from its ``link.txt`` (Makefile generators) or its link statement's ``LINK_LIBRARIES`` in
    ``build.ninja`` (Ninja). Empty for a static library (archived, not linked) or another build system."""
    d = _object_folder(obj)
    if d is None:
        return []
    try:
        words = shlex.split((d / "link.txt").read_text("utf-8").splitlines()[0])
    except (OSError, ValueError, IndexError):
        words = _ninja_libraries(folder, d)
    else:
        if not any(w.startswith("-o") for w in words):  # `ar qc lib.a ...`: a static library, linked by none
            return []
        words = words[1:]
    kept: list[str] = []
    for i, w in enumerate(words):
        if w.startswith("-o") or (i and words[i - 1] == "-o"):
            continue  # the target's own output (a shared library's own file), not a library it links (#247)
        if w == "-framework":  # a macOS framework: the flag and its name (#247 review)
            kept += words[i : i + 2]
        elif _LIB_FLAG.match(w) or (_LIB_FILE.search(w) and not w.startswith("-")):
            kept.append(w if w.startswith("-") or Path(w).is_absolute() else str(folder / w))
    return kept


def _ninja_libraries(folder: Path, objects: Path) -> list[str]:
    """``LINK_LIBRARIES`` of the link statement in ``folder/build.ninja`` whose ``OBJECT_DIR`` is ``objects``."""
    try:
        lines = (folder / "build.ninja").read_text("utf-8").splitlines()
        want = objects.relative_to(folder).as_posix()
    except (OSError, ValueError):
        return []
    found: dict[str, str] = {}
    linking = False
    for line in lines:
        if line.startswith("build "):
            if linking and found.get("OBJECT_DIR") == want:
                break
            linking, found = "_LINKER__" in line.split(":", 2)[1] if ":" in line else False, {}
        elif linking and line.startswith("  ") and " = " in line:
            k, v = line.strip().split(" = ", 1)
            found[k] = v
    if not linking or found.get("OBJECT_DIR") != want:
        return []
    try:  # Ninja's escapes, then CMake's quoting of a path with spaces
        return shlex.split(found.get("LINK_LIBRARIES", "").replace("$ ", " ").replace("$:", ":").replace("$$", "$"))
    except ValueError:
        return []


def archiver(compiler: str) -> str | None:
    """The ``ar`` of the compiler's toolchain (``x86_64-w64-mingw32-ar`` beside a MinGW ``g++``), else
    ``ar`` or ``llvm-ar`` on PATH."""
    path = safe_env().get("PATH")
    name = Path(compiler.replace("\\", "/")).name
    prefix = re.sub(r"(g\+\+|c\+\+|clang\+\+)(-[\d.]+)?(\.exe)?$", "", name)
    near = str(Path(compiler).parent) if Path(compiler).parent != Path() else None
    for n in ([f"{prefix}ar"] if prefix else []) + ["ar", "llvm-ar"]:
        for where in (near, path):
            if where and (found := shutil.which(n, path=where)):
                return found
    return None


def default_compiler() -> str | None:
    path = safe_env().get("PATH")
    return next((c for n in ("c++", "g++", "clang++") if (c := shutil.which(n, path=path))), None)


def build_command(root: Path, file: Path) -> tuple[list[str], Path]:
    """The compiler, its flags and the folder to build ``file``'s stub in. Raises ``LookupError`` when
    there is no compiler, or only an MSVC-style one."""
    found = compile_command(root, file)
    if found is None:
        cxx = default_compiler()
        if cxx is None:
            raise LookupError("no C++ compiler found: add one to PATH or a compile_commands.json")
        return [cxx, "-std=c++17", f"-I{file.parent}", f"-I{root}", f"-I{root / 'include'}"], root
    cmd, cwd = found
    if Path(cmd[0].replace("\\", "/")).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}:
        raise LookupError("C++ blocks need GCC or Clang; MSVC-style compilers are not supported yet")
    if not any(a.startswith("-std=") and not _OLD_STD.match(a) for a in cmd):
        cmd.append("-std=c++17")  # the stub needs C++17; a later -std wins
    return cmd, cwd


def run_cpp_block(
    root: Path,
    block: CppBlock,
    limits: Limits,
    stop: Callable[[], bool] | None = None,
    code: ProjectCode | None = None,
    sanitize: bool = False,
) -> dict[str, Any]:
    """Build the stub and run it. ``status`` as for a Python block, or ``build_failed`` with ``build`` (the
    compiler's output). With ``sanitize``, built with AddressSanitizer and UndefinedBehaviorSanitizer and
    run with their reports on stderr (ADR-68). With ``code``, the project's other object files are
    offered to the linker as archives, so only the members the call needs are taken (a ``main``
    elsewhere stays out), with the target's libraries (ADR-66). Raises ``LookupError`` when no compiler
    (or, with ``code``, no ``ar``) is found, ``ValueError`` for arguments C++ cannot take."""
    cmd, cwd = build_command(root, block.file)
    source = stub(block)
    folder = Path(tempfile.mkdtemp(prefix="codeithax-cppblock-"))
    try:
        (folder / "stub.cpp").write_text(source, "utf-8")
        exe, answer = folder / "block.exe", folder / "result.json"
        linked: list[str] = []
        if code is not None:
            ar = archiver(cmd[0])
            if ar is None:
                raise LookupError("linking the project's code needs ar (or llvm-ar) beside the compiler or on PATH")
            archives: dict[str, str] = {}
            for part, objects in (("target", code.own), ("project", code.objects)):
                if not objects:
                    continue
                failed = _archive(ar, folder, part, objects, cwd, stop)
                if stop is not None and stop():  # stopped while archiving: a stop, as in the build (#247)
                    return {"status": "stopped", "stdout": "", "stderr": "", "duration_ms": 0, "exit_code": None}
                if failed is not None:
                    return {"status": "build_failed", "build": failed, "stdout": "", "stderr": "", "duration_ms": 0}
                archives[part] = str(folder / f"{part}.a")
            # the target's own objects and libraries first, then the rest, then the libraries again for
            # what the rest needs (a linker reads each archive once, in order)
            linked = [
                *([archives["target"]] if "target" in archives else []),
                *code.libraries,
                *([archives["project"], *code.libraries] if "project" in archives else []),
            ]
            if sys.platform != "darwin":  # GNU ld reads an archive once: a group is read until nothing new
                linked = ["-Wl,--start-group", *linked, "-Wl,--end-group"]  # is found (#247 review; ld64 does)
        build = [
            *cmd,
            "-g",
            "-O0",
            "-Wno-error=return-type",
            *(SANITIZE_FLAGS if sanitize else []),
            *_LINK_ONLY_USED,
            f"-I{HEADER_DIR}",
            str(folder / "stub.cpp"),
            *linked,
            "-o",
            str(exe),
        ]
        built = run_limited(build, cwd, BUILD_LIMITS, stop=stop)
        if built.timed_out and stop is not None and stop():
            return {"status": "stopped", "stdout": "", "stderr": "", "duration_ms": 0, "exit_code": None}
        if built.returncode != 0 or not exe.exists():
            text = (built.stderr + built.stdout)[-MAX_OUTPUT:].decode("utf-8", "replace").replace("\r\n", "\n")
            return {"status": "build_failed", "build": text, "stdout": "", "stderr": "", "duration_ms": 0}
        res = run_limited([str(exe), str(answer)], root, limits, env=SANITIZE_ENV if sanitize else None, stop=stop)
        out: dict[str, Any] = {
            "stdout": _text(res.stdout),
            "stderr": _without_stub_frames(_text(res.stderr), folder) if sanitize else _text(res.stderr),
            "duration_ms": round(res.duration_s * 1000),
            "exit_code": res.returncode,
        }
        if res.killed_for_memory:
            return {"status": "memory", **out}
        if res.timed_out:
            return {"status": "stopped" if stop is not None and stop() else "timeout", **out}
        try:
            got = json.loads(answer.read_bytes().decode("utf-8", "replace"))  # a value's bytes may not be UTF-8
        except (OSError, ValueError):
            return {"status": "crashed", **out}
        if got.get("status") == "crashed":  # the process ended before an answer was set
            return {"status": "crashed", **out}
        return {**got, **out}
    finally:
        shutil.rmtree(folder, ignore_errors=True)
