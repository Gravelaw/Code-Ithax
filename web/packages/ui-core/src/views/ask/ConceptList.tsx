import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { must, useApi } from "../../api.tsx";
import { withCode } from "../withCode.tsx";

type Status = "" | "hidden";

/** The project's words: approved ones first, then drafts; only the hidden ones with `hidden`. */
export function useConcepts(ws: string, status: Status) {
  const api = useApi();
  return useQuery({
    queryKey: ["concepts", ws, status],
    enabled: Boolean(ws),
    placeholderData: keepPreviousData,
    queryFn: async () =>
      must(
        (await api.GET("/api/v1/ws/{ws}/concepts", { params: { path: { ws }, query: status ? { status } : {} } })).data,
      ),
  });
}

/** The project's own words (NAV-06): each with its meaning; one opens in the inspector, to read about it
 * and to approve, correct or hide it. A word typed here that the code does not have can be added. */
export function ConceptList(props: { ws: string; selected: string | undefined; onWord: (term: string) => void }) {
  const [filter, setFilter] = useState("");
  const [hidden, setHidden] = useState(false);
  const list = useConcepts(props.ws, hidden ? "hidden" : "");
  const needle = filter.trim().toLocaleLowerCase();
  const items = (list.data?.items ?? []).filter((c) =>
    [c.term, c.meaning, ...c.aliases].some((s) => s.toLocaleLowerCase().includes(needle)),
  );
  const known = items.some((c) => [c.term, ...c.aliases].some((s) => s.toLocaleLowerCase() === needle));
  const nHidden = list.data?.counts.hidden ?? 0;
  return (
    <section aria-labelledby="cx-words-title">
      <h2 id="cx-words-title" className="cx-focus-title">
        {hidden ? "Hidden words" : "This project's words"}
      </h2>
      <p className="cx-intro">
        The words this code uses for its own things. A draft takes its meaning from the code's comments. Select a word
        to approve or correct it; searches then use it.
      </p>
      <p className="cx-ask-links">
        <input
          className="cx-input"
          aria-label="Find a word"
          placeholder="Find a word"
          maxLength={60}
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        />
        {needle && !known && !hidden && list.data && (
          <button type="button" className="cx-button" onClick={() => props.onWord(filter.trim())}>
            Add “{filter.trim()}”
          </button>
        )}
        {(nHidden > 0 || hidden) && (
          <button type="button" className="cx-link" onClick={() => setHidden(!hidden)}>
            {hidden ? "Back to the words" : `Show ${nHidden} hidden`}
          </button>
        )}
      </p>
      {list.isError && <p className="cx-empty">Could not load the words. {list.error.message}</p>}
      {list.data && items.length === 0 && (
        <p className="cx-empty">
          {needle
            ? "No word matches."
            : hidden
              ? "No hidden words."
              : "No words yet. They are found once a name is used in a few places of the code."}
        </p>
      )}
      <ul className="cx-rel-list cx-ask-words" aria-label="Words">
        {items.map((c) => (
          <li key={c.term}>
            <button
              type="button"
              className="cx-ask-word"
              aria-current={c.term === props.selected ? "true" : undefined}
              onClick={() => props.onWord(c.term)}
            >
              <span className="cx-ask-term">{c.term}</span>
              <span className={c.meaning ? undefined : "cx-faint"}>
                {c.meaning ? withCode(c.meaning) : "No meaning yet"}
              </span>
              {c.status === "draft" && <span className="cx-tag">Draft</span>}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
