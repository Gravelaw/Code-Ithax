import { ApiError } from "@codeithax/api-client";
import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../../api.tsx";

const RUNNER: Record<string, string> = { vitest: "Vitest", jest: "Jest" };

/** A saved case as a pytest file, or for JavaScript and TypeScript a Vitest or Jest test beside the block
 * (RUN-02, ADR-57 addendum, ADR-64 addendum; Screens.md "Run tab"): Preview shows the file and where it
 * would go (`POST /blocks/cases/{id}/export`); Write the file puts it in the project, never
 * over a file that is there. With `job` (a finished run of this case) the test checks what that run
 * returned or raised; without, it checks only that the call runs. */
export function CaseExport(props: {
  ws: string;
  caseId: string;
  name: string;
  job?: string;
  python?: boolean;
  onClose: () => void;
}) {
  const { ws, caseId, name, job, python = true, onClose } = props;
  const api = useApi();
  const [path, setPath] = useState("");
  const [check, setCheck] = useState(Boolean(job));
  const exp = useMutation({
    mutationFn: async (write: boolean) =>
      must(
        (
          await api.POST("/api/v1/ws/{ws}/blocks/cases/{case_id}/export", {
            params: { path: { ws, case_id: caseId } },
            body: { write, ...(path.trim() ? { path: path.trim() } : {}), ...(check && job ? { job_id: job } : {}) },
          })
        ).data,
      ),
  });
  const out = exp.data;
  const conflict = exp.error instanceof ApiError && exp.error.problem.status === 409;
  return (
    <section aria-label={`Export ${name}`} className="cx-run-export">
      <label className="cx-field-label">
        Test file
        <input
          className="cx-input cx-mono"
          value={path}
          placeholder={
            python ? "tests/test_<module>_<name>_<case>.py" : "<file>.<name>-<case>.test.<ext>, beside the block"
          }
          onChange={(e) => {
            setPath(e.target.value);
            exp.reset();
          }}
        />
      </label>
      {job ? (
        <label className="cx-check">
          <input
            type="checkbox"
            checked={check}
            onChange={(e) => {
              setCheck(e.target.checked);
              exp.reset();
            }}
          />{" "}
          Check what the last run of this case returned or raised
        </label>
      ) : (
        <p className="cx-faint">
          Run this case first for a test that checks its result; without, it checks that the call runs.
        </p>
      )}
      <div className="cx-actions">
        <Button className="cx-button" isDisabled={exp.isPending} onPress={() => exp.mutate(false)}>
          Preview
        </Button>
        <Button className="cx-button" isDisabled={exp.isPending || out?.written} onPress={() => exp.mutate(true)}>
          Write the file
        </Button>
        <Button className="cx-button" onPress={onClose}>
          Close
        </Button>
      </div>
      {exp.isError && (
        <p className="cx-empty">
          {conflict
            ? "A file is already there: choose another test file."
            : `Could not export the case. ${exp.error.message}`}
        </p>
      )}
      {out && (
        <>
          <p className={out.written ? undefined : "cx-faint"}>
            {out.written ? `Written to ${out.path}` : `Would be written to ${out.path}`}
            {out.runner ? `, a test for the project's ${RUNNER[out.runner] ?? out.runner}.` : "."}
          </p>
          <figure className="cx-run-figure" aria-label="Exported test">
            <pre className="cx-run-out cx-mono">{out.text}</pre>
          </figure>
        </>
      )}
    </section>
  );
}
