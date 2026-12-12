# ADPT-06: combined graph and code view

**Where the idea came from.** Sourcetrail, and NumbatUI, which continues it, show a graph of the
selected symbol beside the code of every place that uses it. The spec lists this as ADPT-06
(`docs/product/spec.md`, "Features adopted from GitNexus and NumbatUI"). The idea comes from that
public description and from how the tools behave. NumbatUI is GPL-3.0 and Sourcetrail is GPL-3.0.
No source from either was read, copied or consulted to build this.

**What Code-Ithax builds.** The design is our own, written from the spec, `architecture.md` ("How each
feature is built") and `design/system/Screens.md`:
- A **Code** column beside the Explorer's Focus graph.
- Each use from `/references` is shown as two lines either side, read from `/source`.
- Uses in one file whose lines touch share a snippet.
- It reads the same pages and filters as the inspector's References.
- Clicking a use focuses the symbol it is in.

**Improvements over the original.**
- It runs in the browser on the local server.
- It covers Python, which NumbatUI leaves out.
- It shows each use's confidence and resolver, and marks disputed calls.

**Built:** `web/packages/ui-core/src/views/explorer/CodeSnippets.tsx` (#97).

**Left:**
- Move it into `ui-core`.
- Mount it in the VS Code and JupyterLab hosts.
