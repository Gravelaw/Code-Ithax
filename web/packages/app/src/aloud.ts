import { applyEvent, endedInPoll } from "@codeithax/ui-core/live.ts";
import { useSaid } from "@codeithax/ui-core/said.ts";
import { QueryClient } from "@tanstack/react-query";
import { act } from "@testing-library/react";

/** What the app's undrawn line (`Announcer`) says to a screen reader now. */
export const aloud = () => document.querySelector("p.cx-visually-hidden[role=status]")?.textContent;

/** Sends the events of a job the person started, from its start to its `end`, and gives what is then said:
 * nothing when the view on screen says the end itself. */
export function aloudAtEnd(id: string, type: string, end: string, result?: object | null) {
  const send = (event: string, data: object) =>
    applyEvent(new QueryClient(), {
      seq: 1,
      type: event,
      workspace: "w1",
      ts: "",
      data: { id, type, ...data },
    } as never);
  act(() => {
    useSaid.setState({ words: "", count: 0 });
    endedInPoll.delete(id); // these events are news, not a replay
    send("job.created", { started_by: "user" });
    send(`job.${end}`, { result });
  });
  return aloud();
}
