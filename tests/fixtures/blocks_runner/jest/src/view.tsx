/** @jsxRuntime classic */
/** @jsx h */
import { label } from "@/util";

type Node = { tag: string; children: unknown[] };

declare global {
  // eslint-disable-next-line @typescript-eslint/no-namespace
  namespace JSX {
    interface IntrinsicElements {
      [tag: string]: unknown;
    }
  }
}

function h(tag: string, _props: unknown, ...children: unknown[]): Node {
  return { tag, children };
}

export function Badge(props: { n: number }): Node {
  return <b>{label(props.n)}</b>;
}

export function title(n: number): string {
  document.title = label(n);
  return document.title;
}

export class Counter {
  private n = 0;
  bump(by: number): number {
    this.n += by;
    return this.n;
  }
}

export function boom(): never {
  throw new TypeError("no badge");
}

export function chatty(n: number): number {
  console.log("made", n);
  console.error("careful");
  return n;
}
