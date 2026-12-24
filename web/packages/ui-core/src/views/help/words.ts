/** A word the app shows, and what it means to someone who has not met it. */
export type Word = readonly [word: string, means: string];
export type ScreenWords = {
  /** What the screen is for, in a sentence. The navigation shows it on hover and focus. */
  what: string;
  /** The words on the screen a newcomer stops at. */
  words: readonly Word[];
};

const SYMBOL: Word = ["Symbol", "Anything in the code that has a name: a function, a class, a method or a variable."];
const FILES: Word = ["Files", "Every folder and file of the project. Click a file to read its code."];

/** Each screen's help, by its title, in the order the navigation lists them. One text for the hover, the ?
 * beside a screen's title and Help's list, so that they never say different things. */
export const HELP: Readonly<Record<string, ScreenWords>> = {
  Explorer: {
    what: "Find a function or class, read its code, and see what uses it.",
    words: [
      SYMBOL,
      ["Called by", "The functions that use this one. Look here to see why it exists."],
      ["Calls", "The functions this one uses to do its work."],
      ["Reads", "The constants and variables this code looks at."],
      ["Covered by", "The tests linked to this code: one was seen running it, or its calls or its name lead here."],
      ["Relations", "Every link between this symbol and the rest of the code, in one list."],
      ["High, medium, low", "How sure the app is that a link is right. High was confirmed; low is a guess by name."],
      ["Jedi", "The tool that worked out where a Python name leads. It is named so you know who said so."],
      ["Disputed", "A call that a closer check could not confirm. Hidden until you ask for it in Filters."],
    ],
  },
  "Find code": {
    what: "Describe what you are looking for in plain words, and get a list of the code to read, in order.",
    words: [
      ["Places to read", "The code that matches your words best, and what joins it. It can miss some."],
      ["This project's words", "Names the code uses for its own ideas, with what they mean here."],
      [
        "Written explanation",
        "This screen does not write one. A coding agent connected to Code-Ithax, such as Claude Code, can: it uses the same search.",
      ],
    ],
  },
  Overview: {
    what: "See the whole project as a map, and which folders use which.",
    words: [
      ["Dependency", "One part of the code using another. The arrow points at the part that is used."],
      ["Clusters", "Files that use each other a lot, grouped together whatever folder they are in."],
      ["Start here", "A good order to read the files in, taken from the README or from where the program starts."],
    ],
  },
  Flows: {
    what: "Read the program from where it starts, one function at a time, in the order its calls are written.",
    words: [
      ["Entry point", "A place where the code starts running: a program, a command, a web address or a test."],
      ["Main", "What runs when you start the program."],
      ["HTTP route", "A web address the program answers."],
      [
        "Step",
        "One function on the way. Next goes to the one it calls, or back to the caller when it makes no more calls.",
      ],
      ["Calls deep", "How many calls to follow, one inside the other, before the list stops."],
    ],
  },
  Tests: {
    what: "Run the tests, and see which code each one checks.",
    words: [
      [
        "Covers",
        "The code this test is linked to: seen running when coverage was measured, or worked out from its calls or its name.",
      ],
      ["Functions without a test", "Code that no test is linked to, under More views."],
      ["Flaky", "A test that passes on some runs and fails on others, with the same code."],
    ],
  },
  Impact: {
    what: "Before you change something, see what else could break and which tests to run.",
    words: [
      ["Callers", "Code that uses what you want to change, directly or through other functions."],
      ["Diff", "The lines a change adds and removes, as git shows them."],
    ],
  },
  Changes: {
    what: "See what you changed since the last commit, function by function.",
    words: [
      ["Commit", "A saved version of the project in git."],
      ["What calls what", "Calls and uses that your edits added or removed."],
    ],
  },
  Errors: {
    what: "Paste an error message, and see the path through the code that led to it.",
    words: [
      ["Stack trace", "The lines Python and other languages print when a program crashes: who called whom."],
      ["Suspects", "The functions most likely at fault, each with the reason."],
    ],
  },
  Notes: {
    what: "Write down what you learn. A note stays with its code when the code moves.",
    words: [
      ["Open, resolved", "An open note still matters. Resolve it when it is dealt with; nothing is lost."],
      ["Needs review", "The code changed so much that the app cannot tell where the note belongs."],
    ],
  },
  Bookmarks: { what: "The functions and classes you marked, to find them again.", words: [] },
  "Project stats": {
    what: "The project in numbers: its size, its tests and the parts that may need care.",
    words: [
      ["Hotspots", "Code that is both long and changed often. Problems tend to start there."],
      ["Unused functions", "Functions that nothing in the project seems to call."],
    ],
  },
  Summaries: { what: "Short descriptions of the project's folders, for people and for its README.", words: [] },
  "Index status": {
    what: "What the app has read of your project, and any file it could not read.",
    words: [["Index", "The app's own list of your code: every name, and what uses what. Your files are not changed."]],
  },
  Jobs: {
    what: "Work that runs in the background, such as reading the code or running tests.",
    words: [["Job", "One piece of that work. You can stop it, or try it again if it failed."]],
  },
  Workspaces: {
    what: "The projects that are open in the app.",
    words: [
      ["Workspace", "One project folder, with its notes and test results."],
      ["Trust", "Your permission to run a project's code. Reading code never needs it; running tests does."],
    ],
  },
  Settings: { what: "How the app looks, and what it reads in this project.", words: [] },
};
/** Said once in Help, since most screens have it. */
export const COMMON: readonly Word[] = [FILES];
