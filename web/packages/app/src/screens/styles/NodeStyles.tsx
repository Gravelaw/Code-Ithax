import type { components } from "@codeithax/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type CSSProperties, useEffect, useMemo, useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import "./styles.css";

export type NodeStyle = components["schemas"]["NodeStyleOut"];

/** The server's limits (services/node_styles.py). */
export const MAX_LABEL = 80;
export const MAX_TOOLTIP = 2000;
const NONE = new Map<string, NodeStyle>();

/** Every custom node label, colour and tooltip in the workspace, by symbol ID (ADPT-07, ADR-48).
 * A `node_style.changed` event reads it again. */
function useStylesQuery(ws: string) {
  const api = useApi();
  return useQuery({
    queryKey: ["node-styles", ws],
    enabled: Boolean(ws),
    queryFn: async () => must((await api.GET("/api/v1/ws/{ws}/node-styles", { params: { path: { ws } } })).data),
  });
}

export function useNodeStyles(ws: string): Map<string, NodeStyle> {
  const styles = useStylesQuery(ws);
  const items = Array.isArray(styles.data?.items) ? styles.data.items : undefined;
  return useMemo(() => (items ? new Map(items.map((s) => [s.symbol_id, s])) : NONE), [items]);
}

/** A node's colour as its accent: a stripe on the leading edge, so text keeps the theme's contrast. */
export function accent(style?: NodeStyle): CSSProperties | undefined {
  return style?.color ? { boxShadow: `inset 3px 0 0 ${style.color}` } : undefined;
}

/** A symbol's custom label beside its name, with its colour as a swatch and its tooltip on hover. */
export function StyleLabel({ style }: { style?: NodeStyle }) {
  if (!style || (!style.label && !style.color)) return null;
  return (
    <span className="cx-style-label" title={style.tooltip ?? undefined}>
      {style.color && <span className="cx-style-swatch" style={{ background: style.color }} aria-hidden="true" />}
      {style.label}
    </span>
  );
}

/** The Style tab: the editor starts from the symbol's stored style once the styles are read. */
export function StylePanel({ ws, id }: { ws: string; id: string }) {
  const styles = useStylesQuery(ws);
  if (styles.isError) return <p className="cx-empty">Could not load the styles. {styles.error.message}</p>;
  if (!styles.data) return <p className="cx-empty">Loading.</p>;
  return <StyleEditor key={id} ws={ws} id={id} />;
}

/** Set a symbol's label, colour and tooltip, or remove them (`PUT`/`DELETE /node-styles?id=`). */
function StyleEditor({ ws, id }: { ws: string; id: string }) {
  const api = useApi();
  const client = useQueryClient();
  const current = useNodeStyles(ws).get(id);
  const [label, setLabel] = useState(current?.label ?? "");
  const [useColor, setUseColor] = useState(Boolean(current?.color));
  const [color, setColor] = useState(current?.color ?? "#2e5aac");
  const [tooltip, setTooltip] = useState(current?.tooltip ?? "");
  const [saved, setSaved] = useState<string>();
  // Fields the user has not touched follow the stored style, so a change from another client shows
  // here instead of being saved over.
  const [edited, setEdited] = useState(false);
  useEffect(() => {
    if (edited) return;
    setLabel(current?.label ?? "");
    setUseColor(Boolean(current?.color));
    if (current?.color) setColor(current.color);
    setTooltip(current?.tooltip ?? "");
  }, [edited, current?.label, current?.color, current?.tooltip]);
  // The stored style as the server now holds it goes into the cache first, so the form, which then
  // follows it again, never shows the values from before the write.
  const done = (words: string, stored?: NodeStyle) => {
    client.setQueryData(["node-styles", ws], (old: { items: NodeStyle[]; total: number } | undefined) => {
      if (!old) return old;
      const items = old.items.filter((x) => x.symbol_id !== id);
      if (stored && (stored.label || stored.color || stored.tooltip)) items.push(stored);
      return { items, total: items.length };
    });
    setSaved(words);
    setEdited(false);
    return client.invalidateQueries({ queryKey: ["node-styles", ws] });
  };
  const save = useMutation({
    mutationFn: async () =>
      must(
        (
          await api.PUT("/api/v1/ws/{ws}/node-styles", {
            params: { path: { ws }, query: { id } },
            body: { label, color: useColor ? color : "", tooltip },
          })
        ).data,
      ),
    onSuccess: (s) => done(s.label || s.color || s.tooltip ? "Saved." : "Nothing to keep, so the style is removed.", s),
  });
  const remove = useMutation({
    mutationFn: async () => {
      await api.DELETE("/api/v1/ws/{ws}/node-styles", { params: { path: { ws }, query: { id } } });
    },
    onSuccess: () => done("Style removed."),
  });
  const busy = save.isPending || remove.isPending;
  const error = save.error?.message ?? remove.error?.message;
  return (
    <form
      className="cx-style-form"
      aria-label="Label and colour"
      onSubmit={(e) => {
        e.preventDefault();
        setSaved(undefined);
        save.mutate();
      }}
      onChange={() => setEdited(true)}
    >
      <p className="cx-faint">Shown on this symbol in the graph and the file tree, for this workspace.</p>
      {/* While a write is under way the fields wait, so nothing typed then is replaced by the stored style. */}
      <fieldset className="cx-style-fields" disabled={busy}>
        <label className="cx-field-label">
          Label
          <input
            className="cx-input"
            value={label}
            maxLength={MAX_LABEL}
            onChange={(e) => setLabel(e.target.value)}
            placeholder="for example Entry point"
          />
        </label>
        <label className="cx-check">
          <input type="checkbox" checked={useColor} onChange={(e) => setUseColor(e.target.checked)} />
          Colour
        </label>
        {useColor && (
          <label className="cx-field-label">
            Pick a colour
            <input type="color" value={color} onChange={(e) => setColor(e.target.value)} />
          </label>
        )}
        <label className="cx-field-label">
          Tooltip
          <textarea
            className="cx-input"
            value={tooltip}
            maxLength={MAX_TOOLTIP}
            rows={3}
            onChange={(e) => setTooltip(e.target.value)}
          />
        </label>
      </fieldset>
      <div className="cx-actions">
        <button type="submit" className="cx-button" disabled={busy}>
          Save
        </button>
        {current && (
          <Button
            className="cx-button"
            isDisabled={busy}
            onPress={() => {
              setSaved(undefined);
              remove.mutate();
            }}
          >
            Remove style
          </Button>
        )}
      </div>
      {saved && !error && (
        <p className="cx-faint" role="status">
          {saved}
        </p>
      )}
      {error && <p role="alert">Could not change the style. {error}</p>}
    </form>
  );
}
