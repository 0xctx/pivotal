// The KB page: a chat with your own Gemini key, and live search. The key lives in a variable only; text is set, never parsed as HTML.
import { makeIndex, search, prompt } from "./search.js";

const $ = (id) => document.getElementById(id);
let index = null;
let key = "";

async function load() {
  if (!index) index = makeIndex(await (await fetch("search.json")).json());
  return index;
}

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function say(cls, text) {
  const m = el("div", `msg ${cls}`, text);
  $("log").append(m);
  m.scrollIntoView({ block: "nearest" });
  return m;
}

function cites(hits) {
  const ul = el("ul", "cites");
  hits.forEach((h, i) => {
    const li = el("li");
    const a = el("a", "", `[${i + 1}] ${h.t}`);
    a.href = h.u;
    li.append(a);
    ul.append(li);
  });
  $("log").append(ul);
}

$("q").addEventListener("input", async (e) => {
  const q = e.target.value.trim();
  const hits = q ? search(await load(), q, 10) : [];
  $("results").replaceChildren(...hits.map((h) => {
    const li = el("li");
    const a = el("a", "", h.t);
    a.href = h.u;
    li.append(a, el("p", "", h.x.slice(0, 220)));
    return li;
  }));
  if (q && !hits.length) $("results").append(el("li", "", "Nothing found. Try another word."));
});

$("key").addEventListener("change", (e) => {
  key = e.target.value.trim();
  e.target.value = "";
  e.target.placeholder = key ? "Key set for this tab" : "Paste your Gemini API key";
  if (key) e.target.closest("details").open = false;
});

$("ask").addEventListener("input", (e) => {
  e.target.style.height = "auto";
  e.target.style.height = `${e.target.scrollHeight}px`;
});
$("ask").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("askform").requestSubmit(); }
});

$("askform").addEventListener("submit", async (e) => {
  e.preventDefault();
  const question = $("ask").value.trim();
  if (!question) return;
  if (!key) {
    document.querySelector(".keybox").open = true;
    say("model error", "Paste a Gemini API key below first.");
    return;
  }
  $("ask").value = "";
  $("ask").style.height = "auto";
  say("you", question);
  const reply = say("model wait", "Thinking...");
  const hits = search(await load(), question, 8);
  try {
    const r = await fetch("https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent", {
      method: "POST",
      headers: { "content-type": "application/json", "x-goog-api-key": key },
      body: JSON.stringify({ contents: [{ role: "user", parts: [{ text: prompt(question, hits) }] }] }),
    });
    const data = await r.json();
    reply.classList.remove("wait");
    if (r.ok) {
      reply.textContent = (data.candidates?.[0]?.content?.parts || []).map((p) => p.text || "").join("");
      if (hits.length) cites(hits);
    } else {
      reply.classList.add("error");
      reply.textContent = `Gemini answered ${r.status}: ${data.error?.message || ""}`;
    }
  } catch (err) {
    reply.classList.remove("wait");
    reply.classList.add("error");
    reply.textContent = `Could not reach Gemini: ${err.message}`;
  }
});
