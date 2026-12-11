// Code-Ithax live results for Mocha (TEST-05). Mocha takes one reporter, so this is the project's
// own JSON reporter, which writes the full report at the end as before, plus one JSON line per
// passed, failed (a hook too) or pending test, appended to the file CODEITHAX_JS_LIVE names.
// Without that variable it only writes the report. It never writes to stdout.
const { appendFileSync } = require("node:fs");

const mocha = require(require.resolve("mocha", { paths: [process.cwd()] }));
const { EVENT_TEST_PASS, EVENT_TEST_FAIL, EVENT_TEST_PENDING } = mocha.Runner.constants;
const out = process.env.CODEITHAX_JS_LIVE;

class CodeIthaxLive extends mocha.reporters.JSON {
  constructor(runner, options) {
    super(runner, options);
    if (!out) return;
    const write = (key, test, err) => {
      try {
        const row = { title: test.title, fullTitle: test.fullTitle(), file: test.file, duration: test.duration };
        if (err) row.err = { message: String(err.message), stack: String(err.stack || err.message) };
        appendFileSync(out, JSON.stringify({ [key]: [row] }) + "\n");
      } catch {
        // A line it cannot write is left out: the report at the end still has the test.
      }
    };
    runner.on(EVENT_TEST_PASS, (test) => write("passes", test));
    runner.on(EVENT_TEST_FAIL, (test, err) => write("failures", test, err));
    runner.on(EVENT_TEST_PENDING, (test) => write("pending", test));
  }
}

module.exports = CodeIthaxLive;
