# ADPT-02: execution flows

**Where the idea came from.** GitNexus describes "processes": execution flows traced from entry points
through the call graph. The spec lists this as ADPT-02 (`docs/product/spec.md`, "Features adopted from
GitNexus and NumbatUI"). The idea comes from that public description. GitNexus is PolyForm
Noncommercial. No source from it was read, copied or consulted to build this.

**What Code-Ithax builds.** The design is our own, written from the spec, `architecture.md` ("How each
feature is built") and ADR-51:
- Entry points come from each framework's own documented way of declaring a route or command (FastAPI,
  Flask, Django, click, typer, Express), from `main` guards and C++ `main`, and from tests.
- Flows are walked over the call edges on request, so they always match the index.
- Each step is marked covered when a test's coverage ran it, and each call observed when a test run saw
  it.

**Improvements over the original.**
- Coverage and runtime evidence confirm static paths.
- C++ and tests are entry points too.
- Each call keeps its confidence and resolver, and disputed calls are left out unless asked for.

**Built:** `lang/entries.py`, `services/flows.py`, `GET /flows`, `GET /flows/trace`, MCP
`list_entry_points` and `trace_flow`.

**Left:** inline handlers, class-based Django views, console scripts from `pyproject.toml`; flows in the
web app.
