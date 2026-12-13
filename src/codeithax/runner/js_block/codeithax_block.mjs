// Call one JavaScript or TypeScript function with JSON arguments, in Node (RUN-01, ADR-59).
//
// Run as `node codeithax_block.mjs REQUEST RESULT`. REQUEST is a JSON file:
//   {"root": "/abs/project", "file": "/abs/project/src/cart.mjs", "qualname": "Cart.greet",
//    "method": true, "args": [], "init_args": []}
// The file is loaded with import(), so ES modules and CommonJS both load as Node loads them; a
// TypeScript file needs Node's own type stripping. The top-level name must be exported: by name, as
// the default export, or as a property of module.exports. A method is called on an instance built with
// `new` and init_args, a static method on the class, and a getter is read. A promise is awaited. The
// answer goes to RESULT, never to stdout. Only Node's own modules are used.
//
// The part between the SHARED markers is also written, as it is, into the scratch test that runs a
// block in the project's own Vitest or Jest (ADR-64): it uses only `inspect` from node:util, and
// reaches the code through the `load` function and the frames to leave out through `ours`.
import { writeFileSync, readFileSync } from "node:fs";
import { pathToFileURL, fileURLToPath } from "node:url";
import { inspect } from "node:util";

// SHARED START
const MAX_REPR = 10_000;
const MAX_JSON = 100_000;
function typeName(v) {
  if (v === null) return "null";
  if (typeof v !== "object" && typeof v !== "function") return typeof v;
  const name = v.constructor && typeof v.constructor.name === "string" ? v.constructor.name : "";
  if (name) return name;
  const tag = lazyTag(v); // a generator's constructor has no name: name it by its tag
  return tag || (typeof v === "function" ? "Function" : "Object");
}

const GENERATOR = Object.getPrototypeOf(function* () {}).prototype;
const ASYNC_GENERATOR = Object.getPrototypeOf(async function* () {}).prototype;
function lazyTag(v) {
  // "Generator" or "AsyncGenerator" for a real generator object (its body runs only when iterated), else "".
  try {
    if (GENERATOR.isPrototypeOf(v)) return "Generator";
    if (ASYNC_GENERATOR.isPrototypeOf(v)) return "AsyncGenerator";
  } catch {}
  return "";
}

function plain(v, depth) {
  // Whether v reads back from JSON equal to itself: no undefined, -0, NaN, class instances or cycles.
  if (depth > 100) return false;
  if (v === null || typeof v === "string" || typeof v === "boolean") return true;
  if (typeof v === "number") return Number.isFinite(v) && !Object.is(v, -0);
  if (Array.isArray(v)) {
    if (Object.getPrototypeOf(v) !== Array.prototype) return false;
    for (let i = 0; i < v.length; i++) if (!(i in v) || !plain(v[i], depth + 1)) return false;
    return true;
  }
  if (typeof v === "object") {
    const proto = Object.getPrototypeOf(v);
    if (proto !== Object.prototype && proto !== null) return false;
    return Object.values(v).every((x) => plain(x, depth + 1));
  }
  return false;
}

function shown(v) {
  try {
    return String(inspect(v, { depth: 4, breakLength: 120 })).slice(0, MAX_REPR);
  } catch (e) {
    return `<inspect failed: ${typeName(e)}>`;
  }
}

function value(v) {
  const out = { type: typeName(v), repr: shown(v) };
  if (v !== null && typeof v === "object" && lazyTag(v)) out.lazy = true; // ADR-77: not run yet
  if (plain(v, 0)) {
    const text = JSON.stringify(v);
    if (text.length <= MAX_JSON) out.json = v;
  }
  return out;
}

function error(e, phase, ours) {
  let message, stack;
  try {
    message = e instanceof Error ? String(e.message) : shown(e);
  } catch (err) {
    message = `<str failed: ${typeName(err)}>`;
  }
  try {
    stack = e instanceof Error && typeof e.stack === "string" ? e.stack : "";
  } catch {
    stack = "";
  }
  // Leave out the harness's own frames, which come after the project's.
  const lines = stack.split("\n").filter((l) => !ours(l));
  let type = typeName(e);
  try {
    if (e instanceof Error && typeof e.name === "string" && e.name) type = e.name;
  } catch {}
  // A transform's error (ts-jest's type errors) comes with colour codes of its own.
  const plainText = (t) => t.replace(/\u001b\[[0-9;]*m/g, "");
  message = plainText(message).slice(0, MAX_REPR);
  return { phase, type, message, traceback: plainText(lines.join("\n")).slice(-50_000) };
}

function exported(ns, name) {
  if (Object.hasOwn(ns, name) && name !== "default") return ns[name];
  const d = ns.default;
  if (typeof d === "function" && d.name === name) return d;
  if (d !== null && (typeof d === "object" || typeof d === "function") && Object.hasOwn(d, name)) return d[name];
  throw new ReferenceError(`${name} is not exported by this file, so it cannot be reached to run`);
}

function member(cls, name) {
  // "get" for a getter, "call" for a method, "field" when the prototypes do not hold it (a class field
  // such as `go = () => ...` is the instance's own); a setter alone, or nothing callable, cannot run.
  for (let p = cls.prototype; p && p !== Object.prototype; p = Object.getPrototypeOf(p)) {
    const d = Object.getOwnPropertyDescriptor(p, name);
    if (!d) continue;
    if (typeof d.get === "function") return "get";
    if (typeof d.value === "function") return "call";
    throw cannotRun(cls, name);
  }
  return "field";
}

function cannotRun(cls, name) {
  return new ReferenceError(`${name} is no method or getter of ${cls.name}, so it cannot be run`);
}

async function call(req, load, ours) {
  let phase = "import";
  try {
    const ns = await load();
    const [top, ...rest] = req.qualname.split(".");
    let target = exported(ns, top);
    const last = rest.pop();
    for (const part of rest) target = target[part];
    let got;
    if (last === undefined) {
      phase = "call";
      got = target(...(req.args || []));
    } else if (req.method && typeof target === "function" && !Object.hasOwn(target, last)) {
      const how = member(target, last);
      phase = "init";
      const instance = new target(...(req.init_args || []));
      phase = "call";
      if (how === "field" && typeof instance[last] !== "function") throw cannotRun(target, last);
      got = how === "get" ? instance[last] : instance[last](...(req.args || []));
    } else {
      phase = "call";
      const fn = target[last];
      got = typeof fn === "function" ? fn.apply(target, req.args || []) : fn;
    }
    if (got !== null && typeof got === "object" && typeof got.then === "function") got = await got;
    return { status: "returned", value: value(got) };
  } catch (e) {
    return { status: "raised", error: error(e, phase, ours) };
  }
}
// SHARED END

const SELF = fileURLToPath(import.meta.url);
const ours = (line) => line.includes(SELF) || line.includes(pathToFileURL(SELF).href);

const req = JSON.parse(readFileSync(process.argv[2], "utf-8"));
process.chdir(req.root);
const out = await call(req, () => import(pathToFileURL(req.file).href), ours);
writeFileSync(process.argv[3], JSON.stringify(out), "utf-8");
// The answer is written: a timer or open handle the code left never holds the run open.
process.exit(0);
