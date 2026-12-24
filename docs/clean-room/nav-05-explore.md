# NAV-05: explore

**Where the ideas came from.** The owner asked for the ideas behind three projects to be joined in one
graph, not wrapped. Only their READMEs and public documentation were read; no source was read, copied or
consulted, though all three licences (MIT, Apache-2.0, Apache-2.0) are permissive.

| Project | Idea taken | Limit seen | What Code-Ithax does |
|---|---|---|---|
| [CodeGraph](https://github.com/colbymchenry/codegraph) | One call answers a question with the source and the calls between the symbols | Its README reports that its answers leave about 80% more text in the agent's context at the end of a session | A token budget on every answer, and `known` so code is sent once |
| [Headroom](https://github.com/headroomlabs-ai/headroom) | Shrink what an agent reads, and keep a way back to the original | Compresses text after a tool made it, so it needs a cache of originals | The answer is made small to begin with; a symbol ID is the way back (`expand`), so nothing is cached |
| [NVIDIA Auto Ontology](https://github.com/NVIDIA/auto-ontology) | A map from the words people use to the data behind them, drafted by machine, certified by people, and judged by the lift it gives | For databases; its draft needs a model | Question words matched one by one, with words alike in code; a question set measures the lift (`scripts/bench_explore.py`) |

**Evidence for a budget.** In RepoGraph (ICLR 2025, table 4), giving a model the flattened 2-hop graph
around a symbol (about 10,500 tokens) solved fewer issues than no graph (26.0% against 27.3%); the 1-hop
graph (about 2,300 tokens) solved more (29.7%).

**Built:** `services/explore.py`, `GET /explore`, MCP `explore`, ADR-82.

The project's own concepts came with NAV-06, and the Find code screen in the app (then called Ask) shows both.
