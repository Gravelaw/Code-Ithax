"""JavaScript and TypeScript test runners: Vitest, Jest and Mocha (Build Plan, Phase 2)."""

from codeithax.tests_sub.js.adapters import JestAdapter, JsAdapter, MochaAdapter, VitestAdapter
from codeithax.tests_sub.js.common import RunnerMissing
from codeithax.tests_sub.js.runners import Jest, JsRunner, Mocha, Vitest

RUNNERS: tuple[type[JsRunner], ...] = (Vitest, Jest, Mocha)
ADAPTERS: tuple[type[JsAdapter], ...] = (VitestAdapter, JestAdapter, MochaAdapter)

__all__ = [
    "ADAPTERS",
    "RUNNERS",
    "Jest",
    "JestAdapter",
    "JsAdapter",
    "JsRunner",
    "Mocha",
    "MochaAdapter",
    "RunnerMissing",
    "Vitest",
    "VitestAdapter",
]
