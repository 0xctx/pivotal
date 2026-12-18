// The guestbook: reads notes from Supabase (or demo.json) and adds one, writing them as text, never as HTML.
import { CONFIG } from "./config.js";

const rows = document.getElementById("rows");
const status = document.getElementById("status");
const form = document.getElementById("sign");
const api = CONFIG.url ? `${CONFIG.url}/rest/v1/guestbook` : "";
const headers = { apikey: CONFIG.key, "Content-Type": "application/json" };

function note(n) {
  const li = document.createElement("li");
  const who = document.createElement("strong");
  who.textContent = String(n.name ?? "");
  const when = document.createElement("small");
  when.textContent = ` ${String(n.created_at ?? "").slice(0, 10)}`;
  const text = document.createElement("p");
  text.textContent = String(n.message ?? "");
  li.append(who, when, text);
  return li;
}

function show(notes) {
  rows.replaceChildren(...notes.slice(0, 50).map(note));
  if (!notes.length) {
    const li = document.createElement("li");
    li.textContent = "No notes yet: be the first.";
    rows.append(li);
  }
}

async function load() {
  const url = api ? `${api}?select=name,message,created_at&order=created_at.desc&limit=50` : "demo.json";
  try {
    const r = await fetch(url, api ? { headers } : {});
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const data = await r.json();
    show(Array.isArray(data) ? data : []);
  } catch (e) {
    status.textContent = `Could not read the notes: ${e.message}`;
  }
}

form.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const name = document.getElementById("name").value.trim();
  const message = document.getElementById("message").value.trim();
  if (!api) {
    status.textContent = "Demo mode: fill in site.toml to keep notes in your Supabase project.";
    return;
  }
  if (name.length < 1 || name.length > 40 || message.length < 1 || message.length > 280) {
    status.textContent = "A name of 1 to 40 characters and a note of 1 to 280, please.";
    return;
  }
  const r = await fetch(api, { method: "POST", headers: { ...headers, Prefer: "return=minimal" },
    body: JSON.stringify({ name, message }) });
  status.textContent = r.ok ? "Signed. Thank you!" : `Not saved (HTTP ${r.status}).`;
  if (r.ok) {
    form.reset();
    load();
  }
});

load();
