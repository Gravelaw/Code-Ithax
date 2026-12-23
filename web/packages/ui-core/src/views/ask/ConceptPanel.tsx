import { ApiError, type components } from "@codeithax/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";
import { must, useApi } from "../../api.tsx";
import { said } from "../Announcer.tsx";
import { KindTag } from "../explorer/KindTag.tsx";
import { withCode } from "../withCode.tsx";
import { askAbout, num, plural } from "../words.ts";

type Concept = components["schemas"]["ConceptDetailOut"];
type Decision = { status: "approved" | "hidden"; meaning: string; aliases: string[] };

/** The longest meaning the server keeps. */
const MAX_MEANING = 1000;
const STATUS: Record<Concept["status"], string> = { draft: "Draft", approved: "Approved", hidden: "Hidden" };

/** Other words as typed, with commas between them. */
export const wordsOf = (text: string): string[] =>
  text
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);

/** One of the project's words: what it means, the code that carries it, the words it works with, and the
 * person's decision on it (NAV-06, ADR-83). A word the code does not have can be added with a meaning. */
export function ConceptPanel(props: {
  ws: string;
  term: string;
  onWord: (term: string) => void;
  onAsk: (question: string) => void;
}) {
  const { ws, term } = props;
  const api = useApi();
  const one = useQuery({
    queryKey: ["concept", ws, term],
    retry: false,
    queryFn: async () => {
      try {
        return must((await api.GET("/api/v1/ws/{ws}/concept", { params: { path: { ws }, query: { term } } })).data);
      } catch (e) {
        if (e instanceof ApiError && e.problem.status === 404) return null; // not a word yet
        throw e;
      }
    },
  });
  const failed = one.isError && <p className="cx-empty">Could not load this word. {one.error.message}</p>;
  if (one.data === undefined) return failed || <p className="cx-faint cx-wait">Loading.</p>;
  const c = one.data;
  return (
    <div className="cx-ask-panel">
      <h2 className="cx-focus-title">{c?.term ?? term}</h2>
      {failed /* a refresh: what was read before stays, and what is being typed */}
      {c ? (
        <>
          <p>{c.meaning ? withCode(c.meaning) : "No meaning written yet."}</p>
          {c.aliases.length > 0 && <p>Also called {c.aliases.join(", ")}.</p>}
          <p className="cx-faint">
            {STATUS[c.status]}
            {c.home && (
              <>
                {" · from "}
                <Link to="/explorer" search={{ symbol: c.home.id }} className="cx-link cx-mono">
                  {c.home.name}
                </Link>
              </>
            )}
            {c.symbols > 0 && ` · in ${plural(c.symbols, "name")}, ${plural(c.files, "file")}`}
          </p>
          <p>
            <button type="button" className="cx-link" onClick={() => props.onAsk(askAbout(c.term))}>
              Ask how it works
            </button>
          </p>
        </>
      ) : (
        <p className="cx-faint">
          This is not one of the project's words yet. Add it with a meaning, and with other words the code uses for it.
        </p>
      )}
      <Decide ws={ws} term={c?.term ?? term} concept={c} />
      {c && c.code.length > 0 && (
        <>
          <h3 className="cx-focus-title">Its code</h3>
          <ul className="cx-rel-list" aria-label="Its code">
            {c.code.map((s) => (
              <li key={s.id} className="cx-edge-row">
                <KindTag kind={s.kind} className="cx-tag" />
                <Link to="/explorer" search={{ symbol: s.id }} className="cx-link cx-mono">
                  {s.name}
                </Link>
                <span className="cx-faint">{s.doc ? withCode(s.doc) : s.path}</span>
              </li>
            ))}
          </ul>
        </>
      )}
      {c && c.related.length > 0 && (
        <>
          <h3 className="cx-focus-title">Works with</h3>
          <ul className="cx-rel-list" aria-label="Works with">
            {c.related.map((r) => (
              <li key={r.term} className="cx-edge-row">
                <button type="button" className="cx-link" onClick={() => props.onWord(r.term)}>
                  {r.term}
                </button>
                <span className="cx-faint">
                  {[r.uses > 0 && `uses it ${num(r.uses)}×`, r.used_by > 0 && `used by it ${num(r.used_by)}×`]
                    .filter(Boolean)
                    .join(" · ")}
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

/** Approve `term`, the word shown (not the form of it that was looked up), with a meaning and other words for it, hide it, or go back to what the code says. */
function Decide({ ws, term, concept }: { ws: string; term: string; concept: Concept | null }) {
  const api = useApi();
  const client = useQueryClient();
  const now = { meaning: concept?.meaning ?? "", aliases: (concept?.aliases ?? []).join(", ") };
  // What is being typed, and the concept it is for (none yet for a word being added). It stays when the code
  // is indexed again and the word is read anew, but is never saved for another word that stands for this one.
  const [typed, setTyped] = useState<(typeof now & { key?: string }) | null>(null);
  const mine = !concept || (typed?.key ? typed.key === concept.key : concept.status === "draft");
  const draft = mine ? typed : null;
  const setDraft = (d: typeof now | null) => setTyped(d && { ...d, key: concept?.key });
  const editing = draft !== null || concept === null;
  const { meaning, aliases } = draft ?? now;
  const path = { params: { path: { ws }, query: { term } } };
  const save = useMutation({
    meta: said("Word saved"),
    mutationFn: async (d: Decision | null) => {
      if (d) await api.PUT("/api/v1/ws/{ws}/concept", { ...path, body: d });
      else await api.DELETE("/api/v1/ws/{ws}/concept", path);
    },
    onSuccess: async () => {
      for (const key of ["concepts", "explore"] as const) void client.invalidateQueries({ queryKey: [key, ws] });
      await client.invalidateQueries({ queryKey: ["concept", ws] });
      setDraft(null); // once the word shown is the one saved
    },
  });
  const as = (status: Decision["status"]) =>
    save.mutate({ status, meaning: meaning.trim(), aliases: wordsOf(aliases) });
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        as("approved");
      }}
    >
      {editing && (
        <fieldset className="cx-style-fields" disabled={save.isPending}>
          <label className="cx-field-label">
            Meaning
            <textarea
              className="cx-input"
              rows={3}
              maxLength={MAX_MEANING}
              value={meaning}
              onChange={(e) => setDraft({ meaning: e.target.value, aliases })}
            />
          </label>
          <label className="cx-field-label">
            Other words for it
            <input
              className="cx-input"
              value={aliases}
              onChange={(e) => setDraft({ meaning, aliases: e.target.value })}
              placeholder="with commas between them"
            />
          </label>
        </fieldset>
      )}
      <div className="cx-ask-links">
        {(editing || concept?.status !== "approved") && (
          <button type="submit" className="cx-button" disabled={save.isPending || (!concept && !meaning.trim())}>
            {concept === null ? "Add word" : concept.status === "approved" ? "Save" : "Approve"}
          </button>
        )}
        {!editing && (
          <button type="button" className="cx-button" onClick={() => setDraft(now)}>
            Edit
          </button>
        )}
        {concept && concept.status !== "hidden" && (
          <button type="button" className="cx-button" disabled={save.isPending} onClick={() => as("hidden")}>
            Hide
          </button>
        )}
        {concept && concept.status !== "draft" && (
          <button type="button" className="cx-button" disabled={save.isPending} onClick={() => save.mutate(null)}>
            {concept.in_code ? "Back to the draft" : "Delete"}
          </button>
        )}
      </div>
      {save.isError && (
        <p role="alert" className="cx-empty">
          Could not save. {save.error.message}
        </p>
      )}
    </form>
  );
}
