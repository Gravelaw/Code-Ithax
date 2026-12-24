# NAV-06: concepts

**Read** (2026-12-22): the README and docs of NVIDIA Auto Ontology (https://github.com/NVIDIA/auto-ontology)
and Wikipedia's "Knowledge graph" article. No source code was read.

**Ideas taken:** name the things a system is about and tie each to the real data; let the machine draft and a
person certify; keep where a definition came from; judge a layer by what it adds to answers.

**Different here:** the drafts come from names and docstrings in the index, with no model. They are computed
when asked for, and only a person's decisions are stored. Relations are the calls between the code of two
words, not a second graph.

**Built:** `services/concepts.py`, `GET /concepts`, `GET|PUT|DELETE /concept`, MCP `concepts`, the Find code screen (then called Ask), ADR-83.

**Left:** a glossary shared through git; what approved words add to `explore`.
