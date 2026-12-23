import type { components } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";
import { must, useApi } from "../../api.tsx";
import { KindTag } from "../explorer/KindTag.tsx";
import { SyntaxText } from "../Syntax.tsx";
import { highlight, langOf } from "../syntax.ts";
import { withCode } from "../withCode.tsx";
import { num } from "../words.ts";

type Answer = components["schemas"]["ExploreOut"];
type Step = Answer["steps"][number];

/** Lines of a step's code shown at first; the rest on request. */
export const FIRST_LINES = 60;

/** The lines of an excerpt that answer the question: each of its lines starts with its number. */
export function linesThatAnswer(step: Pick<Step, "detail" | "code">): Set<number> {
  if (step.detail !== "excerpt" || !step.code) return new Set();
  return new Set(step.code.split("\n").map((line) => Number.parseInt(line, 10)));
}

/** A step's own lines, read from its file. When the answer had only an excerpt of it, those lines are marked:
 * a step sent whole is short enough to read. */
function StepCode({ ws, step }: { ws: string; step: Step }) {
  const api = useApi();
  const [all, setAll] = useState(false);
  const total = step.end_line - step.start_line + 1;
  const end = all ? step.end_line : Math.min(step.end_line, step.start_line + FIRST_LINES - 1);
  const source = useQuery({
    queryKey: ["source", ws, step.path, step.start_line, end],
    queryFn: async () =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/source", {
            params: { path: { ws }, query: { path: step.path, start: step.start_line, end } },
          })
        ).data,
      ),
  });
  if (source.isError) return <p className="cx-empty">Could not load the code. {source.error.message}</p>;
  if (!source.data) return <p className="cx-faint cx-wait">Loading the code.</p>;
  const marked = linesThatAnswer(step);
  const later = [...marked].filter((n) => n > end).length;
  return (
    <>
      {source.data.stale && (
        <p className="cx-faint">This file changed since it was indexed, so the lines may be off.</p>
      )}
      <figure className="cx-figure" aria-label={`Code of ${step.name}`}>
        {/* biome-ignore lint/a11y/noNoninteractiveTabindex: a box that scrolls takes focus, so keys scroll it (2.1.1) */}
        <pre className="cx-code cx-source" tabIndex={0}>
          {highlight(source.data.lines, langOf(step.path)).map((toks, i) => {
            const n = (source.data?.start_line ?? step.start_line) + i;
            return (
              <span key={n} className={marked.has(n) ? "cx-source-line cx-source-hit" : "cx-source-line"}>
                <span className="cx-source-n" aria-hidden="true">
                  {n}
                </span>
                {marked.has(n) ? (
                  <mark>
                    <SyntaxText toks={toks} />
                  </mark>
                ) : (
                  <SyntaxText toks={toks} />
                )}
                {"\n"}
              </span>
            );
          })}
        </pre>
      </figure>
      {end < step.end_line && (
        <button type="button" className="cx-button" onClick={() => setAll(true)}>
          Show all {num(total)} lines{later > 0 && ` (${num(later)} more marked)`}
        </button>
      )}
    </>
  );
}

/** The step opened at first: the one that says most of the question's words, its code sent whole before others. */
export function bestStep<S extends Pick<Step, "matched" | "detail">>(steps: readonly S[]): S | undefined {
  const worth = (s: S) => s.matched.length + (s.detail === "whole" ? 0.5 : 0);
  return steps.reduce<S | undefined>((best, s) => (best && worth(best) >= worth(s) ? best : s), undefined);
}

const stepId = (n: number) => `cx-ask-step-${n}`;

/** How a step uses another one, by the kinds of the links. "Hands on" is a function given to another by name,
 * which runs it later (ADR-87). */
const JOINED: [string, string[]][] = [
  ["Calls", ["calls"]],
  ["Hands on", ["passes"]],
  ["Reads", ["reads"]],
  ["Builds on", ["inherits", "overrides"]],
];

/** "Calls 3 save, 4 commit": the other steps this one is joined to, each going to that step. */
function Joined({ words, steps, onStep }: { words: string; steps: Step[]; onStep: (s: Step) => void }) {
  if (steps.length === 0) return null;
  return (
    <span className="cx-ask-joined">
      <span className="cx-faint">{words}</span>
      {steps.map((s) => (
        <button key={s.id} type="button" className="cx-link" onClick={() => onStep(s)}>
          {s.step} <span className="cx-mono">{s.name}</span>
        </button>
      ))}
    </span>
  );
}

/** What a question found, in a line. */
export function Found({ answer: { steps, missing } }: { answer: Answer }) {
  if (steps.length === 0)
    return (
      <p className="cx-empty">
        Nothing in the code matches these words. Clear the question to see the words this project uses, or ask with a
        name from the code.
      </p>
    );
  return (
    <p className="cx-faint">
      {steps.length === 1 ? "1 place to read." : `${num(steps.length)} places to read, callers before what they call.`}
      {missing.length > 0 && ` Not found in the code: ${missing.join(", ")}.`}
    </p>
  );
}

/** The answer to a question (NAV-05): the symbols to read in order, callers first, each with what it is,
 * how it joins the others, and its code when opened. */
export function ReadingPath({ ws, answer, onWord }: { ws: string; answer: Answer; onWord: (term: string) => void }) {
  const { steps, links, more, concepts } = answer;
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set(bestStep(steps) ? [bestStep(steps)?.id ?? ""] : []));
  const toggle = (id: string) =>
    setOpen((was) => {
      const next = new Set(was);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  const go = (s: Step) => {
    setOpen((was) => new Set(was).add(s.id));
    document.getElementById(stepId(s.step))?.focus(); // which also scrolls it into view
  };
  const byId = new Map(steps.map((s) => [s.id, s]));
  const joined = (ids: string[]) =>
    [...new Set(ids)].flatMap((id) => byId.get(id) ?? []).sort((a, b) => a.step - b.step);
  return (
    <section aria-label="Answer">
      {concepts.map((c) => (
        <p key={c.term} className="cx-ask-meaning">
          <button type="button" className="cx-link" onClick={() => onWord(c.term)}>
            {c.term}
          </button>
          : {c.meaning || "no meaning written yet"}
        </p>
      ))}
      {steps.length > 0 && (
        <>
          <ol className="cx-ask-steps" aria-label="Reading order">
            {steps.map((s) => {
              const isOpen = open.has(s.id);
              const from = links.filter((l) => l.src === s.id && l.dst !== s.id);
              return (
                <li key={s.id} className="cx-ask-step">
                  <button
                    type="button"
                    id={stepId(s.step)}
                    className="cx-ask-head"
                    aria-expanded={isOpen}
                    onClick={() => toggle(s.id)}
                  >
                    <span aria-hidden="true">{isOpen ? "▾" : "▸"}</span>
                    <span className="cx-ask-n">{s.step}</span>
                    <KindTag kind={s.kind} className="cx-tag" />
                    <span className="cx-mono">{s.kind === "module" ? s.path : s.qualname}</span>
                    <span className="cx-faint cx-mono">
                      {s.path}:{s.start_line}
                    </span>
                  </button>
                  <div className="cx-ask-body">
                    {s.doc && <p className="cx-ask-doc">{withCode(s.doc)}</p>}
                    <p className="cx-ask-links">
                      {JOINED.map(([words, kinds]) => (
                        <Joined
                          key={words}
                          words={words}
                          steps={joined(from.filter((l) => kinds.includes(l.kind)).map((l) => l.dst))}
                          onStep={go}
                        />
                      ))}
                    </p>
                    {isOpen && (
                      <>
                        <StepCode ws={ws} step={s} />
                        <p className="cx-ask-links">
                          <Link to="/explorer" search={{ symbol: s.id }} className="cx-link">
                            Open in Explorer
                          </Link>
                          <Link to="/read" search={{ symbol: s.id }} className="cx-link">
                            Read it on its own
                          </Link>
                        </p>
                      </>
                    )}
                  </div>
                </li>
              );
            })}
          </ol>
          {more.length > 0 && (
            <>
              <h2 className="cx-focus-title">Also matches</h2>
              <ul className="cx-rel-list" aria-label="Also matches">
                {more.map((m) => (
                  <li key={m.id} className="cx-edge-row">
                    <KindTag kind={m.kind} className="cx-tag" />
                    <Link to="/explorer" search={{ symbol: m.id }} className="cx-link cx-mono">
                      {m.name}
                    </Link>
                    <span className="cx-faint cx-mono">{m.path}</span>
                  </li>
                ))}
              </ul>
            </>
          )}
        </>
      )}
    </section>
  );
}
