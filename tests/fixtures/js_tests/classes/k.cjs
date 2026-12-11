class K {
  static make() {
    return new K();
  }

  size() {
    return [].map(function cb(x) {
      return x;
    }).concat([7]).length;
  }
}
module.exports = { K };
