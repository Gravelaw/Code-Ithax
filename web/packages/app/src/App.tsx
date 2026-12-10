import { type ApiClient, ApiError } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";

/** Placeholder until the three-pane shell lands: proves the bundle, tokens, fonts and auth work. */
export function App({ api }: { api: ApiClient }) {
  const hello = useQuery({
    queryKey: ["hello"],
    queryFn: async () => (await api.GET("/api/v1/hello")).data,
  });
  const signedOut = hello.error instanceof ApiError && hello.error.problem.status === 401;
  return (
    <main style={{ padding: "var(--space-8)" }}>
      <h1 style={{ fontSize: "var(--type-title-lg-size)", lineHeight: "var(--type-title-lg-line)" }}>Code-Ithax</h1>
      {hello.isPending && <p>Connecting to the local server.</p>}
      {signedOut && <p>Not signed in. Open the link that `codeithax serve` printed.</p>}
      {hello.error && !signedOut && <p>The local server did not answer. Is `codeithax serve` running?</p>}
      {hello.data && <p>Server {String((hello.data as Record<string, unknown>).version)} is running.</p>}
    </main>
  );
}
