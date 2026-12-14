import { ToggleButton, ToggleButtonGroup } from "react-aria-components";

/** A `SegmentedControl`: one of a few choices, all in view, one picked at a time (Overview's level and
 * confidence, Flows' kind). */
export function Segmented<T extends string>(props: {
  label: string;
  value: T;
  options: readonly (readonly [T, string])[];
  onChange: (v: T) => void;
}) {
  return (
    <ToggleButtonGroup
      aria-label={props.label}
      className="cx-segmented"
      selectionMode="single"
      disallowEmptySelection
      selectedKeys={[props.value]}
      onSelectionChange={(keys) => props.onChange([...keys][0] as T)}
    >
      {props.options.map(([v, text]) => (
        <ToggleButton key={v} id={v} className="cx-seg-item">
          {text}
        </ToggleButton>
      ))}
    </ToggleButtonGroup>
  );
}
