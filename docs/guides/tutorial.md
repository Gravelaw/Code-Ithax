# Tutorial: your first project

This tutorial takes about 20 minutes. It walks you through a small sample project, a shop with a cart and
discount codes. You will:

1. open the project and see its map,
2. find a function and see what calls it and what it calls,
3. run the tests and see which code they reach,
4. trace an error back to the line that raised it,
5. leave a note on a function,
6. change the code and see what the change affects,
7. ask the same questions from a coding agent.

You need Code-Ithax installed, with `codeithax doctor` showing only `[ok ]` lines. If it isn't installed
yet, follow [First run, step 1](first-run.md#1-install) and come back. The commands below are for a bash
shell. On Windows, use Git Bash or WSL, as you did for the install.

## 1. Get the sample project

The sample project, `tinyshop`, is in the `examples/tinyshop` folder of the Code-Ithax clone you built from
([on GitHub](https://github.com/Gravelaw/Code-Ithax/tree/main/examples/tinyshop)). Copy it to a folder of
its own, so your edits don't touch the clone, and make it a git repository. Code-Ithax uses git to show
what you changed (step 7).

```bash
cp -r path/to/Code-Ithax/examples/tinyshop ~/tinyshop
cd ~/tinyshop
git init -q && git add . && git commit -qm "tinyshop"
uv sync                                    # makes .venv, with pytest in it, for the tests
uv run python -m tinyshop apple:3 bread SAVE10
```

The last command prints a receipt:

```text
3 x apple      1.50
1 x bread      2.20
code SAVE10
total          3.33
```

The project has five small files in `tinyshop/`. `prices.py` holds the price list and discount codes,
`cart.py` the `Cart` class, `receipt.py` prints the receipt and `cli.py` reads the command line. There are
four tests in `tests/`.

## 2. Open it

```bash
codeithax serve --open ~/tinyshop
```

The server prints an address like `http://127.0.0.1:53817/launch?token=…`. Open it in your browser. Leave
the terminal open: the server runs until you press Ctrl+C there.

Code-Ithax indexes the project straight away. A project this size takes a second or two. The bar at the
bottom of the window shows what it is doing, for example "Checking calls with Jedi", and then "Watching
for changes": from now on, every file you save is indexed again.

## 3. See the map

Click **Overview** in the left-hand menu.

![Overview: the tests folder uses the tinyshop folder; the panel on the right lists the README's reading order](../media/tutorial/overview.png)

Each box is a folder, and an arrow means "uses": here the tests use the shop's code. Click a box to
see, on the right, its files, what it uses and what uses it; click a file there to read its code. Double-click
a box to open the folder on the map. **Files** and **Clusters** at the top show the same map at file level, or
grouped by how tightly the code is connected.

The **Start here** panel on the right lists the files that the project's README links to, in order. It is
the reading order the author intended. Click **the command line** to open `cli.py`.

## 4. Find a function

Click **Explorer**, then type `total` in **Find a symbol**. The search finds functions, classes, methods
and variables by name, and by the words in their docstrings.

![Explorer search for "total": Cart.total, apply_discount, format_receipt and two tests](../media/tutorial/search.png)

You can search from anywhere, too: press Ctrl+K (⌘K on a Mac) and type a name.

Click **total** (`Cart.total`). Explorer opens its code in the middle; click a name in it to go to where that
name is defined. The **inspector**, on the far right, shows its signature and docstring. Its tabs list every
relation, the tests that reach it, and its notes.

Now click **Graph**, above the code, to see the same function as a picture:

![The focus graph of Cart.total: called by format_receipt and a test, calls subtotal and apply_discount; its code on the right](../media/tutorial/focus.png)

- **Called by**, on the left: `format_receipt` and the test `test_total_no_code` call it. Each card shows
  the line of the call and the arguments it passes.
- **Calls**, on the right: it calls `subtotal` and `apply_discount`.
- The **inspector** now shows the code.

Every card ends with a confidence, such as **high · Jedi**:

- **high** means the code says so directly, or the Jedi checker confirmed the call.
- **medium** means the name was resolved through the file's imports.
- **low** means only the name matched, so treat it as a guess.

Use **Filters** to hide the guesses. This sample project is small and plain, so almost everything is
high. In a larger project you will see all three.

Click any card to move to that function. Its graph replaces this one, and the back arrow at the top
returns. **Code** goes back to the source, and **Split** shows both side by side; Explorer remembers the one
you pick. **File** and **Project** zoom the graph out to the whole file, or to the whole project.

## 5. Run the tests

Running tests means running the project's code, so Code-Ithax only does it in folders you have trusted.
In a second terminal:

```bash
codeithax trust ~/tinyshop
```

Then click **Tests**, click **Find tests**, then **Run all tests**. Code-Ithax runs them with the project's
own Python, here the `.venv` that `uv sync` made, and measures which code each test reaches.

![Tests: four tests passed; the Covers column lists the code each one reaches](../media/tutorial/tests.png)

The **Covers** column lists what each test reached. Go back to Explorer and open `apply_discount` (search
for it, or click it in the Covers column). Its **Tests** tab in the inspector now lists the tests that
reach it and whether they passed.

Under **More views** on the Tests screen, **Functions without a test** and **Lines no test reaches** show what
is left to check.

## 6. Trace an error

The shop has a bug: an unknown discount code crashes it. In the terminal:

```bash
uv run python -m tinyshop apple SAVE5
```

It ends with `KeyError: 'SAVE5'`. Copy the whole traceback, from `Traceback (most recent call last):` to
the last line. Click **Errors**, paste it into **Stack trace** and click **Trace**.

![Errors: the KeyError's path through the project, and suspects ranked with reasons](../media/tutorial/errors.png)

Code-Ithax matches each line of the traceback to a function in the index:

- The **error path** shows the five steps from where the program started to the line that raised the
  error. **Show as table** lists them as text.
- The **Suspects** list ranks the functions most likely at fault, with the reason for each. Here the top
  one is `apply_discount`, which raised the error at `rate = DISCOUNTS[code]`.

Failing tests sharpen the ranking, because they show which code ran when things went wrong. If you set up
a language model with `codeithax llm setup`, **Possible causes** can explain the error too. That is the only
step that sends code off your machine, and only when you ask. If you use a coding agent such as Claude Code,
the same place has words to paste into it, so it explains the error on your plan with that agent.

## 7. Leave a note

Notes keep what you learn next to the code. Open `apply_discount` in Explorer and click the inspector's
**Notes** tab. Write a note, for example "An unknown code raises KeyError. Should it be ignored instead?",
add the tag `question` and your name, and click **Add note**.

![A note on apply_discount, with its tag and author, and buttons to edit, move, resolve or delete it](../media/tutorial/note.png)

The note stays attached to `apply_discount`, even when the function is edited, moved or renamed. If
Code-Ithax can't be sure where the note belongs any more, it marks it **Needs review** instead of losing
it. The **Notes** screen lists every note, and you can search them by text and tag.

## 8. Change the code and see what it affects

Fix the bug. Open `~/tinyshop/tinyshop/prices.py` in any editor and change the line in `apply_discount`
from

```python
    rate = DISCOUNTS[code]
```

to

```python
    rate = DISCOUNTS.get(code, 0.0)
```

and save. Code-Ithax indexes the file again as soon as you save it.

Click **Changes**. It lists, function by function, what changed since your last commit: `apply_discount`,
modified, one line added and one removed. Click it to see the diff.

![Changes: apply_discount modified in tinyshop/prices.py](../media/tutorial/changes.png)

Now open `apply_discount` in Explorer and click **Impact** in the inspector. It shows what the change could
break, and which tests to run:

![Impact of apply_discount: three tests to run, and the callers up to three calls away](../media/tutorial/impact.png)

- **Tests to run**: the tests linked to the changed code first, then the tests of its callers. Click
  **Run these 3** to run just those.
- **Callers**: everything that reaches `apply_discount`, up to three calls away. Here that is `total`,
  then `format_receipt`, then `main`.

Run `uv run python -m tinyshop apple SAVE5` again: the unknown code is now ignored. Resolve your note
in Explorer if you like.

## 9. Ask from a coding agent

Coding agents can use the same index through MCP. With Claude Code, for example, register Code-Ithax
once:

```bash
claude mcp add --transport stdio code-ithax -- codeithax mcp
```

Then start Claude Code in `~/tinyshop` and ask things like:

- "Use code-ithax: who calls `apply_discount`, and which tests cover it?"
- "Use code-ithax to trace this error:" and paste the traceback from step 6.
- "What would changing `Cart.subtotal` affect?"

The agent sees the same callers, tests and confidences you saw in the app. [MCP setup](mcp-setup.md) has
the setup for VS Code, Cursor and Codex, and explains what agents may do in a folder:
`codeithax policy ~/tinyshop` shows it.

## Next steps

Open one of your own projects:

```bash
codeithax serve --open path/to/your/project
```

- [First run](first-run.md) covers the rest of the setup: opening code in your editor
  (`codeithax editor set`), C++ build commands, the VS Code and Jupyter extensions, and where your data
  is kept.
- The [command line](../reference/cli.md), [MCP tools](../reference/mcp-tools.md) and
  [REST API](../reference/rest-api.md) references list everything else.

To tidy up after the tutorial, stop the server with Ctrl+C, then run `codeithax trust --revoke ~/tinyshop`
and delete `~/tinyshop`.
