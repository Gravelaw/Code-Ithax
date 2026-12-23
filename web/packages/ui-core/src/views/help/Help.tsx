import type { ReactElement } from "react";
import { Button, Dialog, DialogTrigger, Popover, Tooltip, TooltipTrigger } from "react-aria-components";
import { HELP, type Word } from "./words.ts";

/** How long the pointer rests on something before its tip shows: long enough to pass over on the way. */
const TIP_DELAY = 600;
/** How long it stays once the pointer has left: long enough to move onto the tip, which then stays (WCAG 1.4.13). */
const TIP_STAYS = 300;

/** A few words about a control, on hover and on keyboard focus. The control must be one that takes focus. A
 * touch screen shows no tips: what one says is also behind the ? beside the screen's title and in Help. */
export function Tip({
  text,
  placement = "bottom",
  children,
}: {
  text: string | undefined;
  placement?: "bottom" | "right";
  children: ReactElement;
}) {
  if (!text) return children;
  return (
    <TooltipTrigger delay={TIP_DELAY} closeDelay={TIP_STAYS}>
      {children}
      <Tooltip className="cx-tip" placement={placement} offset={6}>
        {text}
      </Tooltip>
    </TooltipTrigger>
  );
}

export function WordList({ words }: { words: readonly Word[] }) {
  if (words.length === 0) return null;
  return (
    <dl className="cx-help-words">
      {words.map(([word, means]) => (
        <div key={word}>
          <dt>{word}</dt>
          <dd>{means}</dd>
        </div>
      ))}
    </dl>
  );
}

/** The ? beside a screen's title: what the screen is for and what its words mean, by click, tap or key.
 * Nothing on a page that is no screen (an unknown address). */
export function ScreenHelp({ screen }: { screen: string }) {
  const help = HELP[screen];
  if (!help) return null;
  return (
    <DialogTrigger>
      <Button className="cx-icon-button cx-help-button" aria-label={`What is ${screen}?`}>
        ?
      </Button>
      <Popover className="cx-popover cx-help-popover" placement="bottom start">
        <Dialog className="cx-popover-body" aria-label={`About ${screen}`}>
          <p>{help.what}</p>
          <WordList words={help.words} />
        </Dialog>
      </Popover>
    </DialogTrigger>
  );
}
