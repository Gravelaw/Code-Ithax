"""The function name in an Itanium C++ ABI mangled symbol (``_ZN4shop4Cart5totalEv`` -> ``total``).

Only the name a frame is matched by is read: the last component of the (nested) name, a constructor as
its class (``C1``..``C5``) and a destructor as ``~`` and its class (``D0``..``D5``). Scopes, template
arguments and parameter types are skipped, not printed. Anything this does not follow (operators, local
entities ``_ZZ``, special names ``_ZT``/``_ZGV``, odd encodings) gives None, and the name is kept as it was
printed. Written from the ABI's grammar (itanium-cxx-abi.github.io); no program is run (ADR-50 addendum 5).
"""

from __future__ import annotations

import re

_SUBST = re.compile(r"S[0-9A-Z]*_|S[tabsiod]|T[0-9]*_|Ut[0-9]*_")  # substitutions, template params, unnamed types
_OPENERS = frozenset("INFXJZ")  # constructs that end with E: args, names, functions, exprs, packs, locals
_D_TYPES = frozenset("pnaciusfdeh")  # Dp (pack), Dn (nullptr_t), Da (auto), Di/Ds/Du/Df/Dd/De/Dh types
_LITERAL = re.compile(r"L(?:D[a-z]|[a-z])n?[0-9]*E")  # an integer or bool template argument: Li7E, Lb1E
_CLOSE_CLOSURE = re.compile(r"[0-9]*_")  # after a lambda's "Ul<params>E": its number


class _Bad(ValueError):
    pass


def _source_name(text: str, i: int) -> tuple[str, int]:
    """``<length><identifier>`` at ``i``: the identifier and the index after it."""
    j = i
    while j < len(text) and text[j].isdigit():
        j += 1
    n = int(text[i:j])
    if n <= 0 or j + n > len(text):
        raise _Bad(text)
    return text[j : j + n], j + n


def _skip_balanced(text: str, i: int) -> int:
    """From an opener (``I``, ``N``...) at ``i`` to the index after its closing ``E``. Every construct that
    ends with ``E`` is counted, so an inner one never closes an outer one; what is not followed raises."""
    stack: list[str] = []
    while i < len(text):
        c = text[i]
        if c.isdigit():
            i = _source_name(text, i)[1]
            continue
        if (m := _LITERAL.match(text, i)) is not None:
            i = m.end()
            continue
        if (m := _SUBST.match(text, i)) is not None:
            i = m.end()
            continue
        if c == "L" and text.startswith("L_Z", i):  # an external name as an argument: L _Z <encoding> E
            stack.append("L")
            i += 3
            continue
        if c == "U" and text.startswith("Ul", i):  # a lambda's closure type: Ul <params> E [n] _
            stack.append("U")
            i += 2
            continue
        if c == "D" and i + 1 < len(text):
            if text[i + 1] in "tT":
                stack.append("D")
            elif text[i + 1] not in _D_TYPES:
                raise _Bad(text)
            i += 2
            continue
        if c in _OPENERS:
            stack.append(c)
        elif c == "E":
            if not stack:
                raise _Bad(text)
            if stack.pop() == "U":
                m = _CLOSE_CLOSURE.match(text, i + 1)
                if m is None:
                    raise _Bad(text)
                i = m.end() - 1
            if not stack:
                return i + 1
        elif c in "LU":  # another literal form or a vendor qualifier: not followed
            raise _Bad(text)
        i += 1
    raise _Bad(text)


def function_name(symbol: str) -> str | None:
    """The unqualified function name of a mangled symbol, or None when it is not one this reads."""
    text = symbol.split(".", 1)[0]  # GCC clones: "_Z3fooi.cold", "_Z3fooi.isra.0"
    if not text.startswith("_Z") or len(text) < 4:
        return None
    try:
        i = 2
        if text[i] == "L":  # internal linkage
            i += 1
        nested = text[i] == "N"
        if nested:
            i += 1
            while i < len(text) and text[i] in "rVKRO":  # cv- and ref-qualifiers of a member function
                i += 1
        last: str | None = None
        while i < len(text):
            c = text[i]
            if c.isdigit():
                last, i = _source_name(text, i)
            elif text.startswith("St", i):
                i += 2
                continue  # std:: before the name, nested or not: "_ZSt9terminatev"
            elif (m := _SUBST.match(text, i)) is not None:
                i = m.end()
                last = None  # a substitution's own name is not spelled out here
            elif c == "I":
                i = _skip_balanced(text, i)
            elif c == "C" and i + 1 < len(text) and text[i + 1] in "12345":
                i += 2  # a constructor is named after its class, the component before it
            elif c == "D" and i + 1 < len(text) and text[i + 1] in "012345":
                last = None if last is None else "~" + last
                i += 2
            elif c == "B":  # an ABI tag: "B5cxx11"
                i = _source_name(text, i + 1)[1]
            else:
                break
            if not nested:
                if i < len(text) and text[i] == "I":
                    i = _skip_balanced(text, i)
                break
        if nested and (i >= len(text) or text[i] != "E"):
            return None
        return last
    except (_Bad, ValueError, IndexError):
        return None
