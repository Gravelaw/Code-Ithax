import type { components } from "@codeithax/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { Button, ToggleButton } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import "./overview/overview.css";

export type SavedView = components["schemas"]["ViewOut"];
export type ExplorerState = components["schemas"]["ExplorerView"];
export type OverviewState = components["schemas"]["OverviewView"];
/** What a screen shows now, ready to save. */
export type Shown = { screen: "explorer"; state: ExplorerState } | { screen: "overview"; state: OverviewState };

const SCREEN = { explorer: "Explorer", overview: "Overview" } as const;

// The view being opened: set by the list, taken once by the screen it belongs to, which may open for it.
let opening: SavedView | undefined;
const listeners = new Set<() => void>();
function setOpening(v: SavedView | undefined) {
  opening = v;
  for (const f of listeners) f();
}
const subscribe = (f: () => void) => {
  listeners.add(f);
  return () => listeners.delete(f);
};

type States = { explorer: ExplorerState; overview: OverviewState };

/** Calls `apply` with the state of a view opened for this screen, once for each time it is opened. */
export function useOpenedView<S extends keyof States>(screen: S, apply: (state: States[S]) => void) {
  const view = useSyncExternalStore(subscribe, () => opening);
  const latest = useRef(apply);
  latest.current = apply;
  useEffect(() => {
    if (view?.screen !== screen) return;
    setOpening(undefined);
    latest.current(view.state as States[S]);
  }, [view, screen]);
}

/** Named views (VIEW-09, ADR-85): save what the screen shows under a name, and open, replace or delete
 * the saved ones. Each is a file under `.codeithax/views` in the project, which git shares. `shown` is
 * undefined while there is nothing to save. */
export function SavedViews({ ws, shown }: { ws: string; shown?: Shown }) {
  const api = useApi();
  const client = useQueryClient();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [asked, setAsked] = useState<string>(); // the view a second press deletes
  const views = useQuery({
    queryKey: ["views", ws],
    enabled: open && Boolean(ws),
    queryFn: async () => must((await api.GET("/api/v1/ws/{ws}/views", { params: { path: { ws } } })).data),
  });
  const items = views.data?.items ?? [];
  // A deleted view's row goes with the button that had focus: it moves to the row now in its place, else the
  // last one, else what comes after the list.
  const panelRef = useRef<HTMLElement>(null);
  const focusAfter = useRef<{ gone: string; at: number }>(undefined);
  useEffect(() => {
    const f = focusAfter.current;
    if (!f || items.some((v) => v.id === f.gone)) return;
    focusAfter.current = undefined;
    const rows = panelRef.current?.querySelectorAll<HTMLElement>(".cx-saved-view > .cx-button") ?? [];
    (rows[Math.min(f.at, rows.length - 1)] ?? panelRef.current)?.focus();
  }, [items]);
  const done = () => client.invalidateQueries({ queryKey: ["views", ws] });
  const save = useMutation({
    mutationFn: async (v: { name: string; shown: Shown; replace: boolean }) =>
      must(
        (
          await api.POST("/api/v1/ws/{ws}/views", {
            params: { path: { ws } },
            body: { name: v.name, screen: v.shown.screen, state: v.shown.state, replace: v.replace },
          })
        ).data,
      ),
    onSuccess: () => {
      setName("");
      return done();
    },
  });
  const remove = useMutation({
    mutationFn: async (v: SavedView) => {
      await api.DELETE("/api/v1/ws/{ws}/views/{view_id}", { params: { path: { ws, view_id: v.id } } });
      return v;
    },
    onSuccess: (v) => {
      focusAfter.current = { gone: v.id, at: items.findIndex((i) => i.id === v.id) };
    },
    onSettled: () => {
      setAsked(undefined);
      return done();
    },
  });
  const show = (v: SavedView) => {
    setAsked(undefined);
    setOpening(v);
    if (v.screen === "overview") navigate({ to: "/overview", search: {} });
    else navigate({ to: "/explorer", search: { symbol: (v.state as ExplorerState).symbol } });
  };
  const wanted = name.trim().replace(/\s+/g, " ");
  const taken = items.some((v) => v.name.toLowerCase() === wanted.toLowerCase());
  const error = save.error ?? remove.error ?? views.error;
  return (
    <>
      <ToggleButton
        isSelected={open}
        onChange={(on) => {
          setOpen(on);
          setAsked(undefined);
        }}
        className="cx-button"
      >
        Saved views {open ? "▾" : "▸"}
      </ToggleButton>
      {open && (
        <section ref={panelRef} tabIndex={-1} className="cx-saved-views" aria-label="Saved views">
          {items.length > 0 && (
            <ul className="cx-rel-list" aria-label="Views in this project">
              {items.map((v) => (
                <li key={v.id} className="cx-saved-view">
                  <button type="button" className="cx-edge-row" onClick={() => show(v)}>
                    {v.name} <span className="cx-faint">{SCREEN[v.screen]}</span>
                  </button>
                  <Button
                    className="cx-button"
                    aria-label={asked === v.id ? `Delete ${v.name} for everyone who pulls` : `Delete ${v.name}`}
                    isDisabled={remove.isPending}
                    onPress={() => {
                      if (asked !== v.id) return setAsked(v.id);
                      save.reset();
                      remove.mutate(v);
                    }}
                  >
                    {asked === v.id ? "Delete it?" : "Delete"}
                  </Button>
                </li>
              ))}
            </ul>
          )}
          {views.data && items.length === 0 && <p className="cx-empty">No view is saved in this project yet.</p>}
          {(views.data?.skipped ?? 0) > 0 && (
            <p className="cx-faint">
              {views.data?.skipped === 1 ? "1 file is" : `${views.data?.skipped} files are`} not shown: not a view this
              version can read, or past the 500 files it lists.
            </p>
          )}
          {shown ? (
            <form
              className="cx-saved-form"
              onSubmit={(e) => {
                e.preventDefault();
                if (!wanted) return;
                setAsked(undefined);
                remove.reset(); // the status line tells of the last change only
                save.mutate({ name: wanted, shown, replace: taken });
              }}
            >
              <label>
                Name{" "}
                <input
                  className="cx-input"
                  value={name}
                  maxLength={80}
                  onChange={(e) => {
                    setName(e.target.value);
                    save.reset();
                  }}
                />
              </label>
              <button type="submit" className="cx-button" disabled={!wanted || save.isPending || !views.data}>
                {taken ? "Replace saved view" : "Save this view"}
              </button>
            </form>
          ) : (
            <p className="cx-faint">Open a symbol to save what the Explorer shows.</p>
          )}
          <p className="cx-faint">
            Saved as files in .codeithax/views: commit them to share them (not possible while .gitignore lists
            .codeithax).
          </p>
          <p role="status" className="cx-faint">
            {error
              ? `Could not ${save.error ? "save" : remove.error ? "delete" : "load"} the view. ${error.message}`
              : ""}
            {save.data && !error ? `Saved “${save.data.name}”.` : ""}
            {remove.data && !error ? `Deleted “${remove.data.name}”.` : ""}
          </p>
        </section>
      )}
    </>
  );
}
