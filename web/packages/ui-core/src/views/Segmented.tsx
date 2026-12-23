import { SelectionIndicator, ToggleButton, ToggleButtonGroup } from "react-aria-components";
import { num } from "./words.ts";

/** A `SegmentedControl`: one of a few choices, all in view, one picked at a time (Overview's level, Tests'
 * result filters). A choice can carry a count after its name. */
export function Segmented<T extends string>(props: {
  label: string;
  /** The picked choice, or none when what is open is not one of them. */
  value: T | undefined;
  options: readonly (readonly [T, string, count?: number | undefined])[];
  onChange: (v: T) => void;
}) {
  return (
    <ToggleButtonGroup
      aria-label={props.label}
      className="cx-segmented"
      selectionMode="single"
      disallowEmptySelection
      selectedKeys={props.value === undefined ? [] : [props.value]}
      onSelectionChange={(keys) => props.onChange([...keys][0] as T)}
    >
      {props.options.map(([v, text, count]) => (
        <ToggleButton key={v} id={v} className="cx-seg-item">
          <SelectionIndicator className="cx-seg-thumb" />
          {text}
          {count !== undefined && (
            <>
              {" "}
              <span className="cx-seg-count">{num(count)}</span>
            </>
          )}
        </ToggleButton>
      ))}
    </ToggleButtonGroup>
  );
}
