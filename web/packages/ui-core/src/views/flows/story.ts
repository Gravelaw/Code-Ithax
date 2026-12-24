import type { components } from "@codeithax/api-client";

export type Flow = components["schemas"]["FlowOut"];
export type FlowStep = Flow["steps"][number];
type Edge = Flow["edges"][number];

/** A step of a flow told as a story: a function, and how the reader came to it. */
export type Scene = {
  step: FlowStep;
  /** The scene that leads here and its line, by a call or by handing the function on (`passed`). None for the
   * first scene, and for a step no call in the answer leads to. */
  from?: { scene: number; line: number | null; passed: boolean };
  /** How many scenes lead here, one inside the other. */
  depth: number;
};

export type Story = {
  scenes: Scene[];
  /** The scenes each scene's code leads to, in the order of its lines, those told earlier included. The server
   * has the first line of each only. */
  leadsTo: { scene: number; line: number | null; passed: boolean }[][];
};

/** A flow in the order a person reads a program: into each call where it is written, to its end, and then back
 * to the line after it. A function is told once, where it is first reached; another caller names that scene. The
 * server lists the steps by how deep they are, which puts a function's calls far from it. */
export function storyOf(flow: Flow): Story {
  const steps = new Map(flow.steps.map((s) => [s.id, s]));
  const out = new Map<string, Edge[]>();
  for (const e of flow.edges) {
    const list = out.get(e.src);
    if (list) list.push(e);
    else out.set(e.src, [e]);
  }
  const line = (e: Edge) => e.line ?? Number.POSITIVE_INFINITY;
  for (const list of out.values()) list.sort((a, b) => (line(a) === line(b) ? 0 : line(a) - line(b))); // stable
  const scenes: Scene[] = [];
  const told = new Map<string, number>();
  const tell = (id: string, from?: Scene["from"]) => {
    // Not by recursion: a flow can be 2,000 calls long.
    const next: [string, Scene["from"]][] = [[id, from]];
    for (let at = next.pop(); at; at = next.pop()) {
      const step = steps.get(at[0]);
      if (!step || told.has(step.id)) continue;
      const scene = scenes.length;
      told.set(step.id, scene);
      scenes.push({ step, from: at[1], depth: at[1] ? (scenes[at[1].scene]?.depth ?? 0) + 1 : 0 });
      const calls = out.get(step.id) ?? [];
      for (const e of [...calls].reverse()) next.push([e.dst, { scene, line: e.line, passed: e.passed }]);
    }
  };
  tell(flow.entry.id);
  for (const s of flow.steps) tell(s.id);
  const leadsTo = scenes.map(({ step }) =>
    (out.get(step.id) ?? []).flatMap((e) => {
      const scene = told.get(e.dst);
      return scene === undefined ? [] : [{ scene, line: e.line, passed: e.passed }];
    }),
  );
  return { scenes, leadsTo };
}

/** The scenes from the start to this one, itself last. */
export function wayTo(scenes: readonly Scene[], n: number): number[] {
  const way = [n];
  for (let at = scenes[n]?.from; at; at = scenes[at.scene]?.from) way.unshift(at.scene);
  return way;
}
