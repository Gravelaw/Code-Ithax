const none = (xs) => xs.every(function chk(x) { return !x; });

// totals
function total(items) {
  return items.filter((i) => i.ok).length;
}

export function unused(a) {
  return a;
}

export { none, total };
