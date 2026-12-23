# Checking with a screen reader

Automated rules check names and roles ([accessibility audit](../reviews/accessibility-2026-12.md)). They
cannot say whether the screens make sense when they are read aloud. This script is for a person to find that
out. It takes about 40 minutes with one screen reader. You need not use one every day, but a run by someone who
does is worth more: ask for their opinion after the last step.

## Set up

Use one of these pairs, and note the versions:

| System | Screen reader | Browser | Start and stop it | Next heading | List headings and landmarks |
| --- | --- | --- | --- | --- | --- |
| Windows | [NVDA](https://www.nvaccess.org/download/) (free) | Firefox or Chrome | Ctrl+Alt+N, Insert+Q | H | Insert+F7 |
| macOS | VoiceOver (built in) | Safari | Cmd+F5 | Ctrl+Option+Cmd+H | Ctrl+Option+U |

Open the sample project from the [tutorial, step 1](tutorial.md#1-get-the-sample-project), trust it so that its
tests can run, and start the server:

```bash
codeithax trust ~/tinyshop
codeithax serve --open ~/tinyshop
```

Then **turn the screen off or look away**, and do the steps with the keyboard. If you must look, write down
where: that is a finding.

## Steps

Each step says what you should be able to tell from listening. Answer yes, or say what you heard instead.

| # | Do | You should hear |
| --- | --- | --- |
| 1 | Open the page. Press Tab once, then Enter. | "Skip to content" first. After Enter you are in the main part, "Explorer". |
| 2 | List the landmarks. | The banner, "Screens", "Files", and the main part named after the screen. |
| 3 | Go to the tree in Files. Open `tinyshop` with the arrow keys, then `cart.py`. | Each row's name, its level, and whether it is open or closed. |
| 4 | Press Ctrl+K (Cmd+K). Type `subtotal`, press the down arrow, then Enter. | The results as you move through them, with the file of each. After Enter, the page title names `Cart.subtotal`. |
| 5 | Move through the main part by heading. | "Called by", with how many, then each caller with its file and line. The same for "Calls". |
| 6 | Go to "Inspector". Move through its tabs. | The name, what it does, and which tab is chosen. |
| 7 | On the Notes tab, add a note: "Check rounding". | The field's name before you type, and that the note was saved. |
| 8 | Go to Tests. Find the tests, then run them all. | That they were started, and the result when they end, without looking for it. |
| 9 | Go to the row of one test. | Its name, and its result in a word, not only a colour. |
| 10 | Go to Overview. Press "Show as table". | A table with a header for each column, and which folder uses which. |
| 11 | Go to Errors. Paste any Python traceback, then press Trace. | Whether it worked, and the message of the error. |
| 12 | Go to Settings (in the group "Project", which may be closed). Change the theme, then change it back. | The choices, and which one is chosen. |
| 13 | Stop the server (Ctrl+C in its terminal). Press any button that loads something. | That the server does not answer, and what to do. |

Three questions at the end:

1. Where did you get lost?
2. What was said too often, or at too great a length?
3. Could you use this for your own work? What would have to change first?

## Write it down

Open a [new issue](https://github.com/Gravelaw/Code-Ithax/issues/new) with the title "Screen reader run:
NVDA with Firefox" and paste this:

```text
Screen reader and version:
Browser and version:
System:
Code-Ithax version (codeithax --version):
I use a screen reader: every day / sometimes / first time

Steps that did not go as described (number, what I heard):
Where I looked at the screen:
Got lost at:
Said too often or too long:
Would have to change first:
```

A step that cannot be done at all blocks 1.0 (NFR-11). The other findings are ordered with the rest of the fix
list. Add a line for the run to the [accessibility audit](../reviews/accessibility-2026-12.md): the date, the
pair, what was found and the pull request that fixed it.
