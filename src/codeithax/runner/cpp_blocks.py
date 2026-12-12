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


def _same(folder: Path, arg: str, file: Path) -> bool:
    if arg.startswith("-"):
        return False
    p = Path(arg) if Path(arg).is_absolute() else folder / arg
    try:
        return p.exists() and p.resolve().samefile(file)
    except OSError:
        return False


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
    root: Path, block: CppBlock, limits: Limits, stop: Callable[[], bool] | None = None
) -> dict[str, Any]:
    """Build the stub and run it. ``status`` as for a Python block, or ``build_failed`` with ``build`` (the
    compiler's output). Raises ``LookupError`` when no compiler is found, ``ValueError`` for arguments
    C++ cannot take."""
    cmd, cwd = build_command(root, block.file)
    source = stub(block)
    folder = Path(tempfile.mkdtemp(prefix="codeithax-cppblock-"))
    try:
        (folder / "stub.cpp").write_text(source, "utf-8")
        exe, answer = folder / "block.exe", folder / "result.json"
        build = [
            *cmd,
            "-g",
            "-O0",
            "-Wno-error=return-type",
            *_LINK_ONLY_USED,
            f"-I{HEADER_DIR}",
            str(folder / "stub.cpp"),
            "-o",
            str(exe),
        ]
        built = run_limited(build, cwd, BUILD_LIMITS, stop=stop)
        if built.timed_out and stop is not None and stop():
            return {"status": "stopped", "stdout": "", "stderr": "", "duration_ms": 0, "exit_code": None}
        if built.returncode != 0 or not exe.exists():
            text = (built.stderr + built.stdout)[-MAX_OUTPUT:].decode("utf-8", "replace").replace("\r\n", "\n")
            return {"status": "build_failed", "build": text, "stdout": "", "stderr": "", "duration_ms": 0}
        res = run_limited([str(exe), str(answer)], root, limits, stop=stop)
        out: dict[str, Any] = {
            "stdout": _text(res.stdout),
            "stderr": _text(res.stderr),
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
