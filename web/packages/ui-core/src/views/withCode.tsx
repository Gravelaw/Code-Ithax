import type { ReactNode } from "react";

/** Inline code in a docstring (reST ``x`` and `x`, Markdown `x`, with or without a role such as
 * :func:`x`) shown as code, so a reader sees the name and not the quoting marks. */
export function withCode(text: string): ReactNode[] {
  const out: ReactNode[] = [];
  let at = 0;
  for (const m of text.matchAll(/(?<!`)(?:(?::[\w.-]+)+:)?(``?)([^`\n]+?)\1(?!`)/g)) {
    if (m.index > at) out.push(text.slice(at, m.index));
    out.push(<code key={m.index}>{m[2]}</code>);
    at = m.index + m[0].length;
  }
  if (at < text.length) out.push(text.slice(at));
  return out;
}
