// The game page's script: keyboard focus on the game frame, and when a round ends there, an offer to share the score.
"use strict";
const frame = document.getElementById("frame");
const share = document.getElementById("share");
if (frame) {
  frame.addEventListener("load", () => frame.focus());
  frame.addEventListener("pointerenter", () => frame.focus());
}
if (frame && share) {
  const title = share.dataset.title;
  const line = document.getElementById("share-score");
  let text = "";
  // Only the game's own frame is heard, and only a whole number is read from it.
  addEventListener("message", (e) => {
    if (e.source !== frame.contentWindow || !e.data || e.data.arcade !== "over") return;
    const score = e.data.score, best = e.data.best;
    if (!Number.isInteger(score) || score < 0 || score > 1e9 || !Number.isInteger(best)) return;
    const page = location.origin + location.pathname;
    text = `I scored ${score} in ${title} 🕹️ Beat me: ${page}`;
    line.textContent = score >= best && score > 0 ? `New best: ${score}! Share it?` : `You scored ${score}. Best ${best}.`;
    document.getElementById("share-x").href = "https://x.com/intent/post?" + new URLSearchParams({ text });
    document.getElementById("share-bsky").href = "https://bsky.app/intent/compose?" + new URLSearchParams({ text });
    share.hidden = false;
  });
  document.getElementById("share-copy").addEventListener("click", async (e) => {
    try { await navigator.clipboard.writeText(text); e.target.textContent = "Copied!"; }
    catch { e.target.textContent = "Copy failed: select the text"; line.textContent = text; }
    setTimeout(() => { e.target.textContent = "Copy my score"; }, 2000);
  });
}
