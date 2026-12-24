import { useNavigate } from "@tanstack/react-router";
import { type ReactNode, useEffect, useRef } from "react";
import { Button } from "react-aria-components";
import { pathOf } from "../notes/marks.tsx";
import { isStacked } from "../Panes.tsx";
import { isFile } from "../words.ts";
import { NO_FILTERS } from "./FocusFilters.tsx";
import { SymbolCode } from "./SymbolCode.tsx";

/** A symbol's code in the inspector of a screen that lists something else, with the one way out to the
 * Explorer. `lines` are the ones the list is about: a trace's, or a note's block. */
export function CodeBeside(props: {
  ws: string;
  id: string;
  lines?: number[] | undefined;
  onSymbol: (id: string) => void;
}) {
  const navigate = useNavigate();
  // A file opens there as one, not as the symbol its code is in the index.
  const path = isFile(props.id) ? pathOf(props.id) : undefined;
  return (
    <div className="cx-beside">
      <SymbolCode
        ws={props.ws}
        id={props.id}
        lines={props.lines}
        brief
        filters={NO_FILTERS}
        onSelect={props.onSymbol}
      />
      <Button
        className="cx-button"
        onPress={() => navigate({ to: "/explorer", search: path ? { in: path } : { symbol: props.id } })}
      >
        Open in Explorer
      </Button>
    </div>
  );
}

/** What a list's inspector shows: the picked item, or in its place the code of a name pressed in it or beside
 * it (`?at=`), with the way back. So reading on never leaves the list (owner, 2026-12-24). */
export function Beside(props: {
  ws: string;
  at: string | undefined;
  /** Opens the code of a symbol here, or goes back to the item. */
  onAt: (id: string | undefined) => void;
  /** The item in words, for the way back ("the note"). */
  item?: string | undefined;
  lines?: number[] | undefined;
  /** Other places the symbol opens in. */
  links?: ReactNode;
  children?: ReactNode;
}) {
  const { at } = props;
  // What was pressed in the pane goes with its contents, so focus goes to the pane's top. Pressed in the list, it
  // keeps the focus, and the pane is brought into view where it stands under the list.
  const top = useRef<HTMLDivElement>(null);
  const was = useRef(at);
  // The row that opened the code, for Close: another row can stand for the same code.
  const from = useRef<HTMLElement>(null);
  useEffect(() => {
    const focused = document.activeElement;
    if (at !== undefined && focused instanceof HTMLElement && focused.closest("#cx-main")) from.current = focused;
    if (was.current === at) return;
    was.current = at;
    if (!document.activeElement?.closest("#cx-main")) top.current?.focus();
    else if (isStacked()) top.current?.scrollIntoView({ block: "nearest" });
  }, [at]);
  const back = () => {
    // With no item to go back to, the pane goes: focus returns to the row that opened it.
    if (!props.item) {
      const main = document.getElementById("cx-main");
      const row = from.current?.isConnected ? from.current : undefined;
      (row ?? main?.querySelector<HTMLElement>("button[aria-current='true']") ?? main)?.focus();
    }
    props.onAt(undefined);
  };
  return (
    <div ref={top} tabIndex={-1} className="cx-beside-pane">
      {/* Kept while a name's code is shown over it, so nothing typed in it is lost. */}
      <div hidden={at !== undefined}>{props.children}</div>
      {at !== undefined && (
        <>
          <button type="button" className="cx-link" onClick={back}>
            {props.item ? `← Back to ${props.item}` : "Close"}
          </button>
          <CodeBeside key={at} ws={props.ws} id={at} lines={props.lines} onSymbol={props.onAt} />
          {props.links}
        </>
      )}
    </div>
  );
}
