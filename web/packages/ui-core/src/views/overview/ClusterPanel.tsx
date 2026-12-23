import type { components } from "@codeithax/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { said } from "../Announcer.tsx";
import { plural } from "../words.ts";

type Cluster = components["schemas"]["ClusterOut"];

/** Rename an opened module cluster or pin it (ADPT-01, ADR-47). Both are kept in state.db; a pinned
 * cluster keeps its files when the clusters are computed again. */
export function ClusterPanel({ ws, id, onRenamed }: { ws: string; id: string; onRenamed: (name: string) => void }) {
  const api = useApi();
  const client = useQueryClient();
  const all = useQuery({
    queryKey: ["clusters", ws],
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/clusters", { params: { path: { ws }, query: { prefix: "" } } })).data),
  });
  const cluster = all.data?.clusters.find((c) => c.id === id);
  const [name, setName] = useState("");
  // The field starts from the cluster's name, and again after each save.
  useEffect(() => setName(cluster?.name ?? ""), [cluster?.name]);
  const change = useMutation({
    meta: said("Cluster changed"),
    mutationFn: async (body: { name?: string; pinned?: boolean }) =>
      must(
        (await api.PATCH("/api/v1/ws/{ws}/clusters/{cluster_id}", { params: { path: { ws, cluster_id: id } }, body }))
          .data,
      ),
    onSuccess: (c: Cluster) => {
      client.setQueryData(["clusters", ws], (old: typeof all.data) =>
        old ? { ...old, clusters: old.clusters.map((x) => (x.id === c.id ? c : x)) } : old,
      );
      // The cluster boxes carry its name.
      void client.invalidateQueries({ queryKey: ["modules", ws] });
      onRenamed(c.name);
    },
  });
  if (all.isPending) return <p className="cx-empty cx-wait">Loading this cluster…</p>;
  if (all.isError) return <p className="cx-empty">Could not load the clusters. {all.error.message}</p>;
  if (!cluster) return <p className="cx-empty">This cluster is gone: the clusters were computed again.</p>;
  const trimmed = name.trim();
  return (
    <section className="cx-cluster-panel" aria-label="This cluster">
      <h3>{cluster.name}</h3>
      <p className="cx-faint">
        {plural(cluster.files, "file")}
        {cluster.folder ? `, all in ${cluster.folder}` : ""}.
        {cluster.renamed ? ` Computed name: ${cluster.auto_name}.` : ""}
      </p>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (trimmed && trimmed !== cluster.name) change.mutate({ name: trimmed });
        }}
      >
        <label>
          Cluster name{" "}
          <input className="cx-input" value={name} maxLength={200} onChange={(e) => setName(e.target.value)} />
        </label>{" "}
        <button type="submit" className="cx-button" disabled={change.isPending || !trimmed || trimmed === cluster.name}>
          Rename
        </button>
      </form>
      {cluster.renamed && (
        <Button className="cx-link" isDisabled={change.isPending} onPress={() => change.mutate({ name: "" })}>
          Use the computed name ({cluster.auto_name})
        </Button>
      )}
      <label className="cx-check">
        <input
          type="checkbox"
          checked={cluster.pinned}
          disabled={change.isPending}
          onChange={(e) => change.mutate({ pinned: e.target.checked })}
        />
        Pin: keep these files together when the clusters are computed again
      </label>
      {change.isError && <p role="alert">Could not change this cluster. {change.error.message}</p>}
    </section>
  );
}
