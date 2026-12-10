"""Write the REST API's OpenAPI schema for the generated TypeScript client (web/packages/api-client).

Run after changing a route: uv run python scripts/export_openapi.py
tests/unit/test_openapi.py fails while the committed schema is out of date.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "web" / "packages" / "api-client" / "openapi.json"


def schema() -> dict[str, Any]:
    from codeithax.api.app import create_app
    from codeithax.services.core import Services

    services = Services(workers=1)
    try:
        return create_app(services, "schema-export", 0).openapi()
    finally:
        services.close()


def render() -> str:
    return json.dumps(schema(), indent=2, sort_keys=True) + "\n"


def main() -> int:
    TARGET.write_text(render(), "utf-8")
    print(f"wrote {TARGET.relative_to(ROOT)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
