"""JavaScript and TypeScript test runners: Vitest, Jest and Mocha (Build Plan, Phase 2)."""

from codeithax.tests_sub.js.common import RunnerMissing
from codeithax.tests_sub.js.runners import Jest, JsRunner, Mocha, Vitest

RUNNERS: tuple[type[JsRunner], ...] = (Vitest, Jest, Mocha)

__all__ = ["RUNNERS", "Jest", "JsRunner", "Mocha", "RunnerMissing", "Vitest"]
