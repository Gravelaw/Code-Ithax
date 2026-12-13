import { useQuery } from "@tanstack/react-query";
import { must, useApi } from "../api.tsx";

/** How many tests have been found in the workspace, or undefined until read. It shares the rail's
 * `tests-count` query (read again when a job ends), so it costs no request when the rail has it. While
 * it is 0, "no test is linked" would read as "this code is untested" when no test was looked for yet. */
export function useTestsFound(ws: string | undefined): number | undefined {
  const api = useApi();
  const q = useQuery({
    queryKey: ["tests-count", ws],
    enabled: Boolean(ws),
    queryFn: async (): Promise<number> =>
      must((await api.GET("/api/v1/ws/{ws}/tests", { params: { path: { ws: ws ?? "" }, query: { limit: 1 } } })).data)
        .total,
  });
  return q.data;
}

/** What to say where a list of linked tests is empty: the symbol is a test itself, no test has been
 * found in the folder yet, or none is linked. */
export function noTestsText(isTest: boolean, found: number | undefined, none: string): string {
  if (isTest) return "It is a test itself.";
  if (found === 0) return "No tests found in this folder yet. Find tests on the Tests screen to link them.";
  return none;
}

/** How far a caller is from the changed code: "calls it directly", or "2 calls away from x". */
export function distanceText(depth: number, via: string): string {
  return depth === 1 ? `calls ${via} directly` : `${depth} calls away from ${via}`;
}
