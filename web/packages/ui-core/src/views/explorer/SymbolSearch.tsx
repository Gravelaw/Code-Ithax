import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import {
  Input,
  Label,
  ListBox,
  ListBoxItem,
  SearchField,
  ToggleButton,
  ToggleButtonGroup,
} from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { SEARCH_KINDS } from "../../model.ts";
import { isFile, langName, nameOf } from "../words.ts";
import { KindTag } from "./KindTag.tsx";

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

function Facets(props: {
  /** A value in words, when it is not one already. */
  word?: (value: string) => string;
  label: string;
  values: readonly string[];
  selected: Set<string>;
  onChange: (s: Set<string>) => void;
}) {
  return (
    <ToggleButtonGroup
      aria-label={props.label}
      className="cx-facets"
      selectionMode="multiple"
      selectedKeys={props.selected}
      onSelectionChange={(keys) => props.onChange(new Set([...keys].map(String)))}
    >
      <span className="cx-facet-label" aria-hidden="true">
        {props.label}
      </span>
      {props.values.map((v) => (
        <ToggleButton key={v} id={v} className="cx-chip">
          {props.word?.(v) ?? v}
        </ToggleButton>
      ))}
    </ToggleButtonGroup>
  );
}

/** Symbol search with kind and language facets (NAV-01). */
export function SymbolSearch(props: {
  ws: string;
  langs: string[];
  selected?: string;
  /** What picking a result does, while nothing is typed. */
  hint?: string;
  onSelect: (id: string) => void;
}) {
  const api = useApi();
  const [text, setText] = useState("");
  const [kinds, setKinds] = useState(new Set<string>());
  const [langs, setLangs] = useState(new Set<string>());
  const q = useDebounced(text.trim(), 150);
  const results = useQuery({
    queryKey: ["search", props.ws, q, [...kinds].sort(), [...langs].sort()],
    enabled: q.length > 0,
    placeholderData: keepPreviousData,
    queryFn: async () => {
      const query = {
        q,
        limit: 50,
        ...(kinds.size ? { kind: [...kinds] } : {}),
        ...(langs.size ? { lang: [...langs] } : {}),
      };
      const res = await api.GET("/api/v1/ws/{ws}/symbols", { params: { path: { ws: props.ws }, query } });
      return must(res.data).items;
    },
  });
  return (
    <section className="cx-search-panel" aria-label="Search">
      <SearchField value={text} onChange={setText} className="cx-field">
        <Label className="cx-field-label">Find a function or class</Label>
        <Input className="cx-input" placeholder="Its name, or a part of it" />
      </SearchField>
      {/* The facets narrow the results, so they show once there is something to narrow (or one is on). */}
      {(text.trim() || kinds.size > 0 || langs.size > 0) && (
        <fieldset className="cx-search-narrow">
          <legend className="cx-faint">Narrow the results</legend>
          <Facets label="Kind" values={SEARCH_KINDS} selected={kinds} onChange={setKinds} />
          {props.langs.length > 1 && (
            <Facets word={langName} label="Language" values={props.langs} selected={langs} onChange={setLangs} />
          )}
        </fieldset>
      )}
      {!text.trim() && (
        <p className="cx-faint">
          {props.hint ??
            "Type the name of a function or class to open its code, what calls it and its tests. Files, on the left, lists every file."}
        </p>
      )}
      {/\s/.test(q) && (
        <p>
          <Link to="/ask" search={{ q }}>
            Find code about “{q}”
          </Link>
        </p>
      )}
      {q && (
        <div className="cx-results-wrap" aria-busy={results.isFetching} data-testid="results">
          <ListBox
            aria-label="Search results"
            className="cx-results"
            items={results.data ?? []}
            selectionMode="single"
            selectedKeys={props.selected ? [props.selected] : []}
            onSelectionChange={(keys) => {
              const id = [...(keys as Set<string>)][0];
              if (id) props.onSelect(id);
            }}
            renderEmptyState={() => (
              <p className="cx-empty">
                {results.isFetching ? "Searching." : `Nothing matches “${q}” with these filters.`}
              </p>
            )}
          >
            {(s) => (
              <ListBoxItem id={s.id} textValue={nameOf(s)} className="cx-result">
                <KindTag kind={s.kind} className="cx-tag" />
                <span className="cx-mono">{isFile(s.id) ? nameOf(s) : s.name}</span>
                <span className="cx-faint">{isFile(s.id) ? s.path : `${s.qualname} · ${s.path}:${s.start_line}`}</span>
              </ListBoxItem>
            )}
          </ListBox>
        </div>
      )}
    </section>
  );
}
