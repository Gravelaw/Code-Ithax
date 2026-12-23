import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { useSaid } from "../said.ts";

/** What a change says once it is done, as its mutation's `meta`: words, or words from the server's answer. */
type Said = string | ((answer: never) => string);

export const said = <T,>(words: string | ((answer: T) => string)): { said: Said } => ({ said: words });

/** Says aloud that something is done (WCAG 4.1.3): a screen reader reads this line, which is not drawn. A change
 * says what its mutation's `meta` holds (`said`); a job that the person started says how it ended (`live.ts`).
 * What shows its own status or error does not come here, or it would be read twice: a change leaves out its `meta`,
 * and a view that follows a job says which ends it shows itself (`useJobRun`). */
export function Announcer() {
  const client = useQueryClient();
  const line = useSaid();
  useEffect(
    () =>
      client.getMutationCache().subscribe((e) => {
        if (e.type !== "updated" || e.action.type !== "success") return;
        const words = e.mutation.meta?.said as string | ((answer: unknown) => string) | undefined;
        if (words) line.say(typeof words === "function" ? words(e.action.data) : words);
      }),
    [client, line.say],
  );
  return (
    <p role="status" className="cx-visually-hidden">
      {/* A new element each time: the same words twice in a row are read twice. */}
      <span key={line.count}>{line.words}</span>
    </p>
  );
}
