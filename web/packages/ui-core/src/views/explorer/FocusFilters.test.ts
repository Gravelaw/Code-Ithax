import { describe, expect, it } from "vitest";
import {
  ALL_KINDS,
  ALL_SYMBOLS,
  disputedParam,
  INDEX_SYMBOL_KINDS,
  isNarrowed,
  kindsParam,
  langsParam,
  listNarrowed,
  NO_FILTERS,
  narrowedCount,
  passes,
  referenceKindsParam,
  showsSymbol,
  symbolKindsParam,
  testStatesParam,
} from "./FocusFilters.tsx";

describe("focus filter kinds", () => {
  it("sends nothing when every kind is picked, and the server kinds each pick stands for", () => {
    expect(kindsParam(ALL_KINDS)).toBeUndefined();
    expect(kindsParam(["inherits"])).toBe("inherits,overrides");
  });

  it("never sends covers, which the unfiltered walk leaves out, so a filter only ever narrows", () => {
    expect(kindsParam(["calls", "tests"])).toBe("calls,tests");
    const allButImports = kindsParam(ALL_KINDS.filter((k) => k !== "imports"))?.split(",") ?? [];
    expect(allButImports).not.toContain("covers");
    expect(allButImports).not.toContain("contains");
  });

  it("asks References for coverage too, since a use can be a covering test", () => {
    expect(referenceKindsParam(ALL_KINDS)).toBeUndefined();
    expect(referenceKindsParam(["tests"])).toBe("tests,covers");
  });

  it("compares filters by value, so re-checking every kind is no filter", () => {
    expect(isNarrowed({ ...NO_FILTERS, kinds: [...ALL_KINDS] })).toBe(false);
    expect(isNarrowed(NO_FILTERS)).toBe(false);
    expect(isNarrowed({ ...NO_FILTERS, minConfidence: "medium" })).toBe(true);
  });

  it("lets through uses at the floor or above, of picked kinds, and kinds no filter names", () => {
    const f = { ...NO_FILTERS, kinds: ["calls", "tests"], minConfidence: "medium" as const };
    expect(passes(f, "calls", "high")).toBe(true);
    expect(passes(f, "calls", "low")).toBe(false);
    expect(passes(f, "covers", "medium")).toBe(true);
    expect(passes(f, "reads", "high")).toBe(false);
    expect(passes(f, "contains", "high")).toBe(true);
  });

  it("shows a symbol by kind group and by the language in its id; kinds in no group always show", () => {
    const f = { ...NO_FILTERS, symbols: ["class"], hideLangs: ["js"] };
    expect(showsSymbol(f, "struct", "py:a.py:Point")).toBe(true);
    expect(showsSymbol(f, "function", "py:a.py:run")).toBe(false);
    expect(showsSymbol(f, "class", "js:a.js:Point")).toBe(false);
    expect(showsSymbol(f, "module", "py:a.py")).toBe(true);
    expect(isNarrowed({ ...NO_FILTERS, symbols: [...ALL_SYMBOLS] })).toBe(false);
    expect(isNarrowed({ ...NO_FILTERS, hideLangs: ["js"] })).toBe(true);
    // Only Edges and Confidence narrow the inspector lists, so only they may explain an empty list.
    expect(listNarrowed({ ...NO_FILTERS, hideLangs: ["js"], symbols: ["class"] })).toBe(false);
    expect(listNarrowed({ ...NO_FILTERS, minConfidence: "high" })).toBe(true);
  });
});

describe("reference symbol and language params", () => {
  it("sends nothing with no narrowing, and otherwise every index kind but the dropped groups'", () => {
    expect(symbolKindsParam(ALL_SYMBOLS)).toBeUndefined();
    const sent = symbolKindsParam(ALL_SYMBOLS.filter((k) => k !== "class"))?.split(",") ?? [];
    for (const k of ["class", "struct", "interface", "enum", "type_alias"]) expect(sent).not.toContain(k);
    // Kinds in no group (module, namespace, block, cell, import) always show.
    for (const k of ["module", "namespace", "block", "cell", "import", "function"]) expect(sent).toContain(k);
    expect(sent.length).toBe(INDEX_SYMBOL_KINDS.length - 5);
  });
  it("sends the languages left when one is hidden", () => {
    expect(langsParam(["py", "ts"], [])).toBeUndefined();
    expect(langsParam(["cpp", "py", "ts"], ["py"])).toBe("cpp,ts");
    expect(langsParam(["py"], ["py"])).toBe("");
  });
});

describe("disputed calls", () => {
  it("asks for them only when the toggle is on and low confidence is shown, and is not a filter", () => {
    expect(disputedParam(NO_FILTERS)).toEqual({});
    expect(disputedParam({ ...NO_FILTERS, disputed: true })).toEqual({ include_disputed: true });
    expect(disputedParam({ ...NO_FILTERS, disputed: true, minConfidence: "medium" })).toEqual({});
    expect(isNarrowed({ ...NO_FILTERS, disputed: true })).toBe(false);
  });
});

describe("Tests filter", () => {
  const f = { ...NO_FILTERS, tests: ["failing" as const], status: { "py:a.py:f": "failing", "py:a.py:g": "passing" } };
  it("keeps symbols whose tests are in a picked state, and counts as narrowing", () => {
    expect(showsSymbol(f, "function", "py:a.py:f")).toBe(true);
    expect(showsSymbol(f, "function", "py:a.py:g")).toBe(false);
    // A symbol the status does not list is untested.
    expect(showsSymbol(f, "function", "py:a.py:h")).toBe(false);
    expect(showsSymbol({ ...f, tests: ["untested"] }, "function", "py:a.py:h")).toBe(true);
    expect(isNarrowed(f)).toBe(true);
    expect(isNarrowed({ ...NO_FILTERS, status: f.status })).toBe(false);
  });
  it("sends the picked states to /references, and nothing when all are picked", () => {
    expect(testStatesParam(f.tests)).toBe("failing");
    expect(testStatesParam(["passing", "untested"])).toBe("passing,untested");
    expect(testStatesParam(NO_FILTERS.tests)).toBeUndefined();
  });
  it("hides nothing until the states load", () => {
    const { status: _, ...loading } = f;
    expect(showsSymbol(loading, "function", "py:a.py:g")).toBe(true);
  });
});

describe("narrowed count", () => {
  it("counts each filter that narrows, alone and together, and never the disputed toggle", () => {
    const each = [
      { ...NO_FILTERS, kinds: ["calls"] },
      { ...NO_FILTERS, minConfidence: "medium" as const },
      { ...NO_FILTERS, symbols: ALL_SYMBOLS.slice(1) },
      { ...NO_FILTERS, hideLangs: ["ts"] },
      { ...NO_FILTERS, tests: NO_FILTERS.tests.slice(1) },
    ];
    for (const f of each) {
      expect(narrowedCount(f)).toBe(1);
      expect(isNarrowed(f)).toBe(true);
    }
    const all = {
      ...NO_FILTERS,
      kinds: ["calls"],
      minConfidence: "high" as const,
      symbols: ALL_SYMBOLS.slice(1),
      hideLangs: ["ts"],
      tests: NO_FILTERS.tests.slice(1),
    };
    expect(narrowedCount(all)).toBe(5);
    expect(narrowedCount(NO_FILTERS)).toBe(0);
    expect(narrowedCount({ ...NO_FILTERS, disputed: true })).toBe(0);
    expect(isNarrowed({ ...NO_FILTERS, disputed: true })).toBe(false);
  });
});
