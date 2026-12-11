// Code-Ithax live results for Jest (TEST-05): one JSON line per finished test, shaped like a
// file entry of Jest's --json report, and `{"fileEnd": path}` when a file is done, appended
// to the file CODEITHAX_JS_LIVE names. Without that variable it does nothing. It never writes
// to stdout, and a line it cannot write is left out rather than stopping the run.
const { appendFileSync } = require("node:fs");

const out = process.env.CODEITHAX_JS_LIVE;

function write(row) {
  try {
    appendFileSync(out, JSON.stringify(row) + "\n");
  } catch {
    // The report at the end still has this test.
  }
}

class CodeIthaxLive {
  onTestCaseResult(test, result) {
    if (!out) return;
    const { ancestorTitles, title, status, duration } = result;
    const failureMessages = (result.failureMessages || []).map(String);
    write({ name: test.path, assertionResults: [{ ancestorTitles, title, status, duration, failureMessages }] });
  }

  onTestResult(test) {
    if (out) write({ fileEnd: test.path });
  }
}

module.exports = CodeIthaxLive;
