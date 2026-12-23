# Running the beta

The 1.0 release waits for 5 to 10 people outside the project to use Code-Ithax on their own code (build plan,
Phase 7). This page is for the maintainer. It has what to send them, what to ask, and how their answers become
a fix list. Sending it is the owner's step: no agent writes to anyone.

## Who to ask

Look for different needs, not for many people:

- one person new to a codebase, and one who has known theirs for years,
- a Python, a TypeScript or JavaScript, and a C++ project, at least one over 100,000 lines,
- Windows with WSL, macOS and Linux,
- someone who works with a coding agent, and someone who works in notebooks,
- someone who uses a screen reader ([its own script](screen-reader.md)), and someone whose code is on another
  machine ([its own check](remote.md#check-a-machine)).

## Before you send it

- [ ] They can install it. Until the package is on PyPI they need git 2.42, Node and pnpm for a build from a
      clone; a wheel attached to a GitHub release needs only uv ([First run](first-run.md#1-install)). `codeithax doctor` tells them
      whether it worked.
- [ ] You followed the [tutorial](tutorial.md) on the version you send.
- [ ] You know who answers questions, and how soon.

## The message

```text
Hi,

would you try Code-Ithax on your own code for an hour? It maps a codebase: what calls what, which
tests reach which code, and what a change affects. I want to know where it fails you.

- It runs on your computer. It has no telemetry, and your code goes to no server of ours. Code goes to a
  language model only if you set one up and ask it for something.
- It writes its data to ~/.codeithax, and to your project only when you share notes, views, words or
  rules through git. To remove it: uv tool uninstall code-ithax (or codeithax, if you installed before the rename), then delete ~/.codeithax.
- It is an early version. Expect wrong or missing links between functions, and tell me about them.

Install: https://gravelaw.github.io/Code-Ithax/guides/first-run/
What to try, and the form: https://gravelaw.github.io/Code-Ithax/guides/beta/#what-to-try

Please send no code, paths or names from a private project. A made-up example that shows the same
problem is best.

Thank you!
```

## What to try

About an hour, on a project you know. Skip what does not fit.

1. **Install and open** (10 min). Follow [First run](first-run.md) until your project is open. Note the time from
   the first command to the first screen.
2. **Find something you know** (10 min). Open a function you know well. Are its callers right? Is one missing, or
   one too many?
3. **Find something you do not know** (10 min). Type a question in **Ask**, such as "how does login work". Did
   you get to the right code? Would your usual way have been faster?
4. **Before a change** (10 min). Pick a function you would like to change, and open **Impact**. Does it name
   what you would have checked? What does it miss?
5. **Tests** (10 min, only if you trust the project's code: this runs it). Find the tests and run them. Were all
   found?
6. **Your own tool** (10 min). Try the VS Code extension, JupyterLab, or your coding agent
   ([First run, step 6](first-run.md#6-editors-notebooks-and-agents)).

Then use it for a week when you think of it, and note when you did **not** think of it.

## The form

Paste it into a [new issue](https://github.com/Gravelaw/Code-Ithax/issues/new), or send it to the person who
asked you. Issues are public.

```text
Version (codeithax --version), and what codeithax doctor prints without its folders:
System (Windows with WSL, macOS, Linux):
Project: main language, about how many files and lines:
What codeithax index prints for it (counts only):

1. Minutes from the first command to the first screen, and what held you up:
2. Callers of a function you know: all right / missing / too many. What kind of call was it?
3. The question you asked, in general words. Found: yes / partly / no
4. Impact: what did it miss?
5. Tests: how many you have, how many it found:
6. What you tried, and whether it worked:

The best thing:
What stopped you, or would stop you:
Would you keep it installed? yes / no, because
```

## From answers to a fix list

Read each answer within two days, and sort what is in it:

| Kind | Example | What happens |
| --- | --- | --- |
| Blocks | Does not install, crashes, loses a note, runs code without being asked, a wrong result shown as certain | Fixed before 1.0. Top of the work queue, with a test that fails first |
| Wrong | A caller is missing, a test is not found | A made-up example that shows it, then the work queue |
| Slow | A step takes over a second on their project | Measured with `scripts/bench_index.py`, then the work queue |
| Unclear | They looked for it in another place | Counted. Two people in the same place make it a task |
| Wish | A new language or test framework | Goes to the later items. It needs a change of the spec first |

Put a person's words into the repository only when they posted them in public. Leave out names and projects.

The beta is done when at least 5 people have sent the form, no "blocks" item is open, and at least 3 of them
would keep it installed. The last number is a proposal: the owner decides what is good enough.
