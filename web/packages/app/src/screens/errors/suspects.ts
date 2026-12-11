import type { components } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { must, useApi } from "../../api.tsx";

export type Suspects = components["schemas"]["SuspectsOut"];

/** An error's suspects, the first `limit` of them (TRACE-05, ADR-52). The Suspects list and the error path
 * both read it with the limit the list was opened to, so a symbol listed is a symbol marked. A page stays
 * fresh for a few seconds so the second of them to mount does not ask again; live events invalidate it. */
export function useSuspects(ws: string, id: string, limit: number) {
  const api = useApi();
  return useQuery({
    queryKey: ["error-suspects", ws, id, limit],
    placeholderData: (previous: Suspects | undefined) => previous,
    staleTime: 10_000,
    queryFn: async () =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/errors/{error_id}/suspects", {
            params: { path: { ws, error_id: id }, query: { limit } },
          })
        ).data,
      ),
  });
}
