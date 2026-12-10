import type { ApiClient } from "@codeithax/api-client";
import { type RouterHistory, RouterProvider } from "@tanstack/react-router";
import { useState } from "react";
import { ApiContext } from "./api.tsx";
import { makeRouter } from "./router.tsx";

export function App({ api, history }: { api: ApiClient; history?: RouterHistory }) {
  const [router] = useState(() => makeRouter(history));
  return (
    <ApiContext.Provider value={api}>
      <RouterProvider router={router} />
    </ApiContext.Provider>
  );
}
