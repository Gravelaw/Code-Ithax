import { useNavigate, useRouter } from "@tanstack/react-router";
import { useCallback, useEffect, useRef, useState } from "react";

/** How long typing rests before it is written to the address: browsers limit how often a page may do that. */
const TYPED_MS = 250;

/** Changes some of the screen's own search parameters and keeps the others, so that Back and a reload show the
 * screen as it was left (NAV-04). `undefined` takes a parameter away. A filter replaces the history entry, so
 * one Back leaves the screen; `push` adds one, for a step the person can go back from. */
export function useSetSearch<Search extends object>() {
  const navigate = useNavigate();
  return useCallback(
    (change: Partial<Search>, push = false) =>
      navigate({
        to: ".",
        replace: !push,
        resetScroll: false,
        // The caller names the screen's own parameters; "." cannot tell the router which screen that is.
        search: ((now: Search) => ({ ...now, ...change })) as never,
      }),
    [navigate],
  );
}

/** The workspace each history entry was shown in, by the router's key for the entry. */
const shownIn = new Map<string, string>();

/** A screen's search parameters and the way to change them. The ones in `own` belong to one workspace (a folder
 * in it, say): in another workspace they read as not given at once, and leave the address. That holds for the
 * entry open when the workspace changes and for earlier ones that Back returns to (until the page reloads). */
export function useAddress<Search extends object>(search: Search, ws: string, own: readonly (keyof Search)[]) {
  const set = useSetSearch<Search>();
  // From the history itself: on a step back the router gives the screen that entry's search before its location.
  const entry = useRouter().history.location.state.__TSR_key ?? "";
  const [of, setOf] = useState(ws);
  const given = own.some((k) => search[k] !== undefined);
  const moved = of !== "" && ws !== "" && of !== ws;
  if (of !== ws && ws !== "" && (!moved || !given)) setOf(ws);
  const left = moved || (ws !== "" && (shownIn.get(entry) ?? ws) !== ws);
  useEffect(() => {
    if (entry && ws && !shownIn.has(entry)) shownIn.set(entry, ws);
  }, [entry, ws]);
  const none = Object.fromEntries(own.map((k) => [k, undefined])) as Partial<Search>;
  const clear = useRef(() => {});
  clear.current = () => void set(none);
  useEffect(() => {
    if (left && given) clear.current();
  }, [left, given]);
  return [left ? { ...search, ...none } : search, set] as const;
}

/** One of a parameter's known values, or the usual one when the address holds none or another. */
export function among<V extends string>(values: readonly V[], value: string | undefined, usual: V): V {
  return values.find((v) => v === value) ?? usual;
}

/** What is typed in a field before it is applied. The applied value replaces it when that changes (Back, a
 * folder picked in Files), and another workspace starts it again. */
export function useDraft(value: string, ws: string): [string, (text: string) => void] {
  const [text, setText] = useState(value);
  const [from, setFrom] = useState({ value, ws });
  if (from.value !== value || from.ws !== ws) {
    setFrom({ value, ws });
    setText(value);
  }
  return [text, setText];
}

/** A field that filters as it is typed in: shown at once, written to the address when the typing rests or the
 * field is left, so that what is picked or opened next comes after it in the history. */
export function useTyped(value: string, ws: string, write: (text: string) => void) {
  const [text, setText] = useDraft(value, ws);
  const latest = useRef(write);
  latest.current = write;
  const waiting = useRef<{ text: string; timer: ReturnType<typeof setTimeout> }>(undefined);
  const settle = () => {
    const last = waiting.current;
    if (!last) return;
    clearTimeout(last.timer);
    waiting.current = undefined;
    latest.current(last.text);
  };
  useEffect(() => () => clearTimeout(waiting.current?.timer), []);
  const onChange = (next: string) => {
    setText(next);
    clearTimeout(waiting.current?.timer);
    waiting.current = { text: next, timer: setTimeout(settle, TYPED_MS) };
  };
  return { value: text, onChange, onBlur: settle };
}
