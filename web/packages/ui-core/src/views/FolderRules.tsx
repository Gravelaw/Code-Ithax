import type { components } from "@codeithax/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";
import { Button, ToggleButton } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { num, plural } from "./words.ts";

type Rules = components["schemas"]["RulesOut"];
type Rule = components["schemas"]["RuleResultOut"];
type Kind = Rule["kind"];

const SAYS: Record<Kind, string> = { may_not_use: "may not use", may_only_use: "may use only" };

/** A rule as a sentence: "src/store may not use src/api, src/web". */
export function ruleWords(rule: Pick<Rule, "folder" | "kind" | "to">): string {
  return `${rule.folder} ${SAYS[rule.kind]} ${rule.to.join(", ")}`;
}

/** Folder rules (STATS-10, ADR-94): which folders may use which, each with the files that break it, and a form to
 * add one. They are in `.codeithax/rules.json`, which git shares, and come with the health counts. */
export function FolderRules({ ws, rules, where }: { ws: string; rules: Rules; where: string }) {
  const api = useApi();
  const client = useQueryClient();
  const [adding, setAdding] = useState(false);
  const [asked, setAsked] = useState<string>(); // the rule a second press deletes
  const read = () => client.invalidateQueries({ queryKey: ["stats-health", ws] });
  // A deleted rule goes with the button that had focus.
  const block = useRef<HTMLElement>(null);
  const gone = useRef<string>(undefined);
  useEffect(() => {
    if (!gone.current || rules.items.some((r) => r.id === gone.current)) return;
    gone.current = undefined;
    block.current?.focus();
  }, [rules]);
  const remove = useMutation({
    mutationFn: async (r: Rule) => {
      await api.DELETE("/api/v1/ws/{ws}/rules/{rule_id}", { params: { path: { ws, rule_id: r.id } } });
      return r;
    },
    onSuccess: (r) => {
      gone.current = r.id;
    },
    onSettled: () => {
      setAsked(undefined);
      return read();
    },
  });
  return (
    <section ref={block} tabIndex={-1} aria-labelledby="cx-rules-title">
      <h3 id="cx-rules-title" className="cx-rel-head">
        Folder rules
      </h3>
      <p className="cx-faint">
        Which folders may use which, checked against the code after every index.
        {rules.items.length > 0 &&
          (rules.count === 0
            ? ` Nothing ${where} breaks one.`
            : ` ${plural(rules.count, "break", "breaks")} ${where}.`)}
      </p>
      {rules.error && (
        <p className="cx-empty" role="alert">
          The rules are not checked: {rules.error}.
        </p>
      )}
      {rules.items.length > 0 && (
        <ul className="cx-rel-list" aria-label="Folder rules">
          {rules.items.map((r) => (
            <li key={r.id} className="cx-rule">
              <div className="cx-rule-head">
                <span className="cx-rule-words">
                  <span className="cx-mono">{r.folder}</span> {SAYS[r.kind]}{" "}
                  <span className="cx-mono">{r.to.join(", ")}</span>
                  {": "}
                  <strong>{r.count === 0 ? "kept" : `${plural(r.count, "break", "breaks")}`}</strong>
                </span>
                <Button
                  className="cx-button"
                  aria-label={
                    asked === r.id ? `Delete for everyone who pulls: ${ruleWords(r)}` : `Delete: ${ruleWords(r)}`
                  }
                  isDisabled={remove.isPending}
                  onPress={() => (asked === r.id ? remove.mutate(r) : setAsked(r.id))}
                >
                  {asked === r.id ? "Delete for everyone who pulls" : "Delete"}
                </Button>
              </div>
              {r.why && <p className="cx-faint">{r.why}</p>}
              {r.missing.length > 0 && (
                <p className="cx-faint">No indexed file is in {r.missing.join(", ")}: was it renamed?</p>
              )}
              <Breaks rule={r} />
            </li>
          ))}
        </ul>
      )}
      {rules.skipped > 0 && (
        <p className="cx-faint">
          {plural(rules.skipped, "entry", "entries")} of .codeithax/rules.json {rules.skipped === 1 ? "is" : "are"} not
          checked: not a rule this version can read, or there twice.
        </p>
      )}
      <ToggleButton isSelected={adding} onChange={setAdding} className="cx-button" isDisabled={Boolean(rules.error)}>
        Add a folder rule {adding ? "▾" : "▸"}
      </ToggleButton>
      {adding && <NewRule ws={ws} added={read} />}
      <p role="status" className="cx-faint">
        {remove.error
          ? `Could not delete the rule. ${remove.error.message}`
          : remove.data
            ? `Deleted: ${ruleWords(remove.data)}.`
            : ""}
      </p>
    </section>
  );
}

function Breaks({ rule }: { rule: Rule }) {
  const navigate = useNavigate();
  if (rule.breaks.length === 0) return null;
  return (
    <>
      <ul className="cx-rel-list" aria-label={`Breaks: ${ruleWords(rule)}`}>
        {rule.breaks.map((b) => {
          const words = (
            <>
              <span className="cx-mono">
                {b.path}
                {b.line ? `:${b.line}` : ""}
              </span>{" "}
              <span className="cx-faint">
                uses {b.to}
                {b.uses > 1 && ` ${num(b.uses)} times`}
              </span>
            </>
          );
          const symbol = b.symbol_id;
          return (
            <li key={`${b.path}\n${b.to}`}>
              {symbol ? (
                <button
                  type="button"
                  className="cx-edge-row"
                  onClick={() => navigate({ to: "/explorer", search: { symbol } })}
                >
                  {words}
                </button>
              ) : (
                words
              )}
            </li>
          );
        })}
      </ul>
      {rule.count > rule.breaks.length && <p className="cx-faint">and {num(rule.count - rule.breaks.length)} more</p>}
    </>
  );
}

function NewRule({ ws, added }: { ws: string; added: () => Promise<void> }) {
  const api = useApi();
  const [folder, setFolder] = useState("");
  const [kind, setKind] = useState<Kind>("may_not_use");
  const [to, setTo] = useState("");
  const [why, setWhy] = useState("");
  const others = to
    .split(",")
    .map((t) => t.trim())
    .filter(Boolean);
  const save = useMutation({
    mutationFn: async () =>
      must(
        (
          await api.POST("/api/v1/ws/{ws}/rules", {
            params: { path: { ws } },
            body: { folder: folder.trim(), kind, to: others, why: why.trim() },
          })
        ).data,
      ),
    onSuccess: () => {
      setTo("");
      setWhy("");
      return added();
    },
  });
  return (
    <form
      className="cx-rule-form"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <label>
        Folder
        <input
          className="cx-input cx-mono"
          value={folder}
          placeholder="src/store"
          onChange={(e) => setFolder(e.target.value)}
        />
      </label>
      <label>
        Rule
        <select className="cx-input" value={kind} onChange={(e) => setKind(e.target.value as Kind)}>
          {Object.entries(SAYS).map(([k, words]) => (
            <option key={k} value={k}>
              {words}
            </option>
          ))}
        </select>
      </label>
      <label>
        Other folders, with commas between
        <input
          className="cx-input cx-mono"
          value={to}
          placeholder="src/api, src/web"
          onChange={(e) => setTo(e.target.value)}
        />
      </label>
      <label>
        Why (optional)
        <input className="cx-input" value={why} maxLength={500} onChange={(e) => setWhy(e.target.value)} />
      </label>
      <button type="submit" className="cx-button" disabled={!folder.trim() || others.length === 0 || save.isPending}>
        Save the rule
      </button>
      <p className="cx-faint">
        Paths are from the project folder. Saved in .codeithax/rules.json: commit it to share the rules (not possible
        while .gitignore lists .codeithax). For CI, "codeithax rules" with the project folder ends with an error when a
        rule is broken.
      </p>
      <p role="status" className="cx-faint">
        {save.error
          ? `Could not save the rule. ${save.error.message}`
          : save.data
            ? `Saved: ${ruleWords(save.data)}.`
            : ""}
      </p>
    </form>
  );
}
