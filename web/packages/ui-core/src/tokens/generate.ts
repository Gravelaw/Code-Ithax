// Turns design/system/tokens.json into CSS variables and a typed TS module.
// The JSON is the source of truth (design/system/README.md); never edit the generated files.

type Themed = { paper: string; ink: string };
type Token<V> = { name: string; value: V; usage?: string };
type TypeStyle = { name: string; fontSize: string; lineHeight: string; fontWeight: number; letterSpacing?: string };

export type Tokens = {
  version: number;
  color: { tokens: Token<Themed>[] };
  type: { families: Record<string, string>; groups: { family: string; styles: TypeStyle[] }[] };
  spacing: { tokens: Token<string>[] };
  radius: { tokens: Token<string>[] };
  shadow: { tokens: Token<Themed>[] };
  layout: { tokens: Token<string>[] };
  duration: { tokens: Token<string>[] };
  easing: { tokens: Token<string>[] };
  graph?: { tokens: Token<Record<string, string | number>>[] };
};

const decl = (name: string, value: string) => `  --${name}: ${value};`;

function themed(t: Tokens, theme: keyof Themed): string[] {
  return [...t.color.tokens, ...t.shadow.tokens].map((x) => decl(x.name, x.value[theme]));
}

export function toCss(t: Tokens): string {
  const plain = [t.spacing, t.radius, t.layout, t.duration, t.easing]
    .flatMap((g) => g.tokens)
    .map((x) => decl(x.name, x.value));
  const fonts = Object.entries(t.type.families).map(([k, v]) => decl(`font-${k}`, v));
  const type = t.type.groups.flatMap((g) =>
    g.styles.flatMap((s) => [
      decl(`type-${s.name}-family`, `var(--font-${g.family})`),
      decl(`type-${s.name}-size`, s.fontSize),
      decl(`type-${s.name}-line`, s.lineHeight),
      decl(`type-${s.name}-weight`, String(s.fontWeight)),
      ...(s.letterSpacing ? [decl(`type-${s.name}-tracking`, s.letterSpacing)] : []),
    ]),
  );
  const ink = themed(t, "ink");
  return [
    `/* Generated from design/system/tokens.json (version ${t.version}). Do not edit. */`,
    ":root {",
    ...plain,
    ...fonts,
    ...type,
    "}",
    ':root, [data-theme="paper"] {',
    "  color-scheme: light;",
    ...themed(t, "paper"),
    "}",
    '[data-theme="ink"] {',
    "  color-scheme: dark;",
    ...ink,
    "}",
    "@media (prefers-color-scheme: dark) {",
    '  :root:not([data-theme="paper"]) {',
    "    color-scheme: dark;",
    ...ink.map((l) => `  ${l}`),
    "  }",
    "}",
    "",
  ].join("\n");
}

export function toTs(t: Tokens): string {
  const colours = t.color.tokens.map((x) => x.name);
  const edges = Object.fromEntries((t.graph?.tokens ?? []).map((x) => [x.name, x.value]));
  return [
    `// Generated from design/system/tokens.json (version ${t.version}). Do not edit.`,
    `export const colorTokens = ${JSON.stringify(colours)} as const;`,
    "export type ColorToken = (typeof colorTokens)[number];",
    `export const graphTokens = ${JSON.stringify(edges, null, 2)} as const;`,
    "",
  ].join("\n");
}
