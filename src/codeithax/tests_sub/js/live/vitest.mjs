// Code-Ithax live results for Vitest (TEST-05): one JSON line per finished test, shaped like a
// file entry of Vitest's JSON report, and `{"fileEnd": path}` when a file is done, appended
// to the file CODEITHAX_JS_LIVE names. Without that variable it does nothing. It never writes
// to stdout.
import { appendFileSync } from "node:fs";

const out = process.env.CODEITHAX_JS_LIVE;

export default class CodeIthaxLive {
  onTestModuleEnd(module) {
    if (out) appendFileSync(out, JSON.stringify({ fileEnd: module.moduleId }) + "\n");
  }

  onTestCaseResult(test) {
    if (!out) return;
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
    appendFileSync(out, JSON.stringify({ name: test.module.moduleId, assertionResults: [assertion] }) + "\n");
  }
}
