import { paletteKey } from "../shell/Shell.tsx";
import { Panes } from "./Panes.tsx";

export function ExplorerScreen() {
  return (
    <Panes title="Explorer" inspector={<p className="cx-empty">Select a symbol to see its code and relations.</p>}>
      <p className="cx-empty">Search for a symbol with {paletteKey}. The tree and graph come next.</p>
    </Panes>
  );
}
