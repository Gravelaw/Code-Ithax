import { ApiError } from "@codeithax/api-client";
import { Link, Outlet } from "@tanstack/react-router";
import { createContext, useContext, useEffect, useState } from "react";
import { EventsContext, useApi, useHello } from "../api.tsx";
import { jobWords, useLiveEvents, useWorkspaceLive, watchWords } from "../live.ts";
import { useWorkspace } from "../workspace.ts";
import { Approvals } from "./Approvals.tsx";
import { CommandPalette } from "./CommandPalette.tsx";
import "./shell.css";

const NAV = [
  { to: "/explorer", label: "Explorer" },
  { to: "/errors", label: "Errors" },
  { to: "/overview", label: "Overview" },
  { to: "/tests", label: "Tests" },
  { to: "/flows", label: "Flows" },
  { to: "/impact", label: "Impact" },
  { to: "/changes", label: "Changes" },
  { to: "/notes", label: "Notes" },
  { to: "/bookmarks", label: "Bookmarks" },
  { to: "/stats", label: "Project stats" },
  { to: "/index-status", label: "Index status" },
] as const;

const platform =
  typeof navigator === "undefined"
    ? ""
    : ((navigator as Navigator & { userAgentData?: { platform?: string } }).userAgentData?.platform ??
      navigator.userAgent);
const isMac = /Mac|iPhone|iPad/i.test(platform);
export const paletteKey = isMac ? "⌘K" : "Ctrl K";

/** Where a screen puts its own list in the navigation rail (the Explorer's file tree). */
export const RailContext = createContext<HTMLElement | null>(null);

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

  return (
    <div className="cx-shell">
      <header className="cx-topbar">
        <span className="cx-product">
          <span className="cx-mark" aria-hidden="true">
            C
          </span>
          Code-Ithax
        </span>
        <span className="cx-ws" title={ws?.root}>
          {ws
            ? ws.name
            : workspacesFailed
              ? "Could not load the workspace list. Reload to try again."
              : workspacesLoaded
                ? "No workspace open. Run `codeithax serve --open FOLDER`."
                : ""}
        </span>
        <button type="button" className="cx-search" onClick={() => setPaletteOpen(true)}>
          <span>Search symbols or run a command</span>
          <kbd className="cx-kbd">{paletteKey}</kbd>
        </button>
      </header>
      <nav className="cx-nav" aria-label="Screens">
        {NAV.map((n) => (
          <Link key={n.to} to={n.to} className="cx-nav-item" activeProps={{ "aria-current": "page" }}>
            {n.label}
          </Link>
        ))}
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
        {job && <span role="status">{jobWords(job)}</span>}
        <span className="cx-spacer" />
        <span>
          <kbd className="cx-kbd">{paletteKey}</kbd> Commands
        </span>
      </footer>
      {workspaces && hello.isSuccess && <Approvals workspaces={workspaces} />}
      <CommandPalette isOpen={paletteOpen} onOpenChange={setPaletteOpen} />
    </div>
  );
}
