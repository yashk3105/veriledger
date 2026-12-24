"use strict";
(() => {
  const all = (query, root = document) => [...root.querySelectorAll(query)];
  const data = JSON.parse(document.getElementById("rows").textContent);
  let saved = true;
  const today = () => { const d = new Date(); return new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10); };
  const mark = () => all("input[type=date]").forEach((input) => input.classList.toggle("set", Boolean(input.value)));

  const signs = all(".sign");
  const open = () => signs.filter((sign) => !sign.querySelector("input[type=radio]:checked"));
  const field = (name) => document.querySelector(`.release [data-field=${name}]`);
  const count = () => {
    const left = open().length;
    all(".count").forEach((place) => { place.textContent = left ? `${left} of ${signs.length}` : "none"; });
    const next = document.getElementById("to-next");
    if (next) next.textContent = left ? "Next open figure" : "Go to the release";
    mark();
  };

  document.addEventListener("input", (event) => {
    saved = false;
    // "Kept, see note" needs one.
    if (event.target.type === "radio" && event.target.value.includes("note")) event.target.closest(".sign").querySelector("details").open = true;
    if (event.target === field("name") && !field("date").value) field("date").value = today();
    count();
  });

  // Goes down the page from the last figure that was reached, and starts again at the top.
  let last = -1;
  document.addEventListener("focusin", (event) => { const at = signs.indexOf(event.target.closest(".sign")); if (at >= 0) last = at; });
  document.getElementById("to-next")?.addEventListener("click", () => {
    const left = open();
    const next = left.find((sign) => signs.indexOf(sign) > last) || left[0];
    (next ? next.closest(".item") : field("name")).scrollIntoView({ block: next ? "start" : "center" });
    (next ? next.querySelector("input") : field("name")).focus({ preventScroll: true });
  });

  // The same rule as in the program: no cell may start as a formula.
  const harmless = (text) => (/^\s*[=+\-@\t\r\uFF1D\uFF0B\uFF0D\uFF20]/.test(text) && !/^-?\d+(\.\d+)?$/.test(text) ? "'" + text : text);
  const cell = (text) => '"' + String(text).replace(/"/g, '""') + '"';
  const save = (text, type, file) => {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([text], { type }));
    link.download = file;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 5000);
    saved = true;
  };
  const decisions = (id) => {
    const sign = document.querySelector(`.sign[data-id="${id}"]`);
    if (!sign) return ["", "", "", ""];
    const picked = sign.querySelector("input[type=radio]:checked");
    const note = sign.querySelector("[data-field=note]").value;
    return picked ? [picked.value, field("name").value, field("date").value, note] : ["", "", "", note];
  };
  const csv = () => [data.head, ...data.rows.map((row) => [...row.slice(0, -4), ...(row[0] ? decisions(row[0]).map(harmless) : ["", "", "", ""])])]
    .map((row) => row.map(cell).join(",")).join("\r\n") + "\r\n";

  document.getElementById("to-csv").addEventListener("click", () => save("\uFEFF" + csv(), "text/csv", data.file + ".csv"));
  document.getElementById("to-page").addEventListener("click", () => {
    all("input").forEach((input) => {
      if (input.type === "radio") input.toggleAttribute("checked", input.checked);
      else input.setAttribute("value", input.value);
    });
    save("<!DOCTYPE html>\n" + document.documentElement.outerHTML, "text/html", data.file + "-signed.html");
  });
  document.getElementById("to-print").addEventListener("click", () => window.print());
  window.addEventListener("beforeunload", (event) => { if (!saved) event.preventDefault(); });
  // A wide table starts at the column that was used.
  all(".quoted").forEach((box) => { const used = box.querySelector("td.used"); if (used) box.scrollLeft = used.offsetLeft + used.offsetWidth - box.clientWidth; });
  count();
})();
