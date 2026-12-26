"use strict";
const search = document.querySelector("#batch-search");
const picker = document.querySelector("#batch-picker");
const rows = [...picker.querySelectorAll(".batch-row")];
const headings = [...picker.querySelectorAll(".batch-group")];
const count = document.querySelector("#batch-count");
const empty = document.querySelector("#batch-empty");
function refresh() {
  const terms = search.value.toLowerCase().trim().split(/\s+/).filter(Boolean);
  let selected = 0, visible = 0;
  const groups = new Set();
  for (const row of rows) {
    const box = row.querySelector('input[type="checkbox"]');
    row.querySelector('input[type="number"]').disabled = !box.checked;
    if (box.checked) selected++;
    const match = terms.length ? terms.every(t => row.dataset.search.toLowerCase().includes(t)) : row.dataset.group !== "library";
    row.hidden = !box.checked && !match;
    if (!row.hidden) { groups.add(row.dataset.group); visible++; }
  }
  for (const heading of headings) heading.hidden = !groups.has(heading.dataset.group);
  count.textContent = selected === 0 ? "Select foods to review" : selected > 20 ? "Choose up to 20 foods" : selected + " selected";
  empty.hidden = visible !== 0;
  picker.querySelector('button[type="submit"]').disabled = selected === 0 || selected > 20;
}
search.addEventListener("input", refresh);
picker.addEventListener("change", refresh);
refresh();
