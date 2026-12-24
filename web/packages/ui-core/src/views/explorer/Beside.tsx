import { useNavigate } from "@tanstack/react-router";
import { type ReactNode, useEffect, useRef } from "react";
import { Button } from "react-aria-components";
import { isStacked } from "../Panes.tsx";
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
      <Button className="cx-button" onPress={() => navigate({ to: "/explorer", search: { symbol: props.id } })}>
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
  useEffect(() => {
    if (was.current === at) return;
    was.current = at;
    if (!document.activeElement?.closest("#cx-main")) top.current?.focus();
    else if (isStacked()) top.current?.scrollIntoView({ block: "nearest" });
  }, [at]);
  return (
    <div ref={top} tabIndex={-1} className="cx-beside-pane">
      {at === undefined ? (
        props.children
      ) : (
        <>
          <button type="button" className="cx-link" onClick={() => props.onAt(undefined)}>
            {props.item ? `← Back to ${props.item}` : "Close"}
          </button>
          <CodeBeside key={at} ws={props.ws} id={at} lines={props.lines} onSymbol={props.onAt} />
          {props.links}
        </>
      )}
    </div>
  );
}
