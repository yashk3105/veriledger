// The comparison of VeriLedger (`_compare` in src/veriledger/draft/prove.py), for the live page.
// Sums are worked out as exact fractions, so nothing is lost to rounding. tests/test_demo.py compares both.

const abs = (n) => (n < 0n ? -n : n);
const frac = (n, d = 1n) => { if (!d) throw new Error("division by zero"); return d < 0n ? { n: -n, d: -d } : { n, d }; };
const minus = (a, b) => frac(a.n * b.d - b.n * a.d, a.d * b.d);

/** "87,032" or "17.95" as a fraction with its decimals, or null. */
export function read(text) {
  const m = /^(\d{1,15}|\d{1,3}(?:,\d{3}){1,4})(?:\.(\d{1,6}))?$/.exec(text.trim());
  if (!m) return null;
  const tail = m[2] ?? "";
  return { ...frac(BigInt(m[1].replaceAll(",", "") + tail), 10n ** BigInt(tail.length)), decimals: tail.length };
}

/** Works out a sum with + - * / ( ) and abs(). */
export function work(sum) {
  const marks = sum.match(/\d[\d,]*(?:\.\d+)?|abs|[-+*/()]/g) ?? [];
  if (marks.join("") !== sum.replace(/\s/g, "")) throw new Error("not a sum");
  let at = 0;
  const take = (mark) => marks[at] === mark && ++at;
  const one = () => {
    if (take("-")) { const v = one(); return frac(-v.n, v.d); }
    const size = take("abs");
    if (take("(")) { const v = all(); if (!take(")")) throw new Error("open bracket"); return size ? frac(abs(v.n), v.d) : v; }
    const v = read(marks[at++] ?? ""); if (!v) throw new Error("not a number"); return frac(v.n, v.d);
  };
  const product = () => { let v = one(); for (;;) { if (take("*")) { const w = one(); v = frac(v.n * w.n, v.d * w.d); } else if (take("/")) { const w = one(); v = frac(v.n * w.d, v.d * w.n); } else return v; } };
  const all = () => { let v = product(); for (;;) { if (take("+")) { const w = product(); v = minus(v, frac(-w.n, w.d)); } else if (take("-")) v = minus(v, product()); else return v; } };
  const value = all();
  if (at !== marks.length) throw new Error("not a sum");
  return value;
}

/** A fraction written with so many decimals, halves up. */
export function show(value, decimals) {
  const unit = 10n ** BigInt(decimals), up = (abs(value.n) * unit * 2n + value.d) / (value.d * 2n);
  const digits = up.toString().padStart(decimals + 1, "0"), whole = digits.slice(0, digits.length - decimals);
  return whole.replace(/\B(?=(\d{3})+$)/g, ",") + (decimals ? `.${digits.slice(-decimals)}` : "");
}

/** The draft's number is right if it is the filing's, rounded as the draft writes it. */
export const fits = (result, printed) => {
  const gap = minus(frac(abs(result.n), result.d), printed), unit = 10n ** BigInt(printed.decimals);
  if (abs(gap.n) * unit * 2n < gap.d) return true;
  const shown = read(show(result, printed.decimals));
  return shown.n * printed.d === printed.n * shown.d;
};

/** The same sum with other cells of the same rows: what the draft gives if someone read the wrong column. */
function columns(figure) {
  const found = [], width = Math.max(...figure.rows.map((row) => row.cells.length));
  const swap = (pick) => {
    let n = 0, ok = true;
    const sum = figure.sum.replace(/\d[\d,]*(?:\.\d+)?/g, (number) => {
      const place = figure.parts[n++], column = place && pick(...place);
      if (column == null || column === place?.[1]) return number;
      const cell = figure.rows[place[0]].cells[column]?.replace(/[$()]/g, "");
      if (!cell || !read(cell)) ok = false;
      return cell;
    });
    try { return ok && sum !== figure.sum ? work(sum) : null; } catch { return null; }
  };
  for (let to = 0; to < width; to++) {
    const together = figure.rows.every((row) => row.heads.join() === figure.rows[0].heads.join());
    if (together && figure.parts.filter(Boolean).every((p, _, all) => p[1] === all[0][1])) found.push([swap(() => to), figure.rows[0].heads[to], figure.rows.map((_, r) => [r, to])]);
    figure.rows.forEach((row, r) => { if (row.used.length === 1 && row.heads[to]) found.push([swap((at) => (at === r ? to : null)), row.heads[to], [[r, to]]]); });
  }
  return found.filter(([value]) => value);
}

/** What probably went wrong, in words and with the cells it was read from, or null. Only a hint: the verdict never depends on it. */
export function slip(figure, result, printed, text) {
  if (printed.n) for (let k = 1; k <= 9; k++) {
    const p = 10n ** BigInt(k);
    if (fits(frac(result.n, result.d * p), printed)) return { text: `Too small by a factor of ${show(frac(p), 0)}.` };
    if (fits(frac(result.n * p, result.d), printed)) return { text: `Too large by a factor of ${show(frac(p), 0)}.` };
  }
  const other = columns(figure).find(([value]) => fits(value, printed));
  if (other) return { text: /^(19|20)\d\d$/.test(other[1]) ? `That is the figure for ${other[1]}: the wrong column.` : `That is the column “${other[1]}”.`, cells: other[2] };
  const a = text.replace(/\D/g, ""), b = show(result, printed.decimals).replace(/\D/g, "");
  const differ = a.length === b.length ? [...a].flatMap((c, i) => (c === b[i] ? [] : [i])) : [];
  if (differ.length === 2 && differ[1] === differ[0] + 1 && a[differ[0]] === b[differ[1]] && a[differ[1]] === b[differ[0]]) return { text: "Two digits are swapped." };
  return null;
}

/** The answer for one figure with the number that stands in the draft now. */
export function check(figure, text) {
  const printed = read(text);
  if (!printed) return { status: "empty" };
  if (!figure.sum) return { status: "needs a person" };
  const result = work(figure.sum);
  const correction = figure.before + show(result, printed.decimals) + figure.after;
  if (fits(result, printed)) return { status: "right", result, correction };
  return { status: "wrong", result, correction, slip: slip(figure, result, printed, text) };
}

/** The answer for the whole draft, in the words of the report. */
export function summary(answers) {
  const count = (status) => answers.filter((one) => one.status === status).length;
  const wrong = count("wrong"), person = count("needs a person"), empty = count("empty"), n = answers.length;
  if (empty) return { hold: true, text: `${empty === 1 ? "One figure is" : `${empty} figures are`} missing.` };
  const people = person ? `${person} need${person === 1 ? "s" : ""} a person` : "";
  if (wrong) return { hold: true, text: `Don't send it yet: ${wrong} of ${n} figures ${wrong === 1 ? "is" : "are"} wrong${people ? `, ${people}` : ""}.` };
  return { hold: false, text: people ? `Nothing is wrong. ${people} before it goes out.` : "Every figure is right." };
}

/** Mistakes that people make, ready to try on a figure, and the way back. */
export function tries(figure) {
  if (!figure.sum) return [];
  const result = work(figure.sum), decimals = read(figure.number).decimals, right = show(result, decimals), found = [];
  const add = (name, number) => { if (number && number !== right && !found.some((one) => one.number === number)) found.push({ name, number }); };
  const year = columns(figure).find(([value, head, cells]) => cells.length === figure.rows.length && /^(19|20)\d\d$/.test(head) && !fits(value, read(right)));
  if (year) add("Last year's number", show(year[0], decimals));
  const at = [...right].findLastIndex((c, i) => /\d/.test(c) && /\d/.test(right[i + 1] ?? "") && c !== right[i + 1]);
  if (at >= 0) add("Swap two digits", right.slice(0, at) + right[at + 1] + right[at] + right.slice(at + 2));
  add("Slip a zero", show(frac(result.n * 10n, result.d), decimals));
  if (decimals) add("Round it to a whole number", show(result, 0));
  return [...found, { name: "The filing's figure", number: right }];
}
