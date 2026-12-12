"""Blocks in `.tsx` files run in the project's real Vitest or Jest, with its transforms, path aliases
and jsdom (RUN-01, ADR-64).

Each sample in ``tests/fixtures/blocks_runner/`` has a `.tsx` module with JSX, a DOM call, a TypeScript
enum Node's type stripping cannot run, and an `@/` alias; it is copied, indexed, trusted and run through
the services. Skipped unless ``CODEITHAX_E2E_NODE_MODULES`` names a node_modules folder with vitest,
jsdom, jest, jest-environment-jsdom, ts-jest and typescript (checked with Vitest 5.1 and Jest 30.5).
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from codeithax.core.trust import set_trusted
from codeithax.services.core import Services

FIXTURES = Path(__file__).parent.parent / "fixtures" / "blocks_runner"
NODE_MODULES = os.environ.get("CODEITHAX_E2E_NODE_MODULES", "")
PACKAGES = {
    "vitest": ("vitest", "jsdom"),
    "jest": ("jest", "jest-environment-jsdom", "ts-jest", "typescript"),
}


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


def _sample(framework: str, tmp_path: Path) -> Path:
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    lacking = [p for p in PACKAGES[framework] if not (Path(NODE_MODULES) / p / "package.json").is_file()]
    if not NODE_MODULES or lacking:
        pytest.skip(f"CODEITHAX_E2E_NODE_MODULES lacks {', '.join(lacking)}")
    root = tmp_path / framework
    shutil.copytree(FIXTURES / framework, root)
    (root / "node_modules").symlink_to(Path(NODE_MODULES).resolve(), target_is_directory=True)
    set_trusted(root, True)
    return root


def _run(services: Services, wid: str, symbol: str, **kw: Any) -> dict[str, Any]:
    job = services.start_block_run(wid, symbol, timeout_s=120, max_rss_mb=2048, **kw)["job_id"]
    services.jobs.wait(job, timeout=180)
    got = services.job_status(wid, job)
    assert got["state"] == "done", got
    return dict(got["result"])


@pytest.mark.parametrize("framework", ["vitest", "jest"])
def test_tsx_blocks_run_in_the_real_runner(framework: str, tmp_path: Path, services: Services) -> None:
    root = _sample(framework, tmp_path)
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)

    title = _run(services, wid, "ts:src/view.tsx:title", inputs={"args": [3]})
    assert title["status"] == "returned" and title["value"]["json"] == "n=3:1", json.dumps(title)[
        :3000
    ]  # jsdom, enum, alias
    assert title["runner"] == framework
    badge = _run(services, wid, "ts:src/view.tsx:Badge", inputs={"args": [{"n": 2}]})
    assert badge["value"]["json"] == {"tag": "b", "children": ["n=2:1"]}, badge  # JSX
    bump = _run(services, wid, "ts:src/view.tsx:Counter.bump", inputs={"args": [5]})
    assert bump["value"]["json"] == 5, bump
    boom = _run(services, wid, "ts:src/view.tsx:boom")
    err = boom["error"]
    assert err["phase"] == "call" and err["type"] == "TypeError" and err["message"] == "no badge", boom
    assert "view.tsx:38" in err["traceback"] and "codeithax-block" not in err["traceback"]  # source-mapped
    assert sorted(p.name for p in (root / "src").iterdir()) == ["util.ts", "view.tsx"]
