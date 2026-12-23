import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useRef, useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { said } from "../Announcer.tsx";
import { JobRetry } from "../JobRetry.tsx";
import { useJobRun } from "../jobs.ts";
import { msText } from "../words.ts";
import { CaseExport } from "./CaseExport.tsx";
import { fill, ParamFields, spread } from "./runFields.tsx";

/** What a block run gives back (ADR-57), as the `blocks.run` job's result. */
export type BlockResult = {
  status: "returned" | "raised" | "timeout" | "memory" | "stopped" | "crashed" | "build_failed";
  // The compiler's output (redacted) when a C++ block did not build (ADR-63).
  build?: string | null;
  // `json` is left out when the value has no JSON form, or when it held a secret (`redacted`).
  value?: { type: string; repr: string; json?: unknown; redacted?: boolean | null } | null;
  error?: {
    phase: "import" | "init" | "call";
    type: string;
    message: string;
    traceback: string;
    error_id?: string | null;
    repeated?: boolean | null;
  } | null;
  stdout: string;
  stderr: string;
  duration_ms: number;
  exit_code: number | null;
  // Where a JavaScript or TypeScript block ran (ADR-64): the project's Vitest or Jest, or plain Node.
  runner?: "vitest" | "jest" | "node" | null;
  // How many object files of the project's build a C++ block was linked against, when its call needed
  // other files' code (ADR-66); the target's libraries are linked too but not counted.
  linked?: number | null;
  // A C++ crash run again with the sanitizers (ADR-68): when true, `error` holds the sanitizer's type,
  // message and report (as `traceback`), traced like a raise.
  sanitized?: boolean | null;
  // Why a crash run again with the sanitizers gave no report, when `sanitized` is false (ADR-68): its
  // build failed, it went over a limit, or it printed none. A clause in lower case.
  sanitize_note?: string | null;
};

type Inputs = {
  args?: unknown[];
  kwargs?: Record<string, unknown>;
  init_args?: unknown[];
  init_kwargs?: Record<string, unknown>;
};
export type Fields = { args: string; kwargs: string; init_args: string; init_kwargs: string };

const RUNNER: Record<string, string> = { vitest: "the project's Vitest", jest: "the project's Jest", node: "Node" };

/** Files that stay in Node in a Jest project, as the server keeps them (ADR-64: Jest's default patterns
 * take no `.test.mjs` scratch test, nor load one). */
const JEST_IN_NODE = [".mjs", ".cjs", ".mts", ".cts"];
/** The file of a symbol ID: `<lang>:<path>:<qualname>`. */
const fileOf = (id: string) => id.split(":")[1] ?? "";

const PHASE = {
  import: "while importing its module",
  init: "while making the instance",
  call: "during the call",
} as const;

/** A type as a person writes it: `KeyError`, not `builtins.KeyError`. */
const typeName = (t: string) => t.replace(/^builtins\./, "");

/** The input fields a run takes: keyword arguments only in Python, a constructor's only for a method. */
export function partsOf(method: boolean, python: boolean): [keyof Fields, "array" | "object", string][] {
  const all: [keyof Fields, "array" | "object", string, boolean][] = [
    ["init_args", "array", "Constructor arguments", method],
    ["init_kwargs", "object", "Constructor keyword arguments", method && python],
    ["args", "array", "Arguments", true],
    ["kwargs", "object", "Keyword arguments", python],
  ];
  return all.filter(([, , , on]) => on).map(([key, kind, label]) => [key, kind, label]);
}

/** The typed fields as inputs, or what is wrong with them: each is JSON, an array or an object. Fields the
 * language does not take are left out. */
export function parseInputs(f: Fields, method: boolean, python = true): Inputs | string {
  const out: Inputs = {};
  for (const [key, kind, label] of partsOf(method, python)) {
    const text = f[key].trim();
    if (!text) continue;
    let value: unknown;
    try {
      value = JSON.parse(text);
    } catch {
      return `${label} are not valid JSON.`;
    }
    const ok =
      kind === "array" ? Array.isArray(value) : typeof value === "object" && value !== null && !Array.isArray(value);
    if (!ok) return `${label} must be a JSON ${kind === "array" ? "array, like [1, 2]" : 'object, like {"x": 1}'}.`;
    (out as Record<string, unknown>)[key] = value;
  }
  return out;
}

/** Text as the run wrote it, in a labelled block. */
const Out = ({ label, text }: { label: string; text: string }) => (
  <figure className="cx-run-figure" aria-label={label}>
    <pre className="cx-run-out cx-mono">{text}</pre>
  </figure>
);

const show = (v: unknown) => (v === undefined ? "" : JSON.stringify(v));

/** Whether an exported test can check this result: a value with a JSON form, or an exception raised by
 * the call itself (the server refuses others). */
export function checkable(r: BlockResult): boolean {
  if (r.status === "returned") return Boolean(r.value && "json" in r.value && !r.value.redacted);
  return r.status === "raised" && r.error?.phase === "call";
}

/** A finished run in words: what came back or what stopped it, then its output. */
export function RunResult({ r, timeout, memory }: { r: BlockResult; timeout: number; memory: number }) {
  return (
    <section aria-label="Run result">
      <p className={r.status === "returned" ? undefined : "cx-empty"}>
        {r.status === "returned" && `Returned ${typeName(r.value?.type ?? "a value")} in ${msText(r.duration_ms)}.`}
        {r.status === "raised" &&
          r.error &&
          `Raised ${typeName(r.error.type)} ${PHASE[r.error.phase] ?? r.error.phase}: ${r.error.message}`}
        {r.status === "timeout" && `Stopped at the time limit of ${timeout} s.`}
        {r.status === "memory" && `Stopped: it used more than the memory limit of ${memory} MB.`}
        {r.status === "stopped" && "Stopped before it finished."}
        {r.status === "crashed" &&
          (r.error
            ? `Crashed: ${typeName(r.error.type)}: ${r.error.message}`
            : `The run's process ended without an answer (exit code ${r.exit_code ?? "unknown"}).`)}
        {r.status === "build_failed" && "It did not build, so nothing ran. The compiler said:"}
      </p>
      {r.runner && <p className="cx-faint">Ran in {RUNNER[r.runner] ?? r.runner}.</p>}
      {r.linked != null && (
        <p className="cx-faint">
          Its call needed other files' code, so it was built again against the project's build: {r.linked}{" "}
          {r.linked === 1 ? "object file" : "object files"} from the project's build linked.
        </p>
      )}
      {r.status === "crashed" && r.sanitized === false && (
        <p className="cx-faint">
          {r.sanitize_note
            ? `It was run again with the sanitizers, which gave no report: ${r.sanitize_note}.`
            : "It was run again with the sanitizers, which gave no report."}
        </p>
      )}
      {r.build && <Out label="Build output" text={r.build} />}
      {r.value && <Out label="Value" text={r.value.repr} />}
      {r.value?.redacted && (
        <p className="cx-faint">The value held a secret, so it is hidden here and an exported test cannot check it.</p>
      )}
      {r.error?.traceback && (
        <Out label={r.status === "crashed" ? "Sanitizer report" : "Traceback"} text={r.error.traceback} />
      )}
      {r.error?.error_id && (
        <p className="cx-faint">
          {r.error.repeated ? "Seen before: " : "Traced as an error: "}
          <Link to="/errors" search={{ error: r.error.error_id }} className="cx-link">
            open it on Errors
          </Link>
        </p>
      )}
      {r.stdout && <Out label="Output" text={r.stdout} />}
      {/* A sanitized crash's error output is its report, shown above already. */}
      {r.stderr && !(r.sanitized && r.stderr === r.error?.traceback) && <Out label="Error output" text={r.stderr} />}
    </section>
  );
}

/** Run a Python, JavaScript, TypeScript or C++ function or method with JSON inputs (RUN-01..03, ADR-57, ADR-59, ADR-63;
 * Screens.md "Run"): arguments, keyword arguments in Python and, for a method, the constructor's; a time
 * and a memory limit; the result as it comes back; named cases to keep inputs and run them again, and,
 * in Python, to export as a test. Runs only in a trusted workspace. */
export function RunPanel({ ws, id, method, lang = "py" }: { ws: string; id: string; method: boolean; lang?: string }) {
  const python = lang === "py";
  // Cases turn into a pytest file, or for JavaScript and TypeScript a test for the project's Vitest or
  // Jest; the server refuses a block that runs in Node, and says why.
  const exportable = python || lang === "js" || lang === "ts";
  const where =
    lang === "cpp"
      ? "Builds a small program with the project's C++ compiler and calls it"
      : python
        ? "Calls it in the project's Python"
        : `Calls it in the project's Vitest or Jest when it has one, otherwise in Node${
            JEST_IN_NODE.some((x) => fileOf(id).endsWith(x))
              ? " (Jest runs no .mjs, .cjs, .mts or .cts file, so a Jest project runs it in Node)"
              : ""
          }`;
  const api = useApi();
  const client = useQueryClient();
  const [fields, setFields] = useState<Fields>({ args: "", kwargs: "", init_args: "", init_kwargs: "" });
  // What is typed for each parameter: the constructor's and the call's own.
  const [forInit, setForInit] = useState<Record<string, string>>({});
  const [forCall, setForCall] = useState<Record<string, string>>({});
  // Under "symbol", so it is read again when the code changes. Without it, or for a part whose parameters
  // could not be read, the form asks for the whole list as JSON.
  const takes = useQuery({
    queryKey: ["symbol", ws, id, "params"],
    retry: false, // the raw fields work without it
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/blocks/params", { params: { path: { ws }, query: { id } } })).data),
  });
  // The parts shown as JSON though the parameters are known: asked for, or the case last loaded (its name)
  // does not fit them.
  const [misfit, setMisfit] = useState<{ name?: string; init: boolean; call: boolean }>();
  const init = method ? (misfit?.init ? null : (takes.data?.init ?? null)) : [];
  const params = misfit?.call ? null : (takes.data?.params ?? null);
  const [timeout, setTimeLimit] = useState(10);
  const [memory, setMemory] = useState(512);
  const [invalid, setInvalid] = useState<string>();
  const [name, setName] = useState("");
  // A case waiting for "Delete this case" to be pressed.
  const [deleting, setDeleting] = useState<string>();
  // The case whose export is open, and the case of the latest start that the server took (none for typed
  // inputs).
  const [exporting, setExporting] = useState<string>();
  const [caseRun, setCaseRun] = useState<string>();
  // What the next start sends: typed inputs, or a saved case.
  const body = useRef<{ inputs?: Inputs; case_id?: string }>({});
  // The limits of the run shown, for its words.
  const [limits, setLimits] = useState({ timeout: 10, memory: 512 });
  const run = useJobRun(
    ws,
    async () =>
      must(
        (
          await api.POST("/api/v1/ws/{ws}/blocks/run", {
            params: { path: { ws } },
            body: { symbol_id: id, ...body.current, timeout_s: timeout, max_rss_mb: memory },
          })
        ).data,
      ),
    "block run",
    ["errors"],
    // Read from the body of this start: a refused start leaves the last run's case as it was.
    () => setCaseRun(body.current.case_id),
  );
  const stop = useMutation({
    mutationFn: async (job: string) =>
      must((await api.POST("/api/v1/ws/{ws}/jobs/{job_id}/cancel", { params: { path: { ws, job_id: job } } })).data),
  });
  const cases = useQuery({
    queryKey: ["block-cases", ws, id],
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/blocks/cases", { params: { path: { ws }, query: { id } } })).data),
  });
  const save = useMutation({
    meta: said("Case saved"),
    mutationFn: async (inputs: Inputs) =>
      must(
        (
          await api.POST("/api/v1/ws/{ws}/blocks/cases", {
            params: { path: { ws } },
            body: { symbol_id: id, name: name.trim(), inputs },
          })
        ).data,
      ),
    onSuccess: () => {
      setName("");
      return client.invalidateQueries({ queryKey: ["block-cases", ws, id] });
    },
  });
  const remove = useMutation({
    meta: said("Case deleted"),
    mutationFn: async (caseId: string) => {
      await api.DELETE("/api/v1/ws/{ws}/blocks/cases/{case_id}", { params: { path: { ws, case_id: caseId } } });
    },
    onSuccess: () => {
      setDeleting(undefined);
      return client.invalidateQueries({ queryKey: ["block-cases", ws, id] });
    },
  });
  const start = (next: { inputs?: Inputs; case_id?: string }) => {
    body.current = next;
    setLimits({ timeout, memory });
    run.run();
  };
  /** The inputs from the fields shown: one per parameter, or the raw ones where those are not known. */
  const named = (): Inputs | string => {
    const raw = parseInputs(
      {
        ...fields,
        ...(init ? { init_args: "", init_kwargs: "" } : {}),
        ...(params ? { args: "", kwargs: "" } : {}),
      },
      method,
      python,
    );
    const made = fill(init ?? [], forInit, python);
    const called = fill(params ?? [], forCall, python);
    if (typeof made === "string") return made;
    if (typeof called === "string") return called;
    if (typeof raw === "string") return raw;
    const some = Object.entries({
      init_args: made.args,
      init_kwargs: made.kwargs,
      args: called.args,
      kwargs: called.kwargs,
    }).filter(([, v]) => Object.keys(v).length > 0);
    return { ...raw, ...Object.fromEntries(some) };
  };
  /** Puts a saved case's inputs in the fields. */
  const load = (name: string, i: Inputs) => {
    setInvalid(undefined);
    setFields({
      args: show(i.args),
      kwargs: show(i.kwargs),
      init_args: show(i.init_args),
      init_kwargs: show(i.init_kwargs),
    });
    const made = method && takes.data?.init ? spread(takes.data.init, i.init_args, i.init_kwargs) : {};
    const called = takes.data?.params ? spread(takes.data.params, i.args, i.kwargs) : {};
    setForInit(made ?? {});
    setForCall(called ?? {});
    setMisfit(made && called ? undefined : { name, init: !made, call: !called });
  };
  const typed = () => {
    const parsed = named();
    setInvalid(typeof parsed === "string" ? parsed : undefined);
    return typeof parsed === "string" ? undefined : parsed;
  };
  /** Shows the inputs as JSON, starting from what the fields hold. */
  const writeJson = () => {
    const now = typed(); // says what is wrong with a field it cannot read, which stays as typed
    if (!now) return;
    load("", now);
    setMisfit({ init: true, call: true });
  };
  const result = run.job?.result as BlockResult | null | undefined;
  // A finished run of this case whose result an exported test can check.
  const checked = (c: string) =>
    caseRun === c && run.job?.state === "done" && result && checkable(result) ? run.id : undefined;
  const field = (key: keyof Fields, label: string, hint: string) => (
    <label key={key} className="cx-field-label">
      {label}
      <input
        className="cx-input cx-mono"
        value={fields[key]}
        placeholder={hint}
        onChange={(e) => setFields({ ...fields, [key]: e.target.value })}
      />
    </label>
  );
  return (
    <section aria-label="Run" className="cx-run">
      <p className="cx-faint">
        {where} with these inputs
        {params ? ", each written as JSON (5, true, [1, 2]); text needs no quotes" : ", as JSON"}. This runs the
        project's code: only in a trusted workspace.
      </p>
      <form
        className="cx-note-form"
        onSubmit={(e) => {
          e.preventDefault();
          const inputs = typed();
          if (inputs) start({ inputs });
        }}
      >
        {!takes.isPending && init && init.length > 0 && (
          <ParamFields legend="To make the object" params={init} typed={forInit} onChange={setForInit} />
        )}
        {partsOf(method, python)
          .filter(([key]) => !takes.isPending && !(key.startsWith("init") ? init : params))
          .map(([key, kind, label]) => field(key, label, kind === "array" ? "[] (JSON array)" : "{} (JSON object)"))}
        {params && <ParamFields legend="Arguments" params={params} typed={forCall} onChange={setForCall} />}
        {misfit?.name && (
          <p className="cx-faint">
            {misfit.name} does not fit the parameters as they are now, so its inputs are shown as JSON.
          </p>
        )}
        <div className="cx-note-fields">
          <label className="cx-field-label">
            Time limit (s)
            <input
              className="cx-input"
              type="number"
              min={1}
              max={600}
              value={timeout}
              onChange={(e) => setTimeLimit(Number(e.target.value))}
            />
          </label>
          <label className="cx-field-label">
            Memory limit (MB)
            <input
              className="cx-input"
              type="number"
              min={64}
              max={8192}
              value={memory}
              onChange={(e) => setMemory(Number(e.target.value))}
            />
          </label>
        </div>
        <div className="cx-actions">
          <Button type="submit" className="cx-button cx-primary" isDisabled={run.running || takes.isPending}>
            {run.running ? "Running" : "Run"}
          </Button>
          {run.running && run.id && (
            <Button className="cx-button" onPress={() => stop.mutate(run.id ?? "")} isDisabled={stop.isPending}>
              Stop
            </Button>
          )}
          {/* The way out when a list was read wrong. */}
          {misfit ? (
            <Button className="cx-button" onPress={() => setMisfit(undefined)}>
              Use a field for each
            </Button>
          ) : (
            (params?.length || init?.length) && (
              <Button className="cx-button" onPress={writeJson}>
                Write as JSON
              </Button>
            )
          )}
        </div>
      </form>
      {invalid && <p role="alert">{invalid}</p>}
      {run.error && (
        <p className="cx-empty" role="alert">
          {run.error}
        </p>
      )}
      <JobRetry run={run} />
      {stop.isError && (
        <p className="cx-empty" role="alert">
          Could not stop the run. {stop.error.message}
        </p>
      )}
      {result?.status && <RunResult r={result} timeout={limits.timeout} memory={limits.memory} />}
      <section aria-label="Cases">
        <h3 className="cx-rel-head">Cases</h3>
        <form
          className="cx-note-fields"
          onSubmit={(e) => {
            e.preventDefault();
            const inputs = typed();
            if (inputs && name.trim()) save.mutate(inputs);
          }}
        >
          <label className="cx-field-label">
            Case name
            <input className="cx-input" value={name} onChange={(e) => setName(e.target.value)} />
          </label>
          <Button type="submit" className="cx-button" isDisabled={!name.trim() || save.isPending}>
            Save these inputs
          </Button>
        </form>
        {save.isError && (
          <p role="alert" className="cx-empty">
            Could not save the case. {save.error.message}
          </p>
        )}
        {cases.isError && <p className="cx-empty">Could not load the cases. {cases.error.message}</p>}
        {cases.data && cases.data.items.length === 0 && (
          <p className="cx-faint">No cases yet: name the inputs above to keep them.</p>
        )}
        {remove.isError && (
          <p role="alert" className="cx-empty">
            Could not delete the case. {remove.error.message}
          </p>
        )}
        <ul className="cx-rel-list" aria-label="Saved cases">
          {cases.data?.items.map((c) => {
            const i = c.inputs as Inputs;
            return (
              <li key={c.id}>
                <div className="cx-run-case">
                  <span className="cx-mono">{c.name}</span>{" "}
                  <Button
                    className="cx-button"
                    aria-label={`Load ${c.name}`}
                    isDisabled={takes.isPending}
                    onPress={() => load(c.name, i)}
                  >
                    Load
                  </Button>
                  <Button
                    className="cx-button"
                    aria-label={`Run ${c.name}`}
                    isDisabled={run.running}
                    onPress={() => start({ case_id: c.id })}
                  >
                    Run
                  </Button>
                  {/* A pytest file, or a Vitest or Jest test (ADR-64 addendum): no C++. */}
                  {exportable && (
                    <Button
                      className="cx-button"
                      aria-label={`Export ${c.name} as a test`}
                      onPress={() => setExporting(exporting === c.id ? undefined : c.id)}
                    >
                      Export
                    </Button>
                  )}
                  {deleting === c.id ? (
                    <>
                      <Button className="cx-button" isDisabled={remove.isPending} onPress={() => remove.mutate(c.id)}>
                        Delete this case
                      </Button>
                      <Button className="cx-button" onPress={() => setDeleting(undefined)}>
                        Keep it
                      </Button>
                    </>
                  ) : (
                    <Button className="cx-button" aria-label={`Delete ${c.name}`} onPress={() => setDeleting(c.id)}>
                      Delete
                    </Button>
                  )}
                </div>
                {exportable && exporting === c.id && (
                  <CaseExport
                    python={python}
                    key={`${c.id}:${checked(c.id) ?? ""}`}
                    ws={ws}
                    caseId={c.id}
                    name={c.name}
                    job={checked(c.id)}
                    onClose={() => setExporting(undefined)}
                  />
                )}
              </li>
            );
          })}
        </ul>
      </section>
    </section>
  );
}
