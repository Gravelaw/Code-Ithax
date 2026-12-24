import { useQuery } from "@tanstack/react-query";
import { getRouteApi, Link, useNavigate } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { must, useApi } from "../api.tsx";
import { useWorkspace } from "../workspace.ts";
import { ConceptList, useConcepts } from "./ask/ConceptList.tsx";
import { ConceptPanel } from "./ask/ConceptPanel.tsx";
import { Found, ReadingPath } from "./ask/ReadingPath.tsx";
import { Panes } from "./Panes.tsx";

const route = getRouteApi("/ask");

/** A search for where the code starts running; Flows lists exactly that. */
export const asksWhereItStarts = (q: string): boolean => /\bwhere\b.*\b(start|starts|begin|begins|entry)\b/i.test(q);

/** Find code (NAV-05, NAV-06; Screens.md "Find code"): plain words to the code to read, in order, and the
 * project's own words with what they mean. Everything comes from the index: no model, nothing sent. It was called
 * Ask, which promised a written answer; its address is still /ask, so old links work. */
export function AskScreen() {
  const api = useApi();
  const { workspace } = useWorkspace();
  const ws = workspace?.id ?? "";
  const navigate = useNavigate();
  const { q: asked = "", word } = route.useSearch();
  const [text, setText] = useState(asked);
  // Back, a suggested word or the palette changes the search from outside the field.
  useEffect(() => setText(asked), [asked]);
  const answer = useQuery({
    queryKey: ["explore", ws, asked],
    enabled: Boolean(ws && asked),
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/explore", { params: { path: { ws }, query: { q: asked } } })).data),
  });
  const words = useConcepts(ws, "");
  const find = (q: string) => navigate({ to: "/ask", search: q ? { q } : {} });
  const openWord = (term: string) =>
    navigate({ to: "/ask", resetScroll: false, search: { ...(asked ? { q: asked } : {}), word: term } });
  // Words that name a type or a file are things a person can look for; the rest are mostly verbs.
  const examples = (words.data?.items ?? []).filter((c) => c.home && c.meaning).slice(0, 3);
  return (
    <Panes
      picked={word}
      title="Find code"
      meta="Describe what you are looking for and get a list of the code to read, in order. It matches your words to the names and comments in this project. It does not write an explanation."
      inspector={
        word && ws ? (
          <ConceptPanel key={`${ws}:${word}`} ws={ws} term={word} onWord={openWord} onFind={find} />
        ) : undefined
      }
    >
      <form
        className="cx-ask-form"
        onSubmit={(e) => {
          e.preventDefault();
          find(text.trim());
        }}
      >
        <label className="cx-field-label">
          What are you looking for?
          <input
            className="cx-input"
            value={text}
            maxLength={500}
            onChange={(e) => setText(e.target.value)}
            placeholder="for example how a file is saved"
          />
        </label>
        <button type="submit" className="cx-button cx-primary" disabled={!ws || !text.trim()}>
          Find code
        </button>
        {asked && (
          <button type="button" className="cx-button cx-ghost" onClick={() => find("")}>
            Clear
          </button>
        )}
      </form>
      {!asked && examples.length > 0 && (
        <p className="cx-ask-examples">
          <span className="cx-faint">Try:</span>
          {examples.map((c) => (
            <button key={c.term} type="button" className="cx-link" onClick={() => find(c.term)}>
              Code about {c.term}
            </button>
          ))}
          <Link to="/flows" className="cx-link">
            Where the program starts
          </Link>
        </p>
      )}
      {asked && asksWhereItStarts(asked) && (
        <p>
          <Link to="/flows" className="cx-link">
            Flows
          </Link>{" "}
          lists every place where this project's code starts running.
        </p>
      )}
      {/* Read out by a screen reader when it changes: how it went, not the code. */}
      <div role="status">
        {asked && answer.isPending && ws && <p className="cx-faint">Looking through the code.</p>}
        {answer.isError && <p className="cx-empty">Could not search the code. {answer.error.message}</p>}
        {asked && answer.data && <Found answer={answer.data} />}
      </div>
      {asked && answer.data && <ReadingPath key={asked} ws={ws} answer={answer.data} onWord={openWord} />}
      {!asked && ws && <ConceptList ws={ws} selected={word} onWord={openWord} />}
    </Panes>
  );
}
