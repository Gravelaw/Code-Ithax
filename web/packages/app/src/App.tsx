import type { ApiClient, SocketLike } from "@codeithax/api-client";
import { type RouterHistory, RouterProvider } from "@tanstack/react-router";
import { useState } from "react";
import { ApiContext, EventsContext } from "./api.tsx";
import { makeRouter } from "./router.tsx";

/** `events`: "browser" opens the real WebSocket; a function gives tests a fake; omitted, no stream. */
export function App({
  api,
  history,
  events,
}: {
  api: ApiClient;
  history?: RouterHistory;
  events?: "browser" | ((url: string) => SocketLike);
}) {
  const [router] = useState(() => makeRouter(history));
  return (
    <ApiContext.Provider value={api}>
      <EventsContext.Provider value={events}>
        <RouterProvider router={router} />
      </EventsContext.Provider>
    </ApiContext.Provider>
  );
}
