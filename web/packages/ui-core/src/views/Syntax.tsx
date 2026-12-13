import type { ReactNode } from "react";
import "./syntax.css";
import type { Tok } from "./syntax.ts";

const CLASS = { kw: "cx-syn-kw", str: "cx-syn-str", com: "cx-syn-com" } as const;

/** One line's tokens as text; `plain` renders the uncoloured runs (e.g. as clickable names). */
export function SyntaxText({
  toks,
  plain,
}: {
  toks: Tok[] | undefined;
  plain?: (text: string, key: number) => ReactNode;
}) {
  return (
    <>
      {(toks ?? []).map((tok, i) =>
        tok.k ? (
          // biome-ignore lint/suspicious/noArrayIndexKey: tokens of one line never move
          <span key={i} className={CLASS[tok.k]}>
            {tok.t}
          </span>
        ) : plain ? (
          plain(tok.t, i)
        ) : (
          tok.t
        ),
      )}
    </>
  );
}
