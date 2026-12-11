// Code-Ithax live results for Vitest (TEST-05): one JSON line per finished test, shaped like a
// file entry of Vitest's JSON report, and `{"fileEnd": path}` when a file is done, appended
// to the file CODEITHAX_JS_LIVE names. Without that variable it does nothing. It never writes
// to stdout, and a line it cannot write is left out rather than stopping the run.
import { appendFileSync } from "node:fs";

const out = process.env.CODEITHAX_JS_LIVE;

function write(row) {
  try {
    appendFileSync(out, JSON.stringify(row) + "\n");
  } catch {
    // The report at the end still has this test.
  }
}

export default class CodeIthaxLive {
  onTestModuleEnd(module) {
    if (out) write({ fileEnd: module.moduleId });
  }

  onTestCaseResult(test) {
    if (!out) return;
    try {
      const titles = [];
      for (let p = test.parent; p && p.type === "suite"; p = p.parent) titles.unshift(p.name);
      const result = test.result();
      const diagnostic = test.diagnostic();
      const assertion = {
        ancestorTitles: titles,
        title: test.name,
        status: result.state,
        duration: diagnostic ? diagnostic.duration : 0,
        failureMessages: (result.errors || []).map((e) => String(e.stack || e.message)),
      };
      write({ name: test.module.moduleId, assertionResults: [assertion] });
    } catch {
      // As above: the report has it.
    }
  }
}
