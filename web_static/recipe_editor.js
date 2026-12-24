"use strict";
const rows = document.getElementById("recipe-ingredients");
const template = document.getElementById("recipe-ingredient-template");
const add = document.getElementById("recipe-add-ingredient");
if (rows && template && add) {
    const refresh = () => { add.disabled = rows.children.length >= 30; };
    add.addEventListener("click", () => {
        if (rows.children.length >= 30) return;
        rows.append(template.content.cloneNode(true));
        refresh();
    });
    rows.addEventListener("click", event => {
        if (!event.target.classList.contains("remove-recipe-ingredient")) return;
        const row = event.target.closest(".recipe-ingredient");
        if (row && rows.contains(row)) row.remove();
        if (rows.children.length === 0) rows.append(template.content.cloneNode(true));
        refresh();
    });
    refresh();
}
