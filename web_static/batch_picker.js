"use strict";
const search = document.querySelector("#batch-search");
const picker = document.querySelector("#batch-picker");
const rows = [...picker.querySelectorAll(".batch-row")];
const headings = [...picker.querySelectorAll(".batch-group")];
const count = document.querySelector("#batch-count");
const empty = document.querySelector("#batch-empty");
// Only the main multi-food picker opts in; the existing saved-meal editor
// shares this script but retains its original filtering and grouping.
const exactBox = picker.dataset.smartSearch === "1" ? document.querySelector("#batch-exact") : null;
const anchors = new Map();
if (exactBox) {
  for (const row of rows) {
    const anchor = document.createComment("original food position");
    row.parentNode.insertBefore(anchor, row);
    anchors.set(row, anchor);
  }
}
// Match the deterministic food-name normalization used by the server resolver.
const ignored = new Set(["a","an","the","world","famous","serving","order","regular","standard"]);
const replacements = {fry:"fries",fries:"fries",sandwiches:"sandwich",burgers:"burger",tacos:"taco",burritos:"burrito",tortillas:"tortilla"};
function termsFor(value) {
  const tokens = value.toLowerCase().replace(/’/g,"'").replace(/\b([a-z0-9]+)'s\b/g,"$1")
    .replace(/[^a-z0-9]+/g," ").trim().split(/\s+/).filter(Boolean);
  return [...new Set(tokens.map(t=>{
    if (Object.prototype.hasOwnProperty.call(replacements,t)) return replacements[t];
    return t.length>3 && t.endsWith("s") && !/(ss|us|is)$/.test(t) ? t.slice(0,-1) : t;
  }).filter(t=>!ignored.has(t)))].sort();
}
function signature(value) {return termsFor(value).join(" ");}
function exactMatch(row, query) {
  if (!query) return false;
  return [row.dataset.name || "",...(row.dataset.aliases || "").split(" | ")]
    .some(name => signature(name) === query);
}
let lastQuery = null;
function refresh() {
  const raw = search.value.toLowerCase().trim();
  const terms = raw.split(/\s+/).filter(Boolean);
  const query = exactBox ? signature(raw) : "";
  // Move the existing DOM rows, never recreate their inputs. Only move when
  // search text changes, so editing a serving or checkbox does not steal focus.
  if (exactBox && raw !== lastQuery) {
    for (const row of rows) {
      if (row.parentNode === exactBox) {
        const anchor = anchors.get(row);
        anchor.parentNode.insertBefore(row, anchor.nextSibling);
      }
    }
    for (const row of rows) {
      if (exactMatch(row, query)) exactBox.appendChild(row);
    }
    exactBox.hidden = !rows.some(row=>row.parentNode===exactBox);
  }
  lastQuery = raw;
  let selected = 0, visible = 0;
  const groups = new Set();
  for (const row of rows) {
    const box = row.querySelector('input[type="checkbox"]');
    row.querySelector('input[type="number"]').disabled = !box.checked;
    if (box.checked) selected++;
    const promoted = Boolean(exactBox && row.parentNode === exactBox);
    const match = terms.length ? promoted || terms.every(t => row.dataset.search.toLowerCase().includes(t)) : row.dataset.group !== "library";
    row.hidden = !box.checked && !match;
    if (!row.hidden) {
      if (!promoted) groups.add(row.dataset.group);
      visible++;
    }
  }
  for (const heading of headings) heading.hidden = !groups.has(heading.dataset.group);
  count.textContent = selected === 0 ? "Select foods to review" : selected > 20 ? "Choose up to 20 foods" : selected + " selected";
  empty.hidden = visible !== 0;
  picker.querySelector('button[type="submit"]').disabled = selected === 0 || selected > 20;
}
search.addEventListener("input", refresh);
picker.addEventListener("change", refresh);
refresh();
