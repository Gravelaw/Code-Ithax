import { screen, within } from "@testing-library/react";
import type { UserEvent } from "@testing-library/user-event";

/** Opens a tab of the symbol inspector: one in view, or one from its More menu (Screens.md "Explorer"). */
export async function openTab(user: UserEvent, scope: HTMLElement, name: string | RegExp): Promise<void> {
  const more = await within(scope).findByRole("button", { name: /^More/ });
  const tab = within(scope).queryByRole("tab", { name });
  if (tab) return user.click(tab);
  await user.click(more);
  await user.click(await screen.findByRole("menuitem", { name }));
}
