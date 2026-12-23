import { Outlet, useLocation, useNavigate } from "@tanstack/react-router";
import { ToggleButton } from "react-aria-components";
import { Announcer } from "../views/Announcer.tsx";
import { Segmented } from "../views/Segmented.tsx";

/** The screens a panel offers (VSC-06): the graph with its call tree and inspector, beside the code of each
 * use (Split, ADPT-06), the tests with the Test map, and the project's stats. */
export const SCREENS = [
  ["/explorer", "Graph"],
  ["/tests", "Tests"],
  ["/stats", "Stats"],
] as const;

/** A panel's root: a strip with the screens and the Follow cursor switch, then the screen. */
export function PanelRoot({ following, onFollow }: { following: boolean; onFollow: (on: boolean) => void }) {
  const navigate = useNavigate();
  const at = useLocation().pathname;
  const current = SCREENS.find(([path]) => at.startsWith(path))?.[0];
  return (
    <div className="cx-panel">
      <Announcer />
      <div className="cx-panel-bar">
        <Segmented
          label="Screen"
          value={current}
          options={SCREENS}
          onChange={(to) => void navigate(to === "/explorer" ? { to, search: { view: "split" } } : { to })}
        />
        <ToggleButton className="cx-button" isSelected={following} onChange={onFollow}>
          Follow cursor
        </ToggleButton>
      </div>
      <div className="cx-panel-body">
        <Outlet />
      </div>
    </div>
  );
}
