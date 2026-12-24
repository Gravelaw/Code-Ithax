type Named = { id: string; name?: string | null; folder?: string | null };

/** Cluster nodes are named by the server; their ids ("cluster:<id>") are not for people. Names come from
 * shared words, so two clusters can share one: those also carry their folder (`root` for the project's own). */
export function clusterNames(nodes: readonly Named[], root: string): Map<string, string> {
  const named = nodes.flatMap((n) => (n.name ? [{ id: n.id, name: n.name, where: n.folder || root }] : []));
  const uses = new Map<string, number>();
  const pairs = new Map<string, number>();
  const pairOf = (n: (typeof named)[number]) => `${n.name}\n${n.where}`;
  for (const n of named) {
    uses.set(n.name, (uses.get(n.name) ?? 0) + 1);
    pairs.set(pairOf(n), (pairs.get(pairOf(n)) ?? 0) + 1);
  }
  // Clusters that share their folder too are numbered, in the server's order (largest first).
  const seen = new Map<string, number>();
  return new Map(
    named.map((n) => {
      if ((uses.get(n.name) ?? 0) < 2) return [n.id, n.name];
      const of = pairs.get(pairOf(n)) ?? 1;
      const k = (seen.get(pairOf(n)) ?? 0) + 1;
      seen.set(pairOf(n), k);
      return [n.id, of > 1 ? `${n.name} (${n.where}, ${k} of ${of})` : `${n.name} (${n.where})`];
    }),
  );
}
