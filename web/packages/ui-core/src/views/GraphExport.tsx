import type { components } from "@codeithax/api-client";
import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { Button, ToggleButton, ToggleButtonGroup } from "react-aria-components";
import { must, useApi } from "../api.tsx";

type Format = "json" | "graphml" | "dot" | "mermaid";
type Out = components["schemas"]["GraphExportOut"];

/** The query of `GET /graph/export` for one view, as the view asked the server for its graph. */
export type ExportQuery = {
  view: "focus" | "modules";
  id?: string;
  hops?: number;
  kinds?: string;
  prefix?: string;
  level?: string;
  cluster?: string;
  min_confidence?: string;
  limit?: number;
  include_disputed?: boolean;
};

const FORMATS: [Format, string][] = [
  ["mermaid", "Mermaid"],
  ["dot", "DOT"],
  ["graphml", "GraphML"],
  ["json", "JSON"],
];
const NAME = Object.fromEntries(FORMATS) as Record<Format, string>;

/** Save the text as a file in the browser's downloads. The link is in the document while it is clicked,
 * and its URL is let go only after the download has started: some browsers cancel one whose URL is
 * already revoked. */
function save(out: Out) {
  const url = URL.createObjectURL(new Blob([out.text], { type: out.media_type }));
  const a = document.createElement("a");
  a.href = url;
  a.download = out.filename;
  a.hidden = true;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const counts = (o: Out) =>
  `${o.nodes} ${o.nodes === 1 ? "node" : "nodes"} and ${o.edges} ${o.edges === 1 ? "edge" : "edges"}`;

/** Export the graph a view shows (WS-03, ADR-67): Download it as Mermaid, DOT, GraphML or JSON, or
 * Copy its text, from `GET /graph/export` with the view's own query. The server's graph is exported:
 * filters the view applies itself (Symbols, Language, Tests, folded boxes) are not. */
export function GraphExport({ ws, query }: { ws: string; query: ExportQuery }) {
  const api = useApi();
  const [open, setOpen] = useState(false);
  const [format, setFormat] = useState<Format>("mermaid");
  const [done, setDone] = useState<string>();
  const get = useMutation({
    mutationFn: async ({ how }: { how: "save" | "copy" }) => {
      const out = must(
        (await api.GET("/api/v1/ws/{ws}/graph/export", { params: { path: { ws }, query: { ...query, format } } })).data,
      ) as Out;
      if (how === "copy") await navigator.clipboard.writeText(out.text);
      else save(out);
      return { out, how };
    },
    onMutate: () => setDone(undefined),
    onSuccess: ({ out, how }) =>
      setDone(
        `${how === "copy" ? `Copied ${counts(out)} as ${NAME[out.format]}.` : `Saved ${counts(out)} as ${out.filename}.`}${
          out.truncated ? " The graph was cut at its limit, as the view's is; the text says so." : ""
        }`,
      ),
  });
  return (
    <>
      <ToggleButton isSelected={open} onChange={setOpen} className="cx-button">
        Export
      </ToggleButton>
      {open && (
        <fieldset className="cx-export" aria-label="Export the graph">
          <ToggleButtonGroup
            aria-label="Export format"
            className="cx-segmented"
            selectionMode="single"
            disallowEmptySelection
            selectedKeys={[format]}
            onSelectionChange={(keys) => setFormat([...keys][0] as Format)}
          >
            {FORMATS.map(([v, text]) => (
              <ToggleButton key={v} id={v} className="cx-seg-item">
                {text}
              </ToggleButton>
            ))}
          </ToggleButtonGroup>
          <Button className="cx-button" isDisabled={get.isPending} onPress={() => get.mutate({ how: "save" })}>
            Download
          </Button>
          <Button className="cx-button" isDisabled={get.isPending} onPress={() => get.mutate({ how: "copy" })}>
            Copy
          </Button>
          <span role="status" className="cx-faint">
            {get.isError ? `Could not export the graph. ${get.error.message}` : done}
          </span>
        </fieldset>
      )}
    </>
  );
}
