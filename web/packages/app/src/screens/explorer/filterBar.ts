import { screen } from "@testing-library/react";
import type { UserEvent } from "@testing-library/user-event";

/** Brings out the Explorer toolbar's rarer tools: Filters, Legend and Saved views. */
export async function options(user: UserEvent): Promise<void> {
  // The toolbar comes with the symbol, a moment after the screen.
  await screen.findAllByRole("button", { name: /^(Options|Fewer options)/ });
  const more = screen.queryByRole("button", { name: /^Options/ });
  if (more) await user.click(more);
}

/** A filter of the Explorer's filter bar. With a symbol open the bar hides behind the toolbar's Filters
 * button, itself under Options, so those are pressed first when the bar is not shown. */
export async function filter(user: UserEvent, name: RegExp): Promise<HTMLElement> {
  if (!screen.queryByRole("toolbar", { name: "Filters" })) {
    await options(user);
    await user.click(await screen.findByRole("button", { name: /^Filters/ }));
  }
  return screen.findByRole("button", { name });
}
