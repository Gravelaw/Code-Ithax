# Coverage of an uncalled static method and a callback that ends before code that ran

`k.mjs` (ES module, under c8 12) and `k.cjs` (CommonJS, under nyc 18) as `src/k.js` of a project in
`/work/proj`, with one Mocha 12 test that calls `new K().size()`: the static method `make` and the
callback `cb` never run, while `.concat([7]).length` on the line where `cb` ends does. `c8.json` and
`nyc.json` are each run's `coverage-final.json` entry for that file, with its path replaced by
`/work/proj/src/k.js`.
