import { FALLBACKS, makeRouteTree } from "@codeithax/ui-core/routes.tsx";
import { createRouter, type RouterHistory } from "@tanstack/react-router";
import { Shell } from "./shell/Shell.tsx";

export const routeTree = makeRouteTree(Shell);

export function makeRouter(history?: RouterHistory) {
  return createRouter({ routeTree, ...FALLBACKS, ...(history ? { history } : {}) });
}

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof makeRouter>;
  }
}
