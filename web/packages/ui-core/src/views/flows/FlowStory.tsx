import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { must, useApi } from "../../api.tsx";
import { KindTag } from "../explorer/KindTag.tsx";
import { splitDocstring } from "../explorer/SymbolInspector.tsx";
import { MarkedLines } from "../MarkedCode.tsx";
import { SyntaxText } from "../Syntax.tsx";
import { highlight, langOf } from "../syntax.ts";
import { withCode } from "../withCode.tsx";
import { nameOf, num } from "../words.ts";
import { type Flow, type Scene, type Story, wayTo } from "./story.ts";

/** Lines of a step's code shown at first; the rest on request. */
const FIRST_LINES = 60;

/** Where the flow begins, in a sentence. */
const BEGINS: Record<string, (e: Flow["entry"]) => string> = {
  main: () => "The program starts here.",
  cli: () => "This command starts here.",
  route: (e) => `A web request${e.detail ? ` to ${e.detail}` : ""} starts here.`,
  test: () => "This test starts here.",
};

function useSource(ws: string, path: string | undefined, start: number | undefined, end: number | undefined) {
  const api = useApi();
  return useQuery({
    queryKey: ["source", ws, path, start, end],
    enabled: path !== undefined && start !== undefined,
    queryFn: async () =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/source", {
            params: { path: { ws }, query: { path: path ?? "", start, end } },
          })
        ).data,
      ),
  });
}

/** "main calls add on line 26." and that line. "Back in main" when the scene before was not main itself. */
function Arrival({ ws, scenes, n }: { ws: string; scenes: readonly Scene[]; n: number }) {
  const from = scenes[n]?.from;
  const caller = from && scenes[from.scene]?.step;
  const line = from?.line ?? undefined;
  const source = useSource(ws, caller?.path, line, line);
  if (!from || !caller) return null;
  const text = source.data?.lines[0]?.trim();
  const name = <span className="cx-mono">{caller.name}</span>;
  const where = line === undefined ? "" : ` on line ${line}`;
  return (
    <>
      <p>
        {from.scene === n - 1 ? name : <>Back in {name}, which</>}{" "}
        {from.passed ? (
          <>
            hands <span className="cx-mono">{scenes[n]?.step.name}</span> on by name{where}. What it is given to calls
            it later.
          </>
        ) : (
          <>
            {scenes[n]?.step.kind === "class" ? "makes a new" : "calls"}{" "}
            <span className="cx-mono">{scenes[n]?.step.name}</span>
            {where}.
          </>
        )}
      </p>
      {text && (
        <pre className="cx-code cx-story-call">
          <SyntaxText toks={highlight([text], langOf(caller.path))[0]} />
        </pre>
      )}
    </>
  );
}

/** One function's code; each line that leads to another step names it, and the next one's line is marked. */
function SceneCode({
  ws,
  story,
  n,
  onScene,
  disputed,
}: {
  ws: string;
  story: Story;
  n: number;
  disputed: boolean;
  onScene: (scene: number) => void;
}) {
  const api = useApi();
  const [all, setAll] = useState(false);
  const { scenes } = story;
  const id = scenes[n]?.step.id ?? "";
  const unsure = disputed ? { include_disputed: true } : {};
  const detail = useQuery({
    queryKey: ["symbol", ws, id, unsure],
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/symbol", { params: { path: { ws }, query: { id, ...unsure } } })).data),
  });
  const s = detail.data;
  const last = s && (all ? s.end_line : Math.min(s.end_line, s.start_line + FIRST_LINES - 1));
  const source = useSource(ws, s?.path, s?.start_line, last);
  if (detail.isError) return <p className="cx-empty">Could not load this step. {detail.error.message}</p>;
  if (source.isError) return <p className="cx-empty">Could not load the code. {source.error.message}</p>;
  if (!s || last === undefined) return <p className="cx-faint cx-wait">Loading the code.</p>;
  const [summary] = splitDocstring(s.docstring);
  // The flow has the first line of each call; the symbol has them all.
  const sceneOf = new Map((story.leadsTo[n] ?? []).map((l) => [scenes[l.scene]?.step.id, l.scene]));
  const byLine = new Map<number, Set<number>>();
  const put = (line: number | null, scene: number | undefined) => {
    if (line !== null && scene !== undefined) byLine.set(line, (byLine.get(line) ?? new Set()).add(scene));
  };
  for (const l of story.leadsTo[n] ?? []) put(l.line, l.scene);
  for (const e of s.callees) if (e.kind === "calls" || e.kind === "reads") put(e.line, sceneOf.get(e.other_id));
  const later = [...byLine.keys()].filter((line) => line > last).length;
  const aside = (line: number): ReactNode => {
    const here = [...(byLine.get(line) ?? [])];
    if (here.length === 0) return null;
    return (
      <span className="cx-story-links">
        {here.map((scene) => {
          const from = scenes[scene]?.from;
          const next = scene === n + 1 && from?.scene === n && from.line === line;
          return (
            <button
              key={scene}
              type="button"
              className={next ? "cx-link cx-story-next" : "cx-link"}
              onClick={() => onScene(scene)}
            >
              → {num(scene + 1)} {scenes[scene]?.step.name}
            </button>
          );
        })}
      </span>
    );
  };
  return (
    <>
      <p className="cx-story-name">
        <KindTag kind={s.kind} className="cx-tag" /> <strong className="cx-mono">{nameOf(s)}</strong>{" "}
        <span className="cx-faint cx-mono">
          {s.path}:{s.start_line}
        </span>
      </p>
      {summary && <p className="cx-reading">{withCode(summary)}</p>}
      {source.data ? (
        <MarkedLines
          label={`Code of ${nameOf(s)}`}
          start={source.data.start_line}
          lines={source.data.lines}
          marks={new Map()}
          path={s.path}
          aside={aside}
        />
      ) : (
        <p className="cx-faint cx-wait">Loading the code.</p>
      )}
      {source.data?.stale && <p className="cx-faint">The file changed since it was indexed: lines may be off.</p>}
      {last < s.end_line && (
        <button type="button" className="cx-button" onClick={() => setAll(true)}>
          Show all {num(s.end_line - s.start_line + 1)} lines{later > 0 && ` (${num(later)} more with a step)`}
        </button>
      )}
    </>
  );
}

/** A flow read one function at a time, as a story (ADPT-02): how the reader came here, the code, and Back and
 * Next, which stay in one place while the code under them changes. */
export function FlowStory({
  ws,
  flow,
  story,
  n,
  onScene,
  picked,
  disputed,
}: {
  ws: string;
  flow: Flow;
  story: Story;
  n: number;
  /** Picked in the list of entry points, which the story took the place of: true until the story is in view. */
  picked: { current: boolean };
  /** The flow follows calls that are not confirmed too. */
  disputed: boolean;
  onScene: (scene: number) => void;
}) {
  const { scenes } = story;
  const scene = scenes[n];
  const top = useRef<HTMLElement>(null);
  const shown = useRef(picked.current ? undefined : n); // a link to a step opens at the top of the page
  useEffect(() => {
    if (shown.current === n) return;
    shown.current = n;
    picked.current = false; // another depth loads the story again, and it is not picked again then
    // Another step is read from its first line, not from where the last one, or the list, was left. (jsdom has no scrollIntoView.)
    top.current?.scrollIntoView?.({ block: "start" });
    // The link that was pressed went away with what it stood in, and the focus with it.
    if (document.activeElement === document.body) top.current?.focus({ preventScroll: true });
  }, [n, picked]);
  if (!scene) return null;
  const way = wayTo(scenes, n).slice(0, -1);
  const atEnd = n === scenes.length - 1;
  // Off, these keep the focus, so a person on the keyboard is not sent to the top of the page at either end.
  const turn = (by: 1 | -1, off: boolean, words: string) => (
    <button
      type="button"
      className={by === 1 ? "cx-button cx-primary" : "cx-button"}
      aria-disabled={off || undefined}
      onClick={() => !off && onScene(n + by)}
    >
      {words}
    </button>
  );
  return (
    <section ref={top} tabIndex={-1} className="cx-story" aria-label="Story">
      <div className="cx-story-bar">
        {turn(-1, n === 0, "Back")}
        {turn(1, atEnd, "Next")}
        <span role="status">
          Step {num(n + 1)} of {num(scenes.length)}
          <span className="cx-visually-hidden">: {scene.step.name}</span>
        </span>
        <Link to="/explorer" search={{ symbol: scene.step.id }} className="cx-link">
          Open in Explorer
        </Link>
      </div>
      {way.length > 0 && (
        <nav className="cx-story-way cx-faint" aria-label="How the program came here">
          {way.map((w) => (
            <span key={w}>
              <button type="button" className="cx-link cx-mono" onClick={() => onScene(w)}>
                {scenes[w]?.step.name}
              </button>{" "}
              ›{" "}
            </span>
          ))}
          <span className="cx-mono">{scene.step.name}</span>
        </nav>
      )}
      {n === 0 && (
        <p>
          {BEGINS[flow.entry.kind]?.(flow.entry) ?? "It starts here."}
          {scenes.length > 1
            ? " Next goes into each call, in the order the calls are written."
            : " It makes no calls to this project’s code that are in the index."}
        </p>
      )}
      <Arrival ws={ws} scenes={scenes} n={n} />
      <SceneCode key={scene.step.id} ws={ws} story={story} n={n} onScene={onScene} disputed={disputed} />
      {atEnd && n > 0 && <p className="cx-faint">That is the last step of this path.</p>}
    </section>
  );
}
