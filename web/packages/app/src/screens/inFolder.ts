import type { RouterHistory } from "@tanstack/react-router";
import { act } from "@testing-library/react";

/** Narrows the screen to a folder or file, or to nothing, as picking its row in Files does: through `?in=`
 * (FilesPane.test.tsx picks the row itself). */
export function inFolder(history: RouterHistory, path?: string) {
  const search = new URLSearchParams(history.location.search);
  if (path) search.set("in", path);
  else search.delete("in");
  act(() => history.push(`${history.location.pathname}?${search}`));
}
