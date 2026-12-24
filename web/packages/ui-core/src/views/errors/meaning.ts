/** One line on what a common Python exception means, for an error pasted with no message of its own or
 * read by someone new to the language. Built in, so it needs no model. */
const MEANING: Record<string, string> = {
  AssertionError: "An assert statement found its condition false.",
  AttributeError: "The code asked a value for an attribute or method it does not have.",
  FileNotFoundError: "The code opened a file or folder that does not exist.",
  ImportError: "A name could not be imported from a file or package.",
  IndentationError: "The lines are not indented the way Python expects.",
  IndexError: "A list or other sequence was read at a position past its end.",
  KeyError: "A dictionary was read with a key it does not hold.",
  ModuleNotFoundError: "Python could not find a file or package the code imports.",
  NameError: "The code used a name that is not defined at that point.",
  RecursionError: "A function called itself too many times without stopping.",
  StopIteration: "next() was called on an iterator that had nothing left.",
  SyntaxError: "Python could not read the code: it is not valid Python.",
  TypeError: "A value of the wrong type was used, or a function got the wrong arguments.",
  UnboundLocalError: "A local variable was read before anything was assigned to it.",
  ValueError: "A value had the right type but a value the code cannot use.",
  ZeroDivisionError: "A number was divided by zero.",
};

/** The meaning of ``errorType`` (its last dotted part, so "builtins.KeyError" works), or undefined. */
export function errorMeaning(
  errorType: string | null | undefined,
  lang: string | null | undefined,
): string | undefined {
  if (!errorType || (lang && lang !== "python")) return undefined;
  return MEANING[errorType.split(".").pop() ?? errorType];
}
