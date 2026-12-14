/** What a host gives the views: the command-palette key to name. */
const platform =
  typeof navigator === "undefined"
    ? ""
    : ((navigator as Navigator & { userAgentData?: { platform?: string } }).userAgentData?.platform ??
      navigator.userAgent);
const isMac = /Mac|iPhone|iPad/i.test(platform);
export const paletteKey = isMac ? "⌘K" : "Ctrl K";
