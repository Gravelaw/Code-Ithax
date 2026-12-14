import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { Markdown, parseBlocks, safeHref } from "./markdown.tsx";

const html = (text: string) => renderToStaticMarkup(<Markdown text={text} />);

describe("a note's Markdown", () => {
  it("renders paragraphs, headings, lists, quotes and fenced code (tutorial run: shown raw)", () => {
    const text = [
      "## Why",
      "Totals are **rounded** once, at the *end*.",
      "Second line.",
      "",
      "- keep `round()` here",
      "- see [the spec](https://example.com/spec)",
      "  and the tests",
      "1. first",
      "2) second",
      "> quoted",
      "```py",
      "x = 1  # **not bold**",
      "```",
    ].join("\n");
    expect(html(text)).toBe(
      '<div class="cx-md">' +
        '<p class="cx-md-h"><strong>Why</strong></p>' +
        "<p>Totals are <strong>rounded</strong> once, at the <em>end</em>.<br/>Second line.</p>" +
        "<ul><li>keep <code>round()</code> here</li>" +
        '<li>see <a href="https://example.com/spec" target="_blank" rel="noreferrer noopener">the spec</a><br/>and the tests</li></ul>' +
        "<ol><li>first</li><li>second</li></ol>" +
        "<blockquote>quoted</blockquote>" +
        '<pre class="cx-mono cx-md-code"><code>x = 1  # **not bold**</code></pre>' +
        "</div>",
    );
  });

  it("never makes markup from a note: tags are text, and only web and mail links open", () => {
    const out = html('<img src=x onerror="alert(1)"> [run](javascript:alert(1)) [mail](mailto:a@b.c)');
    expect(out).not.toContain("<img");
    expect(out).toContain("&lt;img");
    expect(out).toContain("[run](javascript:alert(1))");
    expect(out).toContain('<a href="mailto:a@b.c"');
    expect(safeHref("JavaScript:alert(1)")).toBeUndefined();
    expect(safeHref("data:text/html,x")).toBeUndefined();
    expect(safeHref("HTTPS://example.com")).toBe("HTTPS://example.com");
  });

  it("keeps snake_case names and lone stars as written, and an unclosed fence as code to the end", () => {
    expect(html("call my_long_name and 2 * 3 * 4")).toBe(
      '<div class="cx-md"><p>call my_long_name and 2 * 3 * 4</p></div>',
    );
    expect(parseBlocks("```\na\nb")).toEqual([{ kind: "code", lines: ["a", "b"] }]);
    expect(parseBlocks("\n\none\n\n\ntwo\n")).toEqual([
      { kind: "p", lines: ["one"] },
      { kind: "p", lines: ["two"] },
    ]);
  });
});
