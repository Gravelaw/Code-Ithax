import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { type Tokens, toCss, toTs } from "../src/tokens/generate.ts";

const here = dirname(fileURLToPath(import.meta.url));
const source = join(here, "../../../../design/system/tokens.json");
const out = join(here, "../src/generated");
const tokens = JSON.parse(readFileSync(source, "utf-8")) as Tokens;
mkdirSync(out, { recursive: true });
writeFileSync(join(out, "tokens.css"), toCss(tokens));
writeFileSync(join(out, "tokens.ts"), toTs(tokens));
