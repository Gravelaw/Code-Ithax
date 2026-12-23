import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { KIND_TAG } from "../../model.ts";
import { KIND_MEANS, KindTag } from "./KindTag.tsx";

describe("the short kind before a name", () => {
  it("says its full word", () => {
    expect(renderToStaticMarkup(createElement(KindTag, { kind: "module" }))).toBe(
      '<abbr class="cx-kind-tag" title="module: a whole file of code">mod</abbr>',
    );
  });

  it("shows a kind it does not know as it is, and explains every one that is shortened", () => {
    expect(renderToStaticMarkup(createElement(KindTag, { kind: "gadget", className: "cx-tag" }))).toBe(
      '<abbr class="cx-tag">gadget</abbr>',
    );
    expect(Object.keys(KIND_TAG).filter((k) => !KIND_MEANS[k])).toEqual([]);
  });
});
