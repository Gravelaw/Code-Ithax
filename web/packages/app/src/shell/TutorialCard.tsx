import { must, useApi } from "@codeithax/ui-core/api.tsx";
import type { Workspace } from "@codeithax/ui-core/model.ts";
import { useChosenWorkspace } from "@codeithax/ui-core/workspace.ts";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useRouterState } from "@tanstack/react-router";
import { useEffect, useRef } from "react";
import { Button } from "react-aria-components";
import { STEPS, useTutorial } from "./tutorial.ts";

/** Opens the sample project (`POST /sample`) and starts the tutorial on it at its first step. */
export function useStartTutorial() {
  const api = useApi();
  const client = useQueryClient();
  const navigate = useNavigate();
  const choose = useChosenWorkspace((s) => s.choose);
  const begin = useTutorial((s) => s.start);
  const open = useMutation({
    mutationFn: async () => must((await api.POST("/api/v1/sample")).data),
    onSuccess: async (ws) => {
      await client.invalidateQueries({ queryKey: ["workspaces"] });
      choose(ws.id);
      begin(ws.id);
      navigate({ to: "/explorer", search: {} });
    },
  });
  return { start: () => open.mutate(), starting: open.isPending, error: open.error, dismiss: open.reset };
}

/** The tutorial, in a corner of the app: offered once to someone new, then a step at a time. It never covers the
 * app or takes the focus away: each step is done in the app itself, and the card sees when it is. */
export function TutorialCard({
  ws,
  open,
  notes,
  tutorial,
}: {
  ws: string | undefined;
  open: Workspace[] | undefined;
  /** Open notes in the workspace shown. */
  notes: number | undefined;
  tutorial: ReturnType<typeof useStartTutorial>;
}) {
  const t = useTutorial();
  const choose = useChosenWorkspace((s) => s.choose);
  const navigate = useNavigate();
  const { path, symbol, entry } = useRouterState({
    select: ({ location: l }) => {
      const s = l.search as { symbol?: string; entry?: string };
      return { path: l.pathname, symbol: s.symbol, entry: s.entry };
    },
    structuralSharing: true,
  });
  const step = STEPS[t.step];
  const here = t.state === "on" && ws === t.ws;
  const counting = here && t.step === STEPS.length - 1;
  useEffect(() => {
    if (counting && t.notesBefore === undefined && notes !== undefined) t.count(notes);
  }, [counting, notes, t.notesBefore, t.count]);
  const reached = here && !t.done && step?.done({ path, symbol, entry, notes, notesBefore: t.notesBefore });
  useEffect(() => {
    if (reached) t.finish();
  }, [reached, t.finish]);
  // Next goes with the step, so the focus moves to the next step's title, where to read on.
  const title = useRef<HTMLHeadingElement>(null);
  const was = useRef(t.step);
  useEffect(() => {
    if (t.step > was.current) {
      pressed.current = false;
      title.current?.focus();
    }
    was.current = t.step;
  }, [t.step]);
  // A button of the card that did its work is gone from the page, and the focus with it. It goes on in the card then,
  // but only then: a step done in the app itself leaves the focus where the person works.
  const pressed = useRef(false);
  const next = useRef<HTMLButtonElement>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: what is drawn changes with these.
  useEffect(() => {
    if (!pressed.current || document.activeElement !== document.body) return;
    pressed.current = false;
    (next.current ?? title.current)?.focus();
  }, [here, t.done]);
  useEffect(() => {
    // Once the person has put the focus elsewhere, it is no longer the card's to move.
    const elsewhere = (e: FocusEvent) => {
      if (!(e.target instanceof Element && e.target.closest(".cx-tutorial"))) pressed.current = false;
    };
    document.addEventListener("focusin", elsewhere);
    return () => document.removeEventListener("focusin", elsewhere);
  }, []);
  const start = () => {
    pressed.current = true;
    tutorial.start();
  };
  const failed = tutorial.error && (
    <p className="cx-empty" role="alert">
      Could not open the sample project. {tutorial.error.message}
    </p>
  );

  const end = () => {
    tutorial.dismiss();
    t.end();
  };
  const back = () => {
    pressed.current = true;
    if (t.ws) choose(t.ws);
    // Without what the other project had open, which the sample does not have (as the workspace menu does).
    navigate(path === "/workspaces" ? { to: "/explorer" } : { to: ".", search: {} });
  };

  if (t.state === "off")
    return failed ? (
      <aside className="cx-tutorial" aria-label="Tutorial">
        {failed}
        <div className="cx-tutorial-actions">
          <Button className="cx-button" onPress={tutorial.dismiss}>
            Close
          </Button>
        </div>
      </aside>
    ) : null;
  if (t.state === "new")
    return (
      <aside className="cx-tutorial" aria-label="Tutorial">
        <h2 className="cx-tutorial-title">New to Code-Ithax?</h2>
        <p>Learn the basics in five small steps, on a sample project. It takes a few minutes.</p>
        {failed}
        <div className="cx-tutorial-actions">
          <Button className="cx-button cx-primary" isDisabled={tutorial.starting} onPress={start}>
            Start the tutorial
          </Button>
          <Button className="cx-button cx-ghost" onPress={end}>
            No thanks
          </Button>
        </div>
        <p className="cx-faint">You can start it later from Help.</p>
      </aside>
    );
  if (!here)
    return (
      <aside className="cx-tutorial" aria-label="Tutorial">
        <p>The tutorial is on the sample project, tinyshop.</p>
        {failed}
        <div className="cx-tutorial-actions">
          {open?.some((w) => w.id === t.ws) ? (
            <Button className="cx-button" onPress={back}>
              Go back to it
            </Button>
          ) : (
            <Button className="cx-button" isDisabled={tutorial.starting} onPress={start}>
              Start it again
            </Button>
          )}
          <Button className="cx-button cx-ghost" onPress={end}>
            End the tutorial
          </Button>
        </div>
      </aside>
    );
  if (!step)
    return (
      <aside className="cx-tutorial" aria-label="Tutorial">
        <h2 className="cx-tutorial-title" ref={title} tabIndex={-1}>
          That’s the tutorial
        </h2>
        <p>
          Map, function, what uses it, the program’s path, a note: reading any project goes like this. To open your own,
          go to{" "}
          <Link to="/workspaces" onClick={end}>
            Workspaces
          </Link>
          . The ? beside a title explains the words on that screen.
        </p>
        {failed}
        <div className="cx-tutorial-actions">
          <Button className="cx-button cx-primary" onPress={end}>
            Finish
          </Button>
        </div>
      </aside>
    );
  return (
    <aside className="cx-tutorial" aria-label="Tutorial">
      <p className="cx-faint">
        Step {t.step + 1} of {STEPS.length}
      </p>
      <h2 className="cx-tutorial-title" ref={title} tabIndex={-1}>
        {step.title}
      </h2>
      <p role="status">
        {t.done && <strong>Done. </strong>}
        {t.done ? step.seen : step.ask}
      </p>
      {failed}
      <div className="cx-tutorial-actions">
        {t.done ? (
          <Button ref={next} className="cx-button cx-primary" onPress={t.next}>
            Next
          </Button>
        ) : (
          <Link {...step.show} className="cx-button cx-tutorial-show" onClick={() => (pressed.current = !counting)}>
            Take me there
          </Link>
        )}
        <Button className="cx-button cx-ghost" onPress={end}>
          End the tutorial
        </Button>
      </div>
    </aside>
  );
}
