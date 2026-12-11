# Coverage of callbacks that never ran

`cb.mjs` (ES module, under c8 12) and `cb.cjs` (CommonJS, under nyc 18) as `src/cb.js` of a project in
`/work/proj`, with one Mocha 12 test that calls `none([])` and `total([])`: the callbacks `chk` and
`(i) => i.ok` and the function `unused` never run. `c8.json` and `nyc.json` are each run's
`coverage-final.json` entry for that file, with its path replaced by `/work/proj/src/cb.js`.
