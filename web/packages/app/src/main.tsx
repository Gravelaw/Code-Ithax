import "@codeithax/ui-core/fonts.css";
import "@codeithax/ui-core/tokens.css";
import "@codeithax/ui-core/base.css";
import "@codeithax/ui-core/views/styles.ts";
import { createApiClient } from "@codeithax/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App.tsx";

const root = document.getElementById("root");
if (root) {
  createRoot(root).render(
    <StrictMode>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <App api={createApiClient()} events="browser" />
      </QueryClientProvider>
    </StrictMode>,
  );
}
