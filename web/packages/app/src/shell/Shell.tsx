import { ApiError } from "@codeithax/api-client";
import { EventsContext, must, useApi, useHello } from "@codeithax/ui-core/api.tsx";
import { jobWords, useLiveEvents, useWorkspaceLive, watchWords } from "@codeithax/ui-core/live.ts";
import { recentOf, tailOf, useTrail, type Visit } from "@codeithax/ui-core/trail.ts";
import { useBookmarks } from "@codeithax/ui-core/views/bookmarks/BookmarkParts.tsx";
import { paletteKey, RailContext } from "@codeithax/ui-core/views/chrome.ts";
import { symbolName } from "@codeithax/ui-core/views/notes/NoteParts.tsx";
import { useWorkspace } from "@codeithax/ui-core/workspace.ts";
import { useQuery } from "@tanstack/react-query";
import { Link, Outlet, useRouter, useRouterState } from "@tanstack/react-router";
import { type ReactNode, useContext, useEffect, useState } from "react";
import { Approvals } from "./Approvals.tsx";
import { CommandPalette } from "./CommandPalette.tsx";
import "./shell.css";

const NAV = [
  { to: "/explorer", label: "Explorer" },
  { to: "/errors", label: "Errors", count: "errors" },
  { to: "/overview", label: "Overview" },
  { to: "/tests", label: "Tests", count: "tests" },
  { to: "/flows", label: "Flows" },
  { to: "/impact", label: "Impact" },
  { to: "/changes", label: "Changes" },
  { to: "/notes", label: "Notes", count: "notes" },
  { to: "/bookmarks", label: "Bookmarks" },
  { to: "/stats", label: "Project stats" },
  { to: "/index-status", label: "Index status" },
  { to: "/jobs", label: "Jobs" },
  { to: "/workspaces", label: "Workspaces" },
  { to: "/settings", label: "Settings" },
] as const;

/** Rail lists: this many recent symbols and bookmarks; the status line's trail shows the last steps. */
export const RAIL_LISTED = 5;
export const TRAIL_SHOWN = 3;

type Counted = "errors" | "tests" | "notes";
const COUNT_TITLE: Record<Counted, (n: number) => string> = {
  errors: (n) => `${n} traced ${n === 1 ? "error" : "errors"}`,
  tests: (n) => `${n} ${n === 1 ? "test" : "tests"} found`,
  notes: (n) => `${n} open ${n === 1 ? "note" : "notes"}`,
};

/** A count beside a rail entry: traced errors, tests found, open notes. Errors and notes are keyed under
 * their screens' keys, so what refreshes the screen refreshes the count; the tests count has a key of its
 * own (`tests-count`, read again when a job ends), since live results patch `["tests", ws]` rows in place. */
function useCount(ws: string | undefined, what: Counted): number | undefined {
  const api = useApi();
  const q = useQuery({
    queryKey: what === "tests" ? ["tests-count", ws] : [what, ws, "count"],
    enabled: Boolean(ws),
    queryFn: async (): Promise<number> => {
      const path = { ws: ws ?? "" };
      if (what === "errors")
        return must((await api.GET("/api/v1/ws/{ws}/errors", { params: { path, query: { limit: 1 } } })).data).total;
      if (what === "tests")
        return must((await api.GET("/api/v1/ws/{ws}/tests", { params: { path, query: { limit: 1 } } })).data).total;
      return must(
        (await api.GET("/api/v1/ws/{ws}/notes", { params: { path, query: { status: "open", limit: 0 } } })).data,
      ).total;
    },
  });
  return q.data;
}

const visitLink = (v: Visit) => ({ to: "/explorer" as const, search: { symbol: v.id } });

/** Where the person is: the workspace, then the open symbol's folders, file and name on the Explorer, or
 * the screen's name elsewhere. */
function Location({ ws, wsId, trail }: { ws?: string; wsId: string; trail: Visit[] }) {
  const location = useRouterState({ select: (s) => s.location });
  const symbol = (location.search as { symbol?: unknown }).symbol;
  const screen = NAV.find((n) => location.pathname.startsWith(n.to))?.label;
  const loaded = useTrail((t) => t.shown[wsId]);
  const shown =
    typeof symbol === "string" && location.pathname === "/explorer" && loaded === symbol
      ? trail.findLast((v) => v.id === symbol)
      : undefined;
  const parts: ReactNode[] = [];
  if (shown) {
    for (const p of shown.path.split("/")) parts.push(<span key={`p:${parts.length}`}>{p}</span>);
    parts.push(
      <span key="symbol" className="cx-crumb-here" aria-current="location">
        {shown.name}
      </span>,
    );
  } else if (screen)
    parts.push(
      <span key="screen" className="cx-crumb-here" aria-current="location">
        {screen}
      </span>,
    );
  if (!ws && parts.length === 0) return null;
  return (
    <nav className="cx-crumbs" aria-label="Location">
      {ws && (
        <Link to="/workspaces" className="cx-crumb-ws" title="Workspaces">
          {ws}
        </Link>
      )}
      {parts.flatMap((p, i) => [
        // biome-ignore lint/suspicious/noArrayIndexKey: separators follow the fixed order of the parts
        <span key={`sep:${i}`} className="cx-crumb-sep" aria-hidden="true">
          /
        </span>,
        p,
      ])}
    </nav>
  );
}

/** The rail's lists under the screens: the latest symbols opened and the newest bookmarks. */
function RailLists({ ws, trail }: { ws: string; trail: Visit[] }) {
  const marks = useBookmarks(ws, {});
  const recent = recentOf(trail, RAIL_LISTED);
  const marked = (marks.data?.items ?? []).slice(0, RAIL_LISTED);
  return (
    <>
      {marked.length > 0 && (
        <section className="cx-rail-list" aria-label="Bookmarks">
          <h2 className="cx-rail-heading">Bookmarks</h2>
          {marked.map((b) => (
            <Link key={b.id} to="/explorer" search={{ symbol: b.anchor_symbol }} className="cx-nav-item cx-mono">
              {symbolName(b.anchor_symbol)}
            </Link>
          ))}
        </section>
      )}
      {recent.length > 0 && (
        <section className="cx-rail-list" aria-label="Recent symbols">
          <h2 className="cx-rail-heading">Recent symbols</h2>
          {recent.map((v) => (
            <Link key={v.id} {...visitLink(v)} className="cx-nav-item cx-mono" title={v.path}>
              {v.name}
            </Link>
          ))}
        </section>
      )}
    </>
  );
}

/** The app shell: top bar, navigation rail, the screen's panes and the status line. */
export function Shell() {
  const api = useApi();
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [rail, setRail] = useState<HTMLElement | null>(null);
  const hello = useHello();
  const {
    workspace: ws,
    data: workspaces,
    isSuccess: workspacesLoaded,
    isError: workspacesFailed,
  } = useWorkspace(hello.isSuccess);
  const events = useContext(EventsContext);
  useLiveEvents(
    api,
    ws?.id,
    hello.isSuccess && events !== undefined,
    typeof events === "function" ? events : undefined,
  );
  const live = useWorkspaceLive(ws);
  const router = useRouter();
  const onExplorer = useRouterState({ select: (s) => s.location.pathname === "/explorer" });
  const reading = useRouterState({ select: (s) => s.location.pathname === "/read" });
  // Read on every navigation (the location key changes), so Back turns on once there is a step to undo.
  useRouterState({ select: (s) => s.location.state.key });
  const canGoBack = router.history.canGoBack();
  const trail = useTrail((t) => (ws ? t.trails[ws.id] : undefined)) ?? [];
  const counts: Record<Counted, number | undefined> = {
    errors: useCount(ws?.id, "errors"),
    tests: useCount(ws?.id, "tests"),
    notes: useCount(ws?.id, "notes"),
  };
  const job = live.jobs[0];
  const watch = live.watch;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  if (hello.error) {
    const signedOut = hello.error instanceof ApiError && hello.error.problem.status === 401;
    return (
      <main className="cx-gate">
        <h1 className="cx-title">Code-Ithax</h1>
        <p>
          {signedOut
            ? "Not signed in. Open the link that `codeithax serve` printed."
            : "The local server did not answer. Is `codeithax serve` running?"}
        </p>
      </main>
    );
  }

  // Reading mode hides the shell's chrome: only the symbol, and agent requests that wait on the person.
  if (reading)
    return (
      <>
        {hello.isSuccess ? <Outlet /> : null}
        {workspaces && hello.isSuccess && <Approvals workspaces={workspaces} />}
      </>
    );
  return (
    <div className="cx-shell">
      <header className="cx-topbar">
        <span className="cx-product">
          <span className="cx-mark" aria-hidden="true">
            C
          </span>
          Code-Ithax
        </span>
        <span className="cx-history">
          <button
            type="button"
            className="cx-icon-button"
            aria-label="Back"
            title="Back"
            // Only within the app: on a fresh tab or a deep link there is nothing of ours to go back to.
            disabled={!canGoBack}
            onClick={() => router.history.back()}
          >
            ←
          </button>
          <button
            type="button"
            className="cx-icon-button"
            aria-label="Forward"
            title="Forward"
            onClick={() => router.history.forward()}
          >
            →
          </button>
        </span>
        <span className="cx-ws" title={ws?.root}>
          {ws ? (
            <Location ws={ws.name} wsId={ws.id} trail={trail} />
          ) : workspacesFailed ? (
            "Could not load the workspace list. Reload to try again."
          ) : workspacesLoaded ? (
            "No workspace open. Run `codeithax serve --open FOLDER`."
          ) : (
            ""
          )}
        </span>
        <button type="button" className="cx-search" onClick={() => setPaletteOpen(true)}>
          <span>Go to symbol, file or command</span>
          <kbd className="cx-kbd">{paletteKey}</kbd>
        </button>
      </header>
      <nav className="cx-nav" aria-label="Screens">
        {NAV.map((n) => {
          const count = "count" in n ? counts[n.count] : undefined;
          return (
            <Link key={n.to} to={n.to} className="cx-nav-item" activeProps={{ "aria-current": "page" }}>
              {n.label}
              {"count" in n && count !== undefined && count > 0 && (
                <span className="cx-nav-count" title={COUNT_TITLE[n.count](count)}>
                  {count.toLocaleString()}
                </span>
              )}
            </Link>
          );
        })}
        {ws && <RailLists ws={ws.id} trail={trail} />}
        <div ref={setRail} className="cx-rail" />
      </nav>
      <RailContext.Provider value={rail}>{hello.isSuccess ? <Outlet /> : null}</RailContext.Provider>
      <footer className="cx-status">
        <span>{hello.data ? (hello.data.version ? `Server ${hello.data.version}` : "Connected") : "Connecting"}</span>
        {events !== undefined && live.status === "reconnecting" && (
          <span role="status">Reconnecting to the server</span>
        )}
        {watch && (
          <span className={watch.state === "stopped" ? "cx-status-warn" : undefined}>
            {watchWords(watch.state, watch.reason)}
          </span>
        )}
        {/* The running job opens Jobs (Screens.md "Links between screens"). */}
        {job && (
          <span role="status">
            <Link to="/jobs" search={{ job: job.id }} className="cx-status-link">
              {jobWords(job)}
            </Link>
          </span>
        )}
        <span className="cx-spacer" />
        {trail.length > 1 && (
          <nav className="cx-trail" aria-label="Trail">
            Trail:{" "}
            {tailOf(trail, TRAIL_SHOWN).flatMap((v, i) => [
              ...(i > 0
                ? [
                    // biome-ignore lint/suspicious/noArrayIndexKey: a separator between two steps
                    <span key={`sep:${i}`} aria-hidden="true">
                      {" › "}
                    </span>,
                  ]
                : []),
              // biome-ignore lint/suspicious/noArrayIndexKey: a trail repeats symbols, so its steps are positions
              <Link key={`step:${i}`} {...visitLink(v)} className="cx-status-link">
                {v.name}
              </Link>,
            ])}
          </nav>
        )}
        <span>
          <kbd className="cx-kbd">{paletteKey}</kbd> Commands
        </span>
        {onExplorer && (
          <span>
            <kbd className="cx-kbd">F</kbd> Filters
          </span>
        )}
        {onExplorer && (
          <span>
            <kbd className="cx-kbd">R</kbd> Reading mode
          </span>
        )}
      </footer>
      {workspaces && hello.isSuccess && <Approvals workspaces={workspaces} />}
      <CommandPalette isOpen={paletteOpen} onOpenChange={setPaletteOpen} />
    </div>
  );
}
