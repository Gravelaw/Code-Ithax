import { describe, expect, it } from "vitest";
import { highlight, langOf, type Tok } from "./syntax.ts";

const kinds = (toks: Tok[] | undefined) => (toks ?? []).filter((t) => t.k).map((t) => `${t.k}:${t.t}`);

describe("syntax colour", () => {
  it("knows the language by the file's extension", () => {
    expect(langOf("app/a.py")).toBe("py");
    expect(langOf("web/x.TSX")).toBe("js");
    expect(langOf("src/m.mjs")).toBe("js");
    expect(langOf("lib/v.hpp")).toBe("cpp");
    expect(langOf("README.md")).toBeUndefined();
    expect(langOf(undefined)).toBeUndefined();
  });

  it("colours Python keywords, strings and comments, and keeps the text whole", () => {
    const line = `def area(self, s="x # y"):  # the area`;
    const [toks] = highlight([line], "py");
    expect(kinds(toks)).toEqual(["kw:def", 'str:"x # y"', "com:# the area"]);
    expect((toks ?? []).map((t) => t.t).join("")).toBe(line);
  });

  it("carries a triple-quoted string over lines", () => {
    const out = highlight(['x = """one', "two return", 'three""" if y'], "py");
    expect(kinds(out[1])).toEqual(["str:two return"]);
    expect(kinds(out[2])).toEqual(['str:three"""', "kw:if"]);
  });

  it("carries a block comment and a template string over lines in JS and C++", () => {
    const js = highlight(["const a = `x", "$" + "{b} if`; /* c", "d */ return 1"], "js");
    expect(kinds(js[0])).toEqual(["kw:const", "str:`x"]);
    expect(kinds(js[1])).toEqual(["str:$" + "{b} if`", "com:/* c"]);
    expect(kinds(js[2])).toEqual(["com:d */", "kw:return"]);
    const cpp = highlight(["#include <vector>", "int f() { return 0; } // done"], "cpp");
    expect(kinds(cpp[0])).toEqual(["kw:#include"]);
    expect(kinds(cpp[1])).toEqual(["kw:int", "kw:return", "com:// done"]);
  });

  it("does not take a member or part of a name for a keyword", () => {
    const [toks] = highlight(["x.type = for_each(classes, 0x1f)"], "js");
    expect(kinds(toks)).toEqual([]);
  });

  it("leaves a file of another language plain", () => {
    expect(highlight(["def x"], undefined)).toEqual([[{ t: "def x" }]]);
  });
});
