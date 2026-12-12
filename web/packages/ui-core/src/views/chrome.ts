import { createContext } from "react";

/** What a host gives the views: the command-palette key to name, and where a screen puts its own list. */
const platform =
  typeof navigator === "undefined"
    ? ""
    : ((navigator as Navigator & { userAgentData?: { platform?: string } }).userAgentData?.platform ??
      navigator.userAgent);
const isMac = /Mac|iPhone|iPad/i.test(platform);
export const paletteKey = isMac ? "⌘K" : "Ctrl K";

/** Where a screen puts its own list in the navigation rail (the Explorer's file tree). */
export const RailContext = createContext<HTMLElement | null>(null);
