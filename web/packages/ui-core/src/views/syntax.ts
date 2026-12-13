/** Syntax colour for code (design/system CodeBlock): keywords in the accent, strings and comments faint,
 * nothing else. A small scanner of our own, line by line, that carries an open block comment, a Python
 * triple-quoted string or a JS template string over to the next line. It does not parse; to keep a
 * misread from colouring (and unlinking) the rest of a file, a JS regex literal is skipped and a quote
 * with no closing quote on its line is read as a plain character. */

export type Lang = "py" | "js" | "cpp";
export type TokKind = "kw" | "str" | "com";
export type Tok = { k?: TokKind; t: string };

const PY = new Set(
  (
    "False None True and as assert async await break class continue def del elif else except finally for " +
    "from global if import in is lambda nonlocal not or pass raise return try while with yield"
  ).split(" "),
);
// Reserved words only: contextual ones (type, of, from, as, async, …) are often plain names, and a
// coloured word is not a link in the inspector's code.
const JS = new Set(
  (
    "await break case catch class const continue debugger default delete do else enum export extends false " +
    "finally for function if import in instanceof let new null return super switch this throw true try " +
    "typeof var void while with yield"
  ).split(" "),
);
const CPP = new Set(
  (
    "alignas alignof auto bool break case catch char class const consteval constexpr constinit const_cast " +
    "continue co_await co_return co_yield decltype default delete do double dynamic_cast else enum explicit " +
    "export extern false float for friend goto if inline int long mutable namespace new noexcept nullptr " +
    "operator override private protected public register reinterpret_cast return short signed sizeof static " +
    "static_assert static_cast struct switch template this thread_local throw true try typedef typeid " +
    "typename union unsigned using virtual void volatile while"
  ).split(" "),
);
const KEYWORDS: Record<Lang, Set<string>> = { py: PY, js: JS, cpp: CPP };

const EXT: Record<string, Lang> = {
  py: "py",
  pyi: "py",
  js: "js",
  mjs: "js",
  cjs: "js",
  jsx: "js",
  ts: "js",
  mts: "js",
  cts: "js",
  tsx: "js",
  c: "cpp",
  h: "cpp",
  cc: "cpp",
  cpp: "cpp",
  cxx: "cpp",
  hh: "cpp",
  hpp: "cpp",
  hxx: "cpp",
  ipp: "cpp",
  inl: "cpp",
};

/** The language to colour a file as, by its extension; undefined for anything else (shown plain). */
export function langOf(path: string | undefined): Lang | undefined {
  const m = /\.([A-Za-z0-9]+)$/.exec(path ?? "");
  return m ? EXT[(m[1] ?? "").toLowerCase()] : undefined;
}

/** What is still open at the end of a line: the text that closes it and how to colour what comes before. */
type Open = { end: string; k: TokKind } | undefined;

const WORD = /[A-Za-z_$][\w$]*/y;

function lineTokens(text: string, lang: Lang, open: Open): { toks: Tok[]; open: Open } {
  const toks: Tok[] = [];
  const push = (t: string, k?: TokKind) => {
    if (!t) return;
    const last = toks.at(-1);
    if (last && last.k === k) last.t += t;
    else toks.push(k ? { k, t } : { t });
  };
  let i = 0;
  if (open) {
    const at = text.indexOf(open.end);
    if (at < 0) return { toks: text ? [{ k: open.k, t: text }] : [], open };
    push(text.slice(0, at + open.end.length), open.k);
    i = at + open.end.length;
  }
  const kws = KEYWORDS[lang];
  if (lang === "cpp" && /^\s*#\s*\w+/.test(text.slice(i)) && i === 0) {
    const m = /^\s*#\s*\w+/.exec(text) as RegExpExecArray;
    push(m[0], "kw");
    i = m[0].length;
  }
  while (i < text.length) {
    const c = text[i] ?? "";
    const rest = text.slice(i);
    // Comments
    if ((lang === "py" && c === "#") || (lang !== "py" && rest.startsWith("//"))) {
      push(rest, "com");
      return { toks, open: undefined };
    }
    if (lang !== "py" && rest.startsWith("/*")) {
      const end = text.indexOf("*/", i + 2);
      if (end < 0) {
        push(rest, "com");
        return { toks, open: { end: "*/", k: "com" } };
      }
      push(text.slice(i, end + 2), "com");
      i = end + 2;
      continue;
    }
    // Strings
    if (lang === "py" && (rest.startsWith('"""') || rest.startsWith("'''"))) {
      const q = rest.slice(0, 3);
      const end = text.indexOf(q, i + 3);
      if (end < 0) {
        push(rest, "str");
        return { toks, open: { end: q, k: "str" } };
      }
      push(text.slice(i, end + 3), "str");
      i = end + 3;
      continue;
    }
    // A JS regex literal (/'/g, /`/): where a value may start, a slash runs to the next unescaped one.
    if (lang === "js" && c === "/" && /(^|[(,=:[!&|?{};]|return)\s*$/.test(text.slice(0, i))) {
      const m = /^\/(?:\\.|\[(?:\\.|[^\]\\])*\]|[^/\\[])+\/[a-z]*/.exec(rest);
      if (m) {
        push(m[0]);
        i += m[0].length;
        continue;
      }
    }
    if (c === '"' || c === "'" || (lang === "js" && c === "`")) {
      let j = i + 1;
      while (j < text.length && text[j] !== c) j += text[j] === "\\" ? 2 : 1;
      if (j >= text.length) {
        if (c === "`") {
          push(rest, "str");
          return { toks, open: { end: "`", k: "str" } };
        }
        // No closing quote on the line: an apostrophe in text (<p>Don't</p>), not a string.
        push(c);
        i += 1;
        continue;
      }
      push(text.slice(i, j + 1), "str");
      i = j + 1;
      continue;
    }
    WORD.lastIndex = i;
    const w = WORD.exec(text);
    if (w) {
      // A name after a dot is a member (obj.type, x.from), never a keyword.
      const member = text[i - 1] === ".";
      push(w[0], !member && kws.has(w[0]) ? "kw" : undefined);
      i += w[0].length;
      continue;
    }
    // Digits run with their letters (0x1F, 1e5) so their letters are not read as a word.
    const n = /\d[\w.]*/y;
    n.lastIndex = i;
    const d = n.exec(text);
    if (d) {
      push(d[0]);
      i += d[0].length;
      continue;
    }
    push(c);
    i += 1;
  }
  return { toks, open: undefined };
}

/** Each line's tokens, in order; plain text for a language we do not colour. */
export function highlight(lines: string[], lang: Lang | undefined): Tok[][] {
  if (!lang) return lines.map((t) => (t ? [{ t }] : []));
  let open: Open;
  return lines.map((text) => {
    const r = lineTokens(text, lang, open);
    open = r.open;
    return r.toks;
  });
}
