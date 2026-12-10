import { Panes } from "./Panes.tsx";

export function IndexStatusScreen() {
  return (
    <Panes title="Index status" inspector={<p className="cx-empty">Select a file to see why it has its status.</p>}>
      <p className="cx-empty">Fresh, stale, failed and skipped files will be listed here.</p>
    </Panes>
  );
}
