import { must, useApi } from "@codeithax/ui-core/api.tsx";
import { type ThemeChoice, useLayout, useTheme } from "@codeithax/ui-core/theme.ts";
import { langName } from "@codeithax/ui-core/views/words.ts";
import { useWorkspace } from "@codeithax/ui-core/workspace.ts";
import { useQuery } from "@tanstack/react-query";
import { useNavigate, useRouterState } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import {
  Autocomplete,
  Collection,
  Dialog,
  Header,
  Input,
  Menu,
  MenuItem,
  MenuSection,
  Modal,
  ModalOverlay,
  SearchField,
} from "react-aria-components";

type Command = { id: string; label: string; run: () => void };
type Item = { id: string; label: string; detail?: string; run: () => void };
type Group = { id: string; title: string; items: Item[] };

/** Symbols and files the palette shows for one query (the server ranks them). */
export const PALETTE_HITS = 8;

/** What the query asks for: `#` symbols and files only, `>` commands only (design/mockups V2Palette). */
export function parseQuery(raw: string): { text: string; symbols: boolean; commands: boolean } {
  const q = raw.trimStart();
  if (q.startsWith("#")) return { text: q.slice(1).trim(), symbols: true, commands: false };
  if (q.startsWith(">")) return { text: q.slice(1).trim(), symbols: false, commands: true };
  return { text: q.trim(), symbols: true, commands: true };
}

/** The query after a short pause, so typing does not search on every key. */
function useSettled(value: string, ms = 150): string {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setSettled(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return settled;
}

/** ⌘K palette: go to a symbol or a file, or run a command (design/system/README.md, principle 8). */
export function CommandPalette({
  isOpen,
  onOpenChange,
  onHelp,
  onTutorial,
}: {
  isOpen: boolean;
  onOpenChange: (open: boolean) => void;
  onHelp: () => void;
  onTutorial: () => void;
}) {
  const api = useApi();
  const navigate = useNavigate();
  const openSymbol = useRouterState({
    select: (s) =>
      s.location.pathname === "/explorer" ? (s.location.search as { symbol?: string }).symbol : undefined,
  });
  const setTheme = useTheme((s) => s.setChoice);
  const navPlace = useLayout((s) => s.nav);
  const setNavPlace = useLayout((s) => s.setNav);
  const { workspace } = useWorkspace();
  const ws = workspace?.id;
  const [query, setQuery] = useState("");
  const asked = parseQuery(query);
  const text = useSettled(asked.symbols ? asked.text : "");
  const found = useQuery({
    queryKey: ["search", ws, text, "palette"],
    enabled: isOpen && Boolean(ws) && text.length > 0,
    queryFn: async () =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/symbols", {
            params: { path: { ws: ws ?? "" }, query: { q: text, limit: PALETTE_HITS * 2 } },
          })
        ).data,
      ).items,
  });

  const foundFiles = useQuery({
    queryKey: ["search", ws, text, "palette-files"],
    enabled: isOpen && Boolean(ws) && text.length > 0,
    queryFn: async () =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/files/search", {
            params: { path: { ws: ws ?? "" }, query: { q: text, limit: PALETTE_HITS } },
          })
        ).data,
      ).items,
  });

  const theme = (choice: ThemeChoice, label: string): Command => ({
    id: `theme-${choice}`,
    label,
    run: () => setTheme(choice),
  });
  const commands: Command[] = [
    { id: "go-explorer", label: "Go to Explorer", run: () => navigate({ to: "/explorer" }) },
    { id: "go-ask", label: "Go to Find code", run: () => navigate({ to: "/ask" }) },
    { id: "go-overview", label: "Go to Overview", run: () => navigate({ to: "/overview" }) },
    { id: "go-errors", label: "Go to Errors", run: () => navigate({ to: "/errors" }) },
    { id: "go-tests", label: "Go to Tests", run: () => navigate({ to: "/tests" }) },
    { id: "go-flows", label: "Go to Flows", run: () => navigate({ to: "/flows" }) },
    { id: "go-impact", label: "Go to Impact", run: () => navigate({ to: "/impact" }) },
    { id: "go-changes", label: "Go to Changes", run: () => navigate({ to: "/changes" }) },
    { id: "go-notes", label: "Go to Notes", run: () => navigate({ to: "/notes" }) },
    { id: "go-bookmarks", label: "Go to Bookmarks", run: () => navigate({ to: "/bookmarks" }) },
    { id: "go-stats", label: "Go to Project stats", run: () => navigate({ to: "/stats" }) },
    { id: "go-index-status", label: "Go to Index status", run: () => navigate({ to: "/index-status" }) },
    { id: "go-jobs", label: "Go to Jobs", run: () => navigate({ to: "/jobs" }) },
    { id: "go-summaries", label: "Go to Summaries", run: () => navigate({ to: "/summaries" }) },
    { id: "go-workspaces", label: "Go to Workspaces", run: () => navigate({ to: "/workspaces" }) },
    { id: "go-settings", label: "Go to Settings", run: () => navigate({ to: "/settings" }) },
    ...(openSymbol
      ? [
          {
            id: "read",
            label: "Read the open code in Reading mode",
            run: () => navigate({ to: "/read", search: { symbol: openSymbol } }),
          },
        ]
      : []),
    { id: "help", label: "Help: what the screens and words mean", run: onHelp },
    { id: "tutorial", label: "Start the tutorial", run: onTutorial },
    theme("paper", "Use the Paper theme (light)"),
    theme("ink", "Use the Ink theme (dark)"),
    theme("system", "Follow the system theme"),
    navPlace === "side"
      ? { id: "nav-top", label: "List the screens in a menu bar at the top", run: () => setNavPlace("top") }
      : { id: "nav-side", label: "List the screens in a rail on the left", run: () => setNavPlace("side") },
  ];

  const open = (id: string) => () => navigate({ to: "/explorer", search: { symbol: id } });
  const openPath = (path: string) => () => navigate({ to: "/explorer", search: { in: path } });
  // Only results of the query as typed, for this workspace: never an older query's while the new one runs.
  const current = asked.symbols && text.length > 0 && text === asked.text;
  const hits = current ? (found.data ?? []) : [];
  const symbols: Item[] = hits
    .filter((h) => h.kind !== "module")
    .slice(0, PALETTE_HITS)
    .map((h) => ({
      id: `symbol:${h.id}`,
      label: h.qualname,
      detail: `${h.path} · ${h.kind.replaceAll("_", " ")}`,
      run: open(h.id),
    }));
  // By path first, then modules the symbol search found by a dotted name or their docstring; each once.
  const paths = new Map((current ? (foundFiles.data ?? []) : []).map((f) => [f.symbol_id, f]));
  for (const h of hits) if (h.kind === "module" && !paths.has(h.id)) paths.set(h.id, { ...h, symbol_id: h.id });
  const files: Item[] = [...paths.values()]
    .slice(0, PALETTE_HITS)
    .map((f) => ({ id: `file:${f.symbol_id}`, label: f.path, detail: langName(f.lang), run: openPath(f.path) }));
  const needle = asked.text.toLocaleLowerCase();
  const matching: Item[] = asked.commands ? commands.filter((c) => c.label.toLocaleLowerCase().includes(needle)) : [];
  // Several words that name no command more often describe something: Find code looks for it in the same index.
  const described: Item[] =
    ws && asked.symbols && asked.commands && matching.length === 0 && /\s/.test(asked.text)
      ? [
          {
            id: "find-code",
            label: `Find code about “${asked.text}”`,
            run: () => navigate({ to: "/ask", search: { q: asked.text } }),
          },
        ]
      : [];
  const groups: Group[] = [
    { id: "symbols", title: "Functions and classes", items: symbols },
    { id: "commands", title: "Commands", items: matching },
    { id: "files", title: "Files", items: files },
    { id: "described", title: "Find code", items: described },
  ].filter((g) => g.items.length > 0);
  const searching =
    asked.symbols && asked.text.length > 0 && (found.isFetching || foundFiles.isFetching || text !== asked.text);
  const all = groups.flatMap((g) => g.items);

  const close = (next: boolean) => {
    if (!next) setQuery("");
    onOpenChange(next);
  };
  return (
    <ModalOverlay className="cx-scrim" isOpen={isOpen} onOpenChange={close} isDismissable>
      <Modal className="cx-palette">
        <Dialog aria-label="Command palette">
          <Autocomplete inputValue={query} onInputChange={setQuery}>
            <SearchField aria-label="Go to a function, class, file or command" autoFocus className="cx-palette-input">
              <Input placeholder="Go to a function, class, file or command" />
            </SearchField>
            <Menu
              items={groups}
              className="cx-palette-list"
              renderEmptyState={() => (
                <p className="cx-empty">
                  {searching
                    ? "Searching."
                    : found.isError || foundFiles.isError
                      ? "Could not search the project. Commands still work."
                      : !ws && asked.symbols && asked.text
                        ? "No workspace is open, so only commands are found."
                        : "Nothing matches."}
                </p>
              )}
              onAction={(id) => {
                all.find((c) => c.id === id)?.run();
                close(false);
              }}
            >
              {(g) => (
                <MenuSection id={g.id} className="cx-palette-group">
                  <Header className="cx-palette-heading">{g.title}</Header>
                  <Collection items={g.items}>
                    {(c) => (
                      <MenuItem id={c.id} textValue={c.label} className="cx-palette-item">
                        <span className="cx-palette-label">{c.label}</span>
                        {c.detail && <span className="cx-palette-detail">{c.detail}</span>}
                      </MenuItem>
                    )}
                  </Collection>
                </MenuSection>
              )}
            </Menu>
          </Autocomplete>
          {/* With nothing else to list, the list itself says that the search failed. */}
          {current && !searching && all.length > 0 && (found.isError || foundFiles.isError) && (
            <p className="cx-empty" role="status">
              Could not search the project’s{" "}
              {found.isError ? (foundFiles.isError ? "functions, classes or files" : "functions and classes") : "files"}
              , so they are missing here.
            </p>
          )}
          <p className="cx-palette-keys" aria-hidden="true">
            <span>
              <kbd className="cx-kbd">↑</kbd> <kbd className="cx-kbd">↓</kbd> move
            </span>
            <span>
              <kbd className="cx-kbd">⏎</kbd> open
            </span>
            <span>
              <kbd className="cx-kbd">#</kbd> functions and classes only
            </span>
            <span>
              <kbd className="cx-kbd">&gt;</kbd> commands only
            </span>
            <span>
              <kbd className="cx-kbd">Esc</kbd> close
            </span>
          </p>
        </Dialog>
      </Modal>
    </ModalOverlay>
  );
}
