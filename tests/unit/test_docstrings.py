"""Docstrings the Python adapter reads (IDX-02): of modules and classes as of functions."""

from __future__ import annotations

from codeithax.lang.python.adapter import PythonAdapter

CODE = b'''#!/usr/bin/env python
# A comment first.
"""What the file is for."""

class Cart:
    # A comment here too.
    r"""What a \\d cart is.

    More."""

    size = 1

    def add(self):
        "Adds."

class Bare:
    x = "not one"

def quiet():
    return "no"
'''


def test_docstrings_of_modules_classes_and_functions() -> None:
    docs = {d.qualname: d.docstring for d in PythonAdapter().extract("shop.py", CODE).definitions}
    assert docs == {
        "<module>": "What the file is for.",
        "Cart": "What a \\d cart is.\n\n    More.",
        "Cart.add": "Adds.",
        "Bare": None,
        "quiet": None,
    }
    assert PythonAdapter().extract("e.py", b"").definitions[0].docstring is None
