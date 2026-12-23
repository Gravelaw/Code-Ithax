import { paletteKey } from "@codeithax/ui-core/views/chrome.ts";
import { WordList } from "@codeithax/ui-core/views/help/Help.tsx";
import { COMMON, HELP, type Word } from "@codeithax/ui-core/views/help/words.ts";
import { Button, Dialog, Heading, Modal, ModalOverlay } from "react-aria-components";

export const GUIDES = "https://gravelaw.github.io/Code-Ithax/guides/tutorial/";

const KEYS: readonly Word[] = [
  [paletteKey, "Go to any function, file or screen by typing its name."],
  ["F", "Filters, with a function or class open."],
  ["R", "Reading mode: the open function on its own. Esc goes back."],
];

/** Help, from the top bar and the command palette: every screen in a sentence, its words, and the keys. The
 * screen the person is on is open; the others open on a click, so the list stays short. */
export function HelpDialog({
  isOpen,
  onOpenChange,
  here,
  onTutorial,
}: {
  isOpen: boolean;
  onOpenChange: (open: boolean) => void;
  here: string | undefined;
  onTutorial: () => void;
}) {
  return (
    <ModalOverlay className="cx-scrim" isOpen={isOpen} onOpenChange={onOpenChange} isDismissable>
      <Modal className="cx-palette cx-help">
        <Dialog>
          <div className="cx-help-head">
            <Heading slot="title" className="cx-title">
              Help
            </Heading>
            <Button className="cx-button" onPress={() => onOpenChange(false)}>
              Close
            </Button>
          </div>
          <p>
            Point at a screen’s name to see what it is for, or press the ? beside its title.{" "}
            <a href={GUIDES} target="_blank" rel="noreferrer">
              The longer, written tutorial
            </a>{" "}
            opens on the web and takes about 20 minutes.
          </p>
          <Button
            className="cx-button cx-primary"
            onPress={() => {
              onOpenChange(false);
              onTutorial();
            }}
          >
            Start the short tutorial
          </Button>
          {Object.entries(HELP).map(([screen, { what, words }]) =>
            words.length === 0 ? (
              <p key={screen} className="cx-help-screen">
                <strong>{screen}</strong> {what}
              </p>
            ) : (
              <details key={screen} className="cx-help-screen" open={screen === here}>
                <summary>
                  <strong>{screen}</strong> {what}
                </summary>
                <WordList words={words} />
              </details>
            ),
          )}
          <h3 className="cx-rail-heading">On most screens</h3>
          <WordList words={COMMON} />
          <h3 className="cx-rail-heading">Keys</h3>
          <WordList words={KEYS} />
        </Dialog>
      </Modal>
    </ModalOverlay>
  );
}
