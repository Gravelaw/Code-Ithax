import { useEffect, useRef } from "react";
import { Button } from "react-aria-components";

/** The folder or file picked in Files, which narrows what the screen lists (Screens.md "Files narrows the
 * list"), and the way back to everything. Without one it says where to pick. */
export function FolderChip({ value, onClear }: { value: string; onClear: () => void }) {
  const hint = useRef<HTMLSpanElement>(null);
  const cleared = useRef(false);
  // All folders goes away with the folder: the hint that takes its place takes the focus too.
  useEffect(() => {
    if (value || !cleared.current) return;
    cleared.current = false;
    hint.current?.focus();
  }, [value]);
  if (!value)
    return (
      <span ref={hint} tabIndex={-1} className="cx-faint cx-folder-hint">
        Pick a folder or file in Files to list only what is in it.
      </span>
    );
  return (
    <span className="cx-note-fields cx-folder-chip">
      <span className="cx-tag cx-mono">{`In ${value}`}</span>
      <Button
        className="cx-button"
        onPress={() => {
          cleared.current = true;
          onClear();
        }}
      >
        All folders
      </Button>
    </span>
  );
}
