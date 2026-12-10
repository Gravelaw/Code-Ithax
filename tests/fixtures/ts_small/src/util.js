// CommonJS, importing a TypeScript module.
const { square } = require("./geometry");

function cube(x) {
  return square(x) * x;
}

module.exports = { cube };
