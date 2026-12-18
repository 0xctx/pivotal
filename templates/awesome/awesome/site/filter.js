// The showcase filter: type to match repo names and descriptions, click tags to keep repos that use all of them.
"use strict";
(function () {
  const q = document.getElementById("q");
  if (!q) return;
  const on = new Set();
  const apply = () => {
    const words = q.value.toLowerCase().split(/\s+/).filter(Boolean);
    for (const c of document.querySelectorAll(".card")) {
      const text = c.dataset.text + " " + c.dataset.tags;
      const tags = c.dataset.tags.split(" ");
      c.hidden = !(words.every((w) => text.includes(w)) && [...on].every((t) => tags.includes(t)));
    }
  };
  q.addEventListener("input", apply);
  for (const b of document.querySelectorAll("[data-tag]")) {
    b.addEventListener("click", () => {
      on.has(b.dataset.tag) ? on.delete(b.dataset.tag) : on.add(b.dataset.tag);
      b.classList.toggle("on");
      apply();
    });
  }
})();
