import { screen } from "@testing-library/react";
import type { UserEvent } from "@testing-library/user-event";

/** A filter of the Explorer's filter bar. With a symbol open the bar hides behind the toolbar's Filters
 * button, so that is pressed first when the bar is not shown. */
export async function filter(user: UserEvent, name: RegExp): Promise<HTMLElement> {
  if (!screen.queryByRole("toolbar", { name: "Filters" }))
    await user.click(await screen.findByRole("button", { name: /^Filters/ }));
  return screen.findByRole("button", { name });
}
