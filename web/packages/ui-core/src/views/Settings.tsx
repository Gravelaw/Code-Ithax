import { ApiError, type components } from "@codeithax/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { type NavPlace, type ThemeChoice, useLayout, useMotion, useTheme } from "../theme.ts";
import { useWorkspace } from "../workspace.ts";
import { SET_HINT, showCommand } from "./explorer/OpenInEditor.tsx";
import { Panes } from "./Panes.tsx";
import { num } from "./words.ts";

export type WorkspaceSettings = components["schemas"]["WorkspaceSettingsOut"];

/** The test time limit the server takes, in seconds (ADR-71). */
export const TIMEOUT = { min: 30, max: 86_400 };

/** Skip lines as typed: one per line, blank lines dropped. */
export const skipLines = (text: string): string[] =>
  text
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean);

/** The build command in words: the CMake default, no build, or the command. */
export function buildWords(cmd: string[] | null): string {
  if (cmd === null) return "The default: C++ code is built with CMake. Projects in other languages need no build.";
  if (cmd.length === 0) return "No build: tests run on what is already built.";
  return showCommand(cmd);
}

/** Settings (Screens.md "Settings"): this workspace's folders to skip and test time limit (`GET/PUT
 * /ws/{ws}/settings`, ADR-71), the build and editor commands, which are set in a terminal (ADR-30,
 * ADR-36), and the theme, kept in this browser. */
export function SettingsScreen() {
  const { workspace, isError, isSuccess } = useWorkspace();
  const ws = workspace?.id;
  return (
    <Panes title="Settings" meta={workspace ? `For ${workspace.name}, saved in its state on this machine` : undefined}>
      <div className="cx-settings">
        {ws ? (
          <WorkspaceSettingsForm key={ws} ws={ws} />
        ) : isError ? (
          <p className="cx-empty">Could not load the workspaces, so their settings are not shown.</p>
        ) : isSuccess ? (
          <p className="cx-empty">No workspace is open, so there are no workspace settings to set.</p>
        ) : (
          <p className="cx-empty cx-wait">Loading the workspace.</p>
        )}
        <EditorSection />
        <ThemeSection />
      </div>
    </Panes>
  );
}

function WorkspaceSettingsForm({ ws }: { ws: string }) {
  const api = useApi();
  const client = useQueryClient();
  const settings = useQuery({
    queryKey: ["ws-settings", ws],
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/settings", { params: { path: { ws } } })).data) as WorkspaceSettings,
  });
  if (settings.isError) return <p className="cx-empty">Could not load the settings. {settings.error.message}</p>;
  if (!settings.data) return <p className="cx-empty cx-wait">Loading the settings.</p>;
  const s = settings.data;
  const save = async (body: { skip?: string[]; test_run_timeout_s?: number }) => {
    const out = must((await api.PUT("/api/v1/ws/{ws}/settings", { params: { path: { ws } }, body })).data);
    client.setQueryData(["ws-settings", ws], out);
  };
  return (
    <>
      <SkipSection initial={s.skip} save={save} />
      <TimeoutSection initial={s.test_run_timeout_s} save={save} />
      <section className="cx-settings-section" aria-labelledby="set-builds">
        <h2 id="set-builds" className="cx-rel-head">
          Builds
        </h2>
        <p className="cx-faint">The command that builds the code before C++ tests and precise mode.</p>
        <p className={s.build_command?.length ? "cx-mono" : undefined}>{buildWords(s.build_command ?? null)}</p>
        <p className="cx-faint">
          A command runs code, so it is set in a terminal, not here: <code>{s.build_command_cli}</code>
        </p>
      </section>
    </>
  );
}

type Save = (body: { skip?: string[]; test_run_timeout_s?: number }) => Promise<void>;

/** A save's result in words: saved, or the server's reason (a 400 writes nothing). */
function useSave(save: Save) {
  return useMutation({ mutationFn: save });
}

function SkipSection({ initial, save }: { initial: string[]; save: Save }) {
  const [text, setText] = useState(initial.join("\n"));
  const run = useSave(save);
  const changed = skipLines(text).join("\n") !== initial.join("\n");
  return (
    <section className="cx-settings-section" aria-labelledby="set-skip">
      <h2 id="set-skip" className="cx-rel-head">
        Folders to skip
      </h2>
      <p className="cx-faint">
        Lines in the .gitignore style, after the project's own .codeithaxignore; a line starting with ! takes a path
        back in. Saving a change indexes the whole workspace again.
      </p>
      <label className="cx-field-label">
        Skip, one per line
        <textarea className="cx-input cx-mono" rows={5} value={text} onChange={(e) => setText(e.target.value)} />
      </label>
      <SaveRow
        busy={run.isPending}
        changed={changed}
        primary
        onSave={() => run.mutate({ skip: skipLines(text) })}
        onDiscard={() => {
          setText(initial.join("\n"));
          run.reset();
        }}
        done={run.isSuccess && !changed ? "Saved. The workspace is being indexed again." : undefined}
        error={run.error}
      />
    </section>
  );
}

function TimeoutSection({ initial, save }: { initial: number; save: Save }) {
  const [text, setText] = useState(String(initial));
  const run = useSave(save);
  const n = Number(text);
  const valid = Number.isInteger(n) && n >= TIMEOUT.min && n <= TIMEOUT.max;
  const changed = n !== initial;
  return (
    <section className="cx-settings-section" aria-labelledby="set-tests">
      <h2 id="set-tests" className="cx-rel-head">
        Tests
      </h2>
      <p className="cx-faint">
        A test run that takes longer is stopped. Test commands are found from each framework's own setup.
      </p>
      <label className="cx-field-label">
        Time limit for a test run, in seconds ({TIMEOUT.min} to {num(TIMEOUT.max)})
        <input
          className="cx-input"
          type="number"
          min={TIMEOUT.min}
          max={TIMEOUT.max}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      </label>
      {!valid && (
        <p className="cx-empty" role="alert">
          Give a whole number of seconds from {TIMEOUT.min} to {num(TIMEOUT.max)}.
        </p>
      )}
      <SaveRow
        busy={run.isPending}
        changed={changed && valid}
        onSave={() => run.mutate({ test_run_timeout_s: n })}
        onDiscard={() => {
          setText(String(initial));
          run.reset();
        }}
        done={run.isSuccess && !changed ? "Saved." : undefined}
        error={run.error}
      />
    </section>
  );
}

function SaveRow(props: {
  /** The view's one filled button (design/system Button); the other Save stays outlined. */
  primary?: boolean;
  busy: boolean;
  changed: boolean;
  onSave: () => void;
  onDiscard: () => void;
  done?: string;
  error: Error | null;
}) {
  return (
    <>
      <div className="cx-settings-save">
        <Button
          className={props.primary ? "cx-button cx-primary" : "cx-button"}
          isDisabled={props.busy || !props.changed}
          onPress={props.onSave}
        >
          {props.busy ? "Saving" : "Save"}
        </Button>
        <Button className="cx-button cx-ghost" isDisabled={props.busy} onPress={props.onDiscard}>
          Discard changes
        </Button>
      </div>
      {props.done && (
        <p className="cx-faint" role="status">
          {props.done}
        </p>
      )}
      {props.error && (
        <p className="cx-empty" role="alert">
          {props.error instanceof ApiError && props.error.problem.status === 400
            ? `Not saved: ${props.error.message}`
            : `Could not save. ${props.error.message}`}
        </p>
      )}
    </>
  );
}

/** The editor command Open in editor runs (`GET /settings/editor`), set in a terminal (ADR-30). */
function EditorSection() {
  const api = useApi();
  const editor = useQuery({
    queryKey: ["editor-settings"],
    retry: false,
    queryFn: async () => must((await api.GET("/api/v1/settings/editor")).data),
  });
  return (
    <section className="cx-settings-section" aria-labelledby="set-editor">
      <h2 id="set-editor" className="cx-rel-head">
        Editor
      </h2>
      <p className="cx-faint">What Open in editor runs.</p>
      {editor.isError && <p className="cx-empty">Could not load it. {editor.error.message}</p>}
      {editor.data && <p className="cx-mono">{showCommand(editor.data.command)}</p>}
      <p className="cx-faint">
        Set it in a terminal: <code>{SET_HINT}</code>
      </p>
    </section>
  );
}

const THEMES: [ThemeChoice, string][] = [
  ["system", "Match system"],
  ["paper", "Paper (light)"],
  ["ink", "Ink (dark)"],
];

const NAV_PLACES: [NavPlace, string][] = [
  ["side", "In a rail on the left"],
  ["top", "In a menu bar at the top"],
];

/** The theme and where the screens are listed, kept in this browser (the palette sets both too). */
function ThemeSection() {
  const choice = useTheme((s) => s.choice);
  const setChoice = useTheme((s) => s.setChoice);
  const nav = useLayout((s) => s.nav);
  const setNav = useLayout((s) => s.setNav);
  const reduced = useMotion((s) => s.reduced);
  const setReduced = useMotion((s) => s.setReduced);
  return (
    <section className="cx-settings-section" aria-labelledby="set-theme">
      <h2 id="set-theme" className="cx-rel-head">
        Appearance
      </h2>
      <fieldset className="cx-settings-radios">
        <legend className="cx-faint">Theme. Both meet the same contrast rules.</legend>
        {THEMES.map(([value, label]) => (
          <label key={value} className="cx-ws-check">
            <input
              type="radio"
              name="theme"
              value={value}
              checked={choice === value}
              onChange={() => setChoice(value)}
            />
            {label}
          </label>
        ))}
      </fieldset>
      <fieldset className="cx-settings-radios">
        <legend className="cx-faint">Screens list</legend>
        {NAV_PLACES.map(([value, label]) => (
          <label key={value} className="cx-ws-check">
            <input type="radio" name="nav-place" value={value} checked={nav === value} onChange={() => setNav(value)} />
            {label}
          </label>
        ))}
      </fieldset>
      <fieldset className="cx-settings-radios">
        <legend className="cx-faint">
          Motion. Panes, menus and graph boxes glide to their new place. It is always off when your system asks for
          reduced motion.
        </legend>
        <label className="cx-ws-check">
          <input type="checkbox" checked={reduced} onChange={(e) => setReduced(e.target.checked)} />
          Reduce motion
        </label>
      </fieldset>
    </section>
  );
}
