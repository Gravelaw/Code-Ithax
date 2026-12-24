import { ApiError } from "@codeithax/api-client";
import { EventsContext, must, useApi, useHello } from "@codeithax/ui-core/api.tsx";
import { jobWords, useLiveEvents, useWorkspaceLive, watchWords } from "@codeithax/ui-core/live.ts";
import type { Workspace } from "@codeithax/ui-core/model.ts";
import { useLayout } from "@codeithax/ui-core/theme.ts";
import { recentOf, tailOf, useTrail, type Visit } from "@codeithax/ui-core/trail.ts";
import { Announcer } from "@codeithax/ui-core/views/Announcer.tsx";
import { useBookmarks } from "@codeithax/ui-core/views/bookmarks/BookmarkParts.tsx";
import { paletteKey } from "@codeithax/ui-core/views/chrome.ts";
import { Tip } from "@codeithax/ui-core/views/help/Help.tsx";
import { HELP } from "@codeithax/ui-core/views/help/words.ts";
import { symbolName } from "@codeithax/ui-core/views/notes/NoteParts.tsx";
import { PaneEdge, PaneToggle, RAIL, usePaneOpen, usePaneWidth } from "@codeithax/ui-core/views/Panes.tsx";
import { useChosenWorkspace, useWorkspace } from "@codeithax/ui-core/workspace.ts";
import { useQuery } from "@tanstack/react-query";
import {
  Link,
  type LinkProps,
  Outlet,
  type RouterHistory,
  useLocation,
  useNavigate,
  useRouter,
  useRouterState,
} from "@tanstack/react-router";
import { type ReactNode, useContext, useEffect, useState } from "react";
import { Button, Focusable, Menu, MenuItem, MenuTrigger, Popover, Text } from "react-aria-components";
import { Approvals } from "./Approvals.tsx";
import { CommandPalette } from "./CommandPalette.tsx";
import { HelpDialog } from "./HelpDialog.tsx";
import { TutorialCard, useStartTutorial } from "./TutorialCard.tsx";
import "./shell.css";
import { isFile, nameOf, num, plural } from "@codeithax/ui-core/views/words.ts";

type NavItem = { to: NonNullable<LinkProps["to"]>; label: string; count?: Counted; also?: string };

/** The screens, in groups by what the person is doing (Screens.md "The shell"): reading code, checking a
 * change, what they kept, and the project's own upkeep. The last two stay folded in the rail until opened or
 * shown; in the menu bar, which has the room, only the project's own (`menu`) are a menu. */
const GROUPS: readonly { name: string; folded?: true; menu?: true; items: readonly NavItem[] }[] = [
  {
    name: "Explore",
    items: [
      { to: "/explorer", label: "Explorer" },
      { to: "/ask", label: "Find code" },
      { to: "/overview", label: "Overview" },
      { to: "/flows", label: "Flows" },
    ],
  },
  {
    name: "Check",
    items: [
      { to: "/tests", label: "Tests", count: "tests" },
      { to: "/changes", label: "Changes", also: "/impact" }, // one question in two parts (ChangeParts)
      { to: "/errors", label: "Errors", count: "errors" },
    ],
  },
  {
    name: "Keep",
    folded: true,
    items: [
      { to: "/notes", label: "Notes", count: "notes" },
      { to: "/bookmarks", label: "Bookmarks" },
    ],
  },
  {
    name: "Project",
    folded: true,
    menu: true,
    items: [
      { to: "/stats", label: "Project stats" },
      { to: "/summaries", label: "Summaries" },
      { to: "/index-status", label: "Index status" },
      { to: "/jobs", label: "Jobs" },
      { to: "/workspaces", label: "Workspaces" },
      { to: "/settings", label: "Settings" },
    ],
  },
];
const NAV: readonly NavItem[] = [...GROUPS.flatMap((g) => g.items), { to: "/impact", label: "Impact" }];
/** Whether a screen's link leads to the screen shown. */
const isAt = (n: NavItem, path: string) => path.startsWith(n.to) || (n.also !== undefined && path.startsWith(n.also));
const foldKey = (group: string) => `codeithax.${group.toLowerCase()}GroupOpen`;
/** The navigation rail folds away, as a chat app's sidebar does, kept in the browser. */
export const NAV_OPEN_KEY = "codeithax.navOpen";

/** Rail lists: this many recent symbols and bookmarks; the status line's trail shows the last steps. */
export const RAIL_LISTED = 5;
export const TRAIL_SHOWN = 3;

type Counted = "errors" | "tests" | "notes";
const COUNT_TITLE: Record<Counted, (n: number) => string> = {
  errors: (n) => plural(n, "traced error"),
  tests: (n) => `${plural(n, "test")} found`,
  notes: (n) => plural(n, "open note"),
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

/** A file opens as a click on it in Files does. */
const visitLink = (v: Visit) => ({
  to: "/explorer" as const,
  search: isFile(v.id) ? { in: v.path } : { symbol: v.id },
});
/** Visits kept in the browser by an older version name a file `<module>`. */
const visitName = (v: Visit) => nameOf({ ...v, qualname: v.name });

/** The workspace's name in the location. With more than one workspace open it is a menu that switches to
 * another one, on the screen the person is on, or goes to the Workspaces screen. */
function WorkspaceCrumb({ ws, workspaces }: { ws: Workspace; workspaces: Workspace[] }) {
  const choose = useChosenWorkspace((s) => s.choose);
  const navigate = useNavigate();
  const pathname = useLocation({ select: (l) => l.pathname });
  if (workspaces.length < 2)
    return (
      <Link to="/workspaces" className="cx-crumb-ws" title="Workspaces">
        {ws.name}
      </Link>
    );
  return (
    <MenuTrigger>
      <Button className="cx-crumb-ws cx-crumb-switch" aria-label={`Workspace: ${ws.name}. Switch workspace`}>
        {ws.name} ▾
      </Button>
      <Popover className="cx-popover" placement="bottom start">
        <Menu
          aria-label="Switch workspace"
          className="cx-menu"
          disabledKeys={[ws.id]}
          onAction={(key) => {
            if (key === "all") navigate({ to: "/workspaces" });
            else {
              choose(String(key));
              // The same screen in the other workspace (beta run: it always went to the Explorer), without
              // what the screen had open, which named this workspace's symbols, files or tests. From
              // Workspaces it opens the Explorer, as Workspaces' Open does.
              if (pathname === "/workspaces") navigate({ to: "/explorer" });
              else navigate({ to: ".", search: {} });
            }
          }}
        >
          {workspaces.map((w) => (
            <MenuItem key={w.id} id={w.id} className="cx-menu-item" textValue={w.name}>
              {w.name}
              {w.id === ws.id ? " (open)" : ""}
            </MenuItem>
          ))}
          <MenuItem id="all" className="cx-menu-item">
            All workspaces…
          </MenuItem>
        </Menu>
      </Popover>
    </MenuTrigger>
  );
}

/** Where the person is: the workspace, then the open symbol's folders, file and name on the Explorer (or the
 * folders and name of the folder or file it shows), or the screen's name elsewhere. */
function Location({ ws, workspaces, trail }: { ws: Workspace; workspaces: Workspace[]; trail: Visit[] }) {
  const wsId = ws.id;
  const location = useRouterState({ select: (s) => s.location });
  const { symbol, in: within } = location.search as { symbol?: unknown; in?: unknown };
  const place = location.pathname === "/explorer" && symbol === undefined && typeof within === "string" ? within : "";
  const screen = NAV.find((n) => location.pathname.startsWith(n.to))?.label;
  const loaded = useTrail((t) => t.shown[wsId]);
  const shown =
    typeof symbol === "string" && location.pathname === "/explorer" && loaded === symbol
      ? trail.findLast((v) => v.id === symbol)
      : undefined;
  const parts: ReactNode[] = [];
  // Each folder, and the file a symbol is in, leads up to it (Screens.md "Zoom keeps the path").
  const up = (path: string, count: number) =>
    path
      .split("/")
      .slice(0, count)
      .forEach((name, i, all) => {
        const to = all.slice(0, i + 1).join("/");
        parts.push(
          <Link key={to} to="/explorer" search={{ in: to }} className="cx-crumb-up">
            {name}
          </Link>,
        );
      });
  if (shown) {
    const depth = shown.path.split("/").length;
    up(shown.path, isFile(shown.id) ? depth - 1 : depth);
    parts.push(
      <span key="symbol" className="cx-crumb-here" aria-current="location">
        {visitName(shown)}
      </span>,
    );
  } else if (place) {
    const names = place.split("/");
    up(place, names.length - 1);
    parts.push(
      <span key="place" className="cx-crumb-here" aria-current="location">
        {names.at(-1)}
      </span>,
    );
  } else if (screen)
    parts.push(
      <span key="screen" className="cx-crumb-here" aria-current="location">
        {screen}
      </span>,
    );
  return (
    <nav className="cx-crumbs" aria-label="Location">
      <WorkspaceCrumb ws={ws} workspaces={workspaces} />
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

const FURTHEST = "codeithax.furthest";

/** Whether there is a step to go forward to. A browser does not say, so the furthest step reached is kept for
 * the tab: a new page drops the steps after it, Back and Forward keep them. It is kept with the step the
 * person was on: a reload comes back to that step, and an address typed in the same tab starts afresh. */
function useCanGoForward(history: RouterHistory): boolean {
  const [furthest, setFurthest] = useState(() => {
    const { __TSR_index: at, __TSR_key: step } = history.location.state;
    const [kept, on] = (sessionStorage.getItem(FURTHEST) ?? "").split(" ");
    return on && on === step ? Math.max(at, Number(kept)) : at;
  });
  useEffect(() => {
    const keep = (state: RouterHistory["location"]["state"]) =>
      sessionStorage.setItem(FURTHEST, `${furthest} ${state.__TSR_key}`);
    keep(history.location.state);
    return history.subscribe(({ location, action }) => {
      if (action.type === "PUSH") setFurthest(location.state.__TSR_index);
      keep(location.state);
    });
  }, [history, furthest]);
  return history.location.state.__TSR_index < furthest;
}

/** The page's title, which names a browser tab and a history entry: the open symbol (or on the Explorer the
 * folder or file shown), then the screen. */
export function pageTitle(pathname: string, symbol: unknown, within?: unknown): string {
  const known = pathname === "/read" ? "Reading" : NAV.find((n) => pathname.startsWith(n.to))?.label;
  const screen = known ?? (pathname === "/" ? undefined : "Page not found");
  const place = pathname === "/explorer" && typeof within === "string" ? within.split("/").at(-1) : undefined;
  const open = typeof symbol === "string" && symbol ? symbolName(symbol) : place;
  return [open, screen, "Code-Ithax"].filter(Boolean).join(" · ");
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
        <section className="cx-rail-list" aria-label="Recent">
          <h2 className="cx-rail-heading">Recent</h2>
          {recent.map((v) => (
            <Link key={v.id} {...visitLink(v)} className="cx-nav-item cx-mono" title={v.path}>
              {visitName(v)}
            </Link>
          ))}
        </section>
      )}
    </>
  );
}

/** One group of the rail. A folded group opens on a click (kept in the browser) and while one of its
 * screens is shown, so the screen in view is always listed. */
function NavGroup({
  name,
  folded,
  items,
  counts,
}: {
  name: string;
  folded: boolean;
  items: readonly NavItem[];
  counts: Record<Counted, number | undefined>;
}) {
  const path = useRouterState({ select: (s) => s.location.pathname });
  const [kept, setKept] = useState(() => localStorage.getItem(foldKey(name)) === "1");
  const here = items.some((n) => path.startsWith(n.to));
  const open = !folded || kept || here;
  const links = items.map((n) => {
    const count = n.count ? counts[n.count] : undefined;
    return (
      <Tip key={n.to} text={HELP[n.label]?.what} placement="right">
        <Focusable>
          <Link to={n.to} className="cx-nav-item" aria-current={isAt(n, path) ? "page" : undefined}>
            {n.label}
            {n.count && count !== undefined && count > 0 && (
              <span className="cx-nav-count" title={COUNT_TITLE[n.count](count)}>
                {num(count)}
              </span>
            )}
          </Link>
        </Focusable>
      </Tip>
    );
  });
  const id = `cx-nav-${name.toLowerCase()}`;
  return (
    // biome-ignore lint/a11y/useSemanticElements: a group of links under a heading, not form fields
    <div className="cx-nav-group" role="group" aria-labelledby={`${id}-h`}>
      {folded ? (
        <h2 className="cx-rail-heading" id={`${id}-h`}>
          <button
            type="button"
            className="cx-nav-fold"
            aria-expanded={open}
            aria-controls={id}
            disabled={here}
            onClick={() => {
              localStorage.setItem(foldKey(name), kept ? "0" : "1");
              setKept(!kept);
            }}
          >
            {name} <span aria-hidden="true">{open ? "▾" : "▸"}</span>
          </button>
        </h2>
      ) : (
        <h2 className="cx-rail-heading" id={`${id}-h`}>
          {name}
        </h2>
      )}
      <div id={id} hidden={!open} className="cx-nav-links">
        {links}
      </div>
    </div>
  );
}

/** The screens in a menu bar under the top bar, as VS Code's (Settings, Appearance): the daily screens as
 * links in their groups, and the project's upkeep under a Project ▾ menu, which names the screen shown. */
function MenuBar({ counts }: { counts: Record<Counted, number | undefined> }) {
  const navigate = useNavigate();
  const path = useRouterState({ select: (s) => s.location.pathname });
  return (
    <nav id="cx-nav" className="cx-menubar" aria-label="Screens">
      {GROUPS.map((g) => {
        if (g.menu) {
          const here = g.items.find((n) => path.startsWith(n.to));
          return (
            <MenuTrigger key={g.name}>
              <Button className="cx-menubar-item" aria-current={here ? "page" : undefined}>
                {here ? `${g.name}: ${here.label}` : g.name} ▾
              </Button>
              <Popover className="cx-popover" placement="bottom start">
                <Menu
                  aria-label={g.name}
                  className="cx-menu"
                  onAction={(key) => navigate({ to: key as NavItem["to"] })}
                >
                  {g.items.map((n) => (
                    <MenuItem key={n.to} id={n.to} className="cx-menu-item" textValue={n.label}>
                      <Text slot="label">{n.label}</Text>
                      <Text slot="description" className="cx-menu-what">
                        {HELP[n.label]?.what}
                      </Text>
                    </MenuItem>
                  ))}
                </Menu>
              </Popover>
            </MenuTrigger>
          );
        }
        return (
          // biome-ignore lint/a11y/useSemanticElements: a group of links under a name, not form fields
          <div key={g.name} className="cx-menubar-group" role="group" aria-label={g.name}>
            {g.items.map((n) => {
              const count = n.count ? counts[n.count] : undefined;
              return (
                <Tip key={n.to} text={HELP[n.label]?.what}>
                  <Focusable>
                    <Link to={n.to} className="cx-menubar-item" aria-current={isAt(n, path) ? "page" : undefined}>
                      {n.label}
                      {n.count && count !== undefined && count > 0 && (
                        <span className="cx-nav-count" title={COUNT_TITLE[n.count](count)}>
                          {num(count)}
                        </span>
                      )}
                    </Link>
                  </Focusable>
                </Tip>
              );
            })}
          </div>
        );
      })}
    </nav>
  );
}

/** The app shell: top bar, navigation rail, the screen's panes and the status line. */
export function Shell() {
  const api = useApi();
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const tutorial = useStartTutorial();
  const [navOpen, setNavOpen] = usePaneOpen(NAV_OPEN_KEY);
  const navWidth = usePaneWidth(RAIL);
  const navTop = useLayout((s) => s.nav) === "top";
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
  // The F and R keys work on the open symbol, so the status line names them only while one is open.
  const symbolOpen = useRouterState({
    select: ({ location: l }) => l.pathname === "/explorer" && Boolean((l.search as { symbol?: string }).symbol),
  });
  const page = useRouterState({
    select: ({ location: l }) => {
      const { symbol, in: within } = l.search as { symbol?: unknown; in?: unknown };
      return pageTitle(l.pathname, symbol, within);
    },
  });
  useEffect(() => {
    document.title = page;
  }, [page]);
  const reading = useRouterState({ select: (s) => s.location.pathname === "/read" });
  // Read on every navigation (the location key changes), so Back turns on once there is a step to undo.
  useRouterState({ select: (s) => s.location.state.key });
  const canGoBack = router.history.canGoBack();
  const canGoForward = useCanGoForward(router.history);
  const trail = useTrail((t) => (ws ? t.trails[ws.id] : undefined)) ?? [];
  const counts: Record<Counted, number | undefined> = {
    errors: useCount(ws?.id, "errors"),
    tests: useCount(ws?.id, "tests"),
    notes: useCount(ws?.id, "notes"),
  };
  const screenHere = useRouterState({
    select: (s) => NAV.find((n) => s.location.pathname.startsWith(n.to))?.label,
  });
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
        <Announcer />
      </>
    );
  return (
    <div className={navTop ? "cx-shell cx-nav-top" : navOpen ? "cx-shell" : "cx-shell cx-nav-hidden"}>
      {/* A button, not a link to #cx-main: a hash would change the address of what the screen shows. */}
      <button type="button" className="cx-skip" onClick={() => document.getElementById("cx-main")?.focus()}>
        Skip to content
      </button>
      <Announcer />
      <header className="cx-topbar">
        {!navTop && <PaneToggle label="screens" open={navOpen} onOpen={setNavOpen} controls="cx-nav" side="left" />}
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
            disabled={!canGoForward}
            onClick={() => router.history.forward()}
          >
            →
          </button>
        </span>
        <span className="cx-ws" title={ws?.root}>
          {ws ? (
            <Location ws={ws} workspaces={workspaces ?? []} trail={trail} />
          ) : workspacesFailed ? (
            "Could not load the workspace list. Reload to try again."
          ) : workspacesLoaded ? (
            "No workspace open. Run `codeithax serve --open FOLDER`."
          ) : (
            ""
          )}
        </span>
        <button type="button" className="cx-search" onClick={() => setPaletteOpen(true)}>
          <span>Go to a function, file or command</span>
          <kbd className="cx-kbd">{paletteKey}</kbd>
        </button>
        <Button className="cx-button cx-help-open" onPress={() => setHelpOpen(true)}>
          Help
        </Button>
      </header>
      {workspacesLoaded && <TutorialCard ws={ws?.id} open={workspaces} notes={counts.notes} tutorial={tutorial} />}
      {navTop ? (
        <MenuBar counts={counts} />
      ) : (
        <nav id="cx-nav" className="cx-nav" aria-label="Screens" hidden={!navOpen}>
          {GROUPS.map((g) => (
            <NavGroup key={g.name} name={g.name} folded={g.folded === true} items={g.items} counts={counts} />
          ))}
          {ws && <RailLists ws={ws.id} trail={trail} />}
        </nav>
      )}
      {!navTop && navOpen && <PaneEdge of={RAIL} width={navWidth} />}
      {hello.isSuccess ? <Outlet /> : null}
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
                {visitName(v)}
              </Link>,
            ])}
          </nav>
        )}
        {symbolOpen && (
          <span>
            <kbd className="cx-kbd">F</kbd> Filters
          </span>
        )}
        {symbolOpen && (
          <span>
            <kbd className="cx-kbd">R</kbd> Reading mode
          </span>
        )}
      </footer>
      {workspaces && hello.isSuccess && <Approvals workspaces={workspaces} />}
      <CommandPalette
        isOpen={paletteOpen}
        onOpenChange={setPaletteOpen}
        onHelp={() => setHelpOpen(true)}
        onTutorial={tutorial.start}
      />
      <HelpDialog isOpen={helpOpen} onOpenChange={setHelpOpen} here={screenHere} onTutorial={tutorial.start} />
    </div>
  );
}
