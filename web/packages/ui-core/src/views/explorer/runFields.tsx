import type { components } from "@codeithax/api-client";

export type Param = components["schemas"]["BlockParamOut"];
type Filled = { args: unknown[]; kwargs: Record<string, unknown> };

const TEXT =
  /^(str|string|(const )?(std::)?string(_view)?( const)? ?&{0,2}|const char ?\*|char const ?\*|str \| None|None \| str|Optional\[str\]|string \| (null|undefined))$/;
const NOT_TEXT =
  /^(int|float|bool|number|boolean|double|long|unsigned|size_t|list|dict|tuple|set|Array|Record)\b|\[\]$/;
const PYTHON: Record<string, unknown> = { True: true, False: false, None: null };

/** What was typed for a parameter, as the value to send. A text parameter takes the words as typed (or in
 * quotes, as JSON); another takes JSON, Python's True, False and None too, and any other word as text unless
 * its type says it is none. Undefined: not readable. */
export function readValue(typed: string, type: string | null): { value: unknown } | undefined {
  const text = typed.trim();
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch {
    if (TEXT.test(type ?? ""))
      return text === "None" && /None|Optional/.test(type ?? "") ? { value: null } : { value: text };
    if (Object.hasOwn(PYTHON, text)) return { value: PYTHON[text] };
    // Something that begins as JSON does is a slip in it, not text.
    return /^[[{"\d-]/.test(text) || NOT_TEXT.test(type ?? "") ? undefined : { value: text };
  }
  if (!TEXT.test(type ?? "") || typeof value === "string") return { value };
  return value === null && /null|undefined|None|Optional/.test(type ?? "") ? { value } : { value: text };
}

/** Own keys only: a parameter may be called `constructor`. */
const typedFor = (typed: Record<string, string>, p: Param) => (Object.hasOwn(typed, p.name) ? typed[p.name] : "") ?? "";

/** The typed fields (by parameter name) as a call's arguments, or what is wrong with them. One left empty is
 * left out, so its default holds; in Python the ones after it then go by name. */
export function fill(params: Param[], typed: Record<string, string>, python: boolean): Filled | string {
  const out: Filled = { args: [], kwargs: {} };
  let skipped: string | undefined;
  for (const p of params) {
    const text = typedFor(typed, p).trim();
    if (!text) {
      if (p.required) return `${p.name} needs a value.`;
      if (p.kind.startsWith("positional")) skipped ??= p.name;
      continue;
    }
    const read = readValue(text, p.kind === "rest" || p.kind === "keywords" ? "list" : p.type);
    if (!read) return `${p.name}: write it as JSON, like 5, true, [1, 2] or {"a": 1}.`;
    const { value } = read;
    if (p.kind === "keywords") {
      if (typeof value !== "object" || value === null || Array.isArray(value))
        return `${p.name} takes a JSON object, like {"x": 1}.`;
      const twice = Object.keys(value).find((k) => Object.hasOwn(out.kwargs, k));
      if (twice !== undefined) return `${twice} has a value in its own field: leave it out of ${p.name}.`;
      Object.assign(out.kwargs, value);
    } else if (p.kind === "keyword") out.kwargs[p.name] = value;
    else if (p.kind === "rest" && !Array.isArray(value)) return `${p.name} takes a JSON array, like [1, 2].`;
    else if (skipped && !(python && p.kind === "positional"))
      return `Fill in ${skipped} too: ${p.name} comes after it.`;
    else if (skipped) out.kwargs[p.name] = value;
    else if (Array.isArray(value) && p.kind === "rest") out.args.push(...value);
    else out.args.push(value);
  }
  return out;
}

/** A value as it would be typed for a parameter: text without quotes when it reads back as the same text (a
 * one-line field drops line breaks), else JSON. Undefined: nothing typed there gives this value (a number for a text parameter). */
function write(value: unknown, type: string | null): string | undefined {
  const json = JSON.stringify(value);
  const forms =
    typeof value === "string" && value && value.trim() === value && !/\p{Cc}/u.test(value) ? [value, json] : [json];
  return forms.find((f) => {
    const read = readValue(f, type);
    return read && JSON.stringify(read.value) === json;
  });
}

/** `fill` the other way round: a saved call's arguments as the fields to type. Undefined when they do not fit
 * these parameters (the code changed since, say). */
export function spread(
  params: Param[],
  args: unknown[] = [],
  kwargs: Record<string, unknown> = {},
): Record<string, string> | undefined {
  const values = new Map<Param, unknown>();
  const byOrder = params.filter((p) => p.kind.startsWith("positional"));
  args.slice(0, byOrder.length).forEach((v, i) => {
    values.set(byOrder[i] as Param, v);
  });
  const more = args.slice(byOrder.length);
  const rest = params.find((p) => p.kind === "rest");
  if (more.length > 0 && !rest) return undefined;
  if (more.length > 0 && rest) values.set(rest, more);
  const others: [string, unknown][] = [];
  for (const [name, v] of Object.entries(kwargs)) {
    const p = params.find((x) => x.name === name && (x.kind === "positional" || x.kind === "keyword"));
    if (p && values.has(p)) return undefined;
    if (p) values.set(p, v);
    else others.push([name, v]);
  }
  const keywords = params.find((p) => p.kind === "keywords");
  if (others.length > 0 && !keywords) return undefined;
  if (others.length > 0 && keywords) values.set(keywords, Object.fromEntries(others));
  const out: [string, string][] = [];
  for (const [p, v] of values) {
    const text = write(v, p.kind === "rest" || p.kind === "keywords" ? "list" : p.type);
    if (text === undefined) return undefined;
    out.push([p.name, text]);
  }
  return Object.fromEntries(out);
}

function hintOf(p: Param): string {
  if (p.kind === "rest") return "any number, like [1, 2]";
  if (p.kind === "keywords") return 'any, like {"x": 1}';
  if (p.default !== null) return `${p.default} if left empty`;
  return p.required ? "" : "can be left empty";
}

/** A field for each parameter of a call, under its name and type (Screens.md "Run"). */
export function ParamFields(props: {
  legend: string;
  params: Param[];
  typed: Record<string, string>;
  onChange: (typed: Record<string, string>) => void;
}) {
  return (
    <fieldset className="cx-run-params">
      <legend className="cx-field-label">{props.legend}</legend>
      {props.params.length === 0 && <p className="cx-faint">It takes no arguments.</p>}
      {props.params.map((p) => (
        <label key={p.name} className="cx-field-label">
          <span>
            <span className="cx-mono">{p.name}</span> {p.type && <span className="cx-faint cx-mono">{p.type}</span>}
          </span>
          <input
            className="cx-input cx-mono"
            value={typedFor(props.typed, p)}
            placeholder={hintOf(p)}
            aria-required={p.required}
            onChange={(e) => props.onChange({ ...props.typed, [p.name]: e.target.value })}
          />
        </label>
      ))}
    </fieldset>
  );
}
