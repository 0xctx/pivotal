// Puts keyboard focus on the game frame, so arrow keys play the game instead of scrolling the page.
"use strict";
const frame = document.getElementById("frame");
if (frame) {
  frame.addEventListener("load", () => frame.focus());
  frame.addEventListener("pointerenter", () => frame.focus());
}
