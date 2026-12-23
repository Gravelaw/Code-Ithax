import { Button } from "react-aria-components";

/** The folder or file picked in Files, which narrows what the screen lists (Screens.md "Files narrows the
 * list"), and the way back to everything. Without one it says where to pick. */
export function FolderChip({ value, onClear }: { value: string; onClear: () => void }) {
  if (!value) return <span className="cx-faint">Pick a folder or file in Files to list only what is in it.</span>;
  return (
    <span className="cx-note-fields">
      <span className="cx-tag cx-mono">{`In ${value}`}</span>
      <Button className="cx-button" onPress={onClear}>
        All folders
      </Button>
    </span>
  );
}
