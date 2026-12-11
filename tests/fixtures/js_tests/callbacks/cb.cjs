const none = (xs) => xs.every(function chk(x) { return !x; });

// totals
function total(items) {
  return items.filter((i) => i.ok).length;
}

function unused(a) {
  return a;
}

module.exports = { none, total, unused };
