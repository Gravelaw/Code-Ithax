// Code-Ithax live results for Jest (TEST-05): one JSON line per finished test, shaped like a
// file entry of Jest's --json report, appended to the file CODEITHAX_JS_LIVE names. Without that
// variable it does nothing. It never writes to stdout.
const { appendFileSync } = require("node:fs");

const out = process.env.CODEITHAX_JS_LIVE;

class CodeIthaxLive {
  onTestCaseResult(test, result) {
    if (!out) return;
    appendFileSync(out, JSON.stringify({ name: test.path, assertionResults: [result] }) + "\n");
  }
}

module.exports = CodeIthaxLive;
