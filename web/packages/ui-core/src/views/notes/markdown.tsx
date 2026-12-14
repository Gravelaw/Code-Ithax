import type { ReactNode } from "react";

/** Note bodies are Markdown (NOTE-01). This reads the part of it people write in a note, as React elements,
 * never as HTML, so nothing in a note can run or inject markup: paragraphs (line breaks kept), headings,
 * bulleted and numbered lists, quotes, fenced code, and inline `code`, **bold**, *emphasis* and
 * [links](https://…). A link opens only an http, https or mailto address; any other is shown as its text.
 * Anything else stays as written. */
export function Markdown({ text, className }: { text: string; className?: string }) {
  return <div className={["cx-md", className].filter(Boolean).join(" ")}>{blocks(text)}</div>;
}

type Block =
  | { kind: "p" | "quote"; lines: string[] }
  | { kind: "h"; text: string }
  | { kind: "code"; lines: string[] }
  | { kind: "ul" | "ol"; items: string[] };

const FENCE = /^\s{0,3}(```|~~~)/;
const HEADING = /^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$/;
const BULLET = /^\s{0,3}[-*+]\s+(.*)$/;
const NUMBER = /^\s{0,3}\d{1,9}[.)]\s+(.*)$/;
const QUOTE = /^\s{0,3}>\s?(.*)$/;

/** The text's blocks, line by line. */
export function parseBlocks(text: string): Block[] {
  const out: Block[] = [];
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  let i = 0;
  const last = () => out.at(-1);
  while (i < lines.length) {
    const line = lines[i] ?? "";
    const fence = FENCE.exec(line);
    if (fence) {
      const body: string[] = [];
      i++;
      while (i < lines.length && !(lines[i] ?? "").trimStart().startsWith(fence[1] ?? "```"))
        body.push(lines[i++] ?? "");
      i++; // the closing fence, or the end of an unclosed block
      out.push({ kind: "code", lines: body });
      continue;
    }
    i++;
    const heading = HEADING.exec(line);
    const bullet = BULLET.exec(line);
    const number = NUMBER.exec(line);
    const quote = QUOTE.exec(line);
    const prev = last();
    if (line.trim() === "") out.push({ kind: "p", lines: [] });
    else if (heading) out.push({ kind: "h", text: heading[1] ?? "" });
    else if (bullet || number) {
      const kind = bullet ? "ul" : "ol";
      const item = (bullet ?? number)?.[1] ?? "";
      if (prev?.kind === kind) prev.items.push(item);
      else out.push({ kind, items: [item] });
    } else if (quote) {
      if (prev?.kind === "quote") prev.lines.push(quote[1] ?? "");
      else out.push({ kind: "quote", lines: [quote[1] ?? ""] });
    } else if ((prev?.kind === "ul" || prev?.kind === "ol") && /^\s+\S/.test(line)) {
      // An indented line goes on with the list item above it.
      prev.items[prev.items.length - 1] += `\n${line.trim()}`;
    } else if (prev?.kind === "p" && prev.lines.length > 0) prev.lines.push(line);
    else out.push({ kind: "p", lines: [line] });
  }
  return out.filter((b) => b.kind !== "p" || b.lines.length > 0);
}

function blocks(text: string): ReactNode[] {
  // Blocks, items and lines have no identity beyond their place: each gets the next number as its key.
  let n = 0;
  const key = () => n++;
  return parseBlocks(text).map((b) => {
    switch (b.kind) {
      case "code":
        return (
          <pre key={key()} className="cx-mono cx-md-code">
            <code>{b.lines.join("\n")}</code>
          </pre>
        );
      case "h":
        return (
          <p key={key()} className="cx-md-h">
            <strong>{inline(b.text)}</strong>
          </p>
        );
      case "ul":
      case "ol": {
        const List = b.kind;
        return (
          <List key={key()}>
            {b.items.map((item) => (
              <li key={key()}>{lines(item)}</li>
            ))}
          </List>
        );
      }
      case "quote":
        return <blockquote key={key()}>{lines(b.lines.join("\n"))}</blockquote>;
      default:
        return <p key={key()}>{lines(b.lines.join("\n"))}</p>;
    }
  });
}

/** Inline text with its line breaks kept; a break's key is the offset of the line it starts. */
function lines(text: string): ReactNode[] {
  const out: ReactNode[] = [];
  let at = 0;
  for (const line of text.split("\n")) {
    if (at > 0) out.push(<br key={`br${at}`} />);
    out.push(...inline(line, 0, `${at}:`));
    at += line.length + 1;
  }
  return out;
}

const INLINE =
  /(`+)(.+?)\1(?!`)|\*\*(?=\S)(.+?)\*\*|__(?=\S)(.+?)__|\*(?=[^\s*])(.+?)\*|(?<![\w])_(?=[^\s_])(.+?)_(?![\w])|\[([^\]\n]+)\]\(([^)\s]+)\)/g;

/** Links that may open: the web and mail. */
export function safeHref(url: string): string | undefined {
  return /^(https?:\/\/|mailto:)/i.test(url) ? url : undefined;
}

function inline(text: string, depth = 0, prefix = ""): ReactNode[] {
  const out: ReactNode[] = [];
  let at = 0;
  for (const m of text.matchAll(INLINE)) {
    const start = m.index ?? 0;
    if (start > at) out.push(text.slice(at, start));
    const [whole, , code, bold, bold2, em, em2, label, url] = m;
    const k = `${prefix}${depth}:${start}`;
    const inner = (s: string) => (depth < 3 ? inline(s, depth + 1, k) : [s]);
    if (code !== undefined) out.push(<code key={k}>{code.trim() || code}</code>);
    else if (bold !== undefined || bold2 !== undefined) out.push(<strong key={k}>{inner(bold ?? bold2 ?? "")}</strong>);
    else if (em !== undefined || em2 !== undefined) out.push(<em key={k}>{inner(em ?? em2 ?? "")}</em>);
    else if (label !== undefined && url !== undefined) {
      const href = safeHref(url);
      out.push(
        href ? (
          <a key={k} href={href} target="_blank" rel="noreferrer noopener">
            {inner(label)}
          </a>
        ) : (
          whole
        ),
      );
    }
    at = start + whole.length;
  }
  if (at < text.length) out.push(text.slice(at));
  return out;
}
