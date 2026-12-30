// The lab site's script: the catalog's tier filter, and the playground's streaming chat (URL and key in memory only).
"use strict";
document.addEventListener("DOMContentLoaded", () => {
  const kind = document.getElementById("kind");
  if (kind) {
    kind.addEventListener("change", () => {
      for (const row of document.querySelectorAll("#models tbody tr")) {
        row.hidden = kind.value !== "" && !row.dataset.kind.split(" ").includes(kind.value);
      }
    });
  }
  const form = document.getElementById("chat");
  if (!form) return;
  const out = document.getElementById("out");
  const wait = document.getElementById("wait");
  const send = document.getElementById("send");
  const history = [];
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const url = document.getElementById("url").value.replace(/\/+$/, "");
    const key = document.getElementById("key").value;
    const msg = document.getElementById("msg");
    if (!/^https:\/\/[A-Za-z0-9.-]+$/.test(url)) { out.textContent = "The endpoint is https:// and a host name."; return; }
    history.push({ role: "user", content: msg.value });
    out.textContent += "\n> " + msg.value + "\n";
    msg.value = "";
    let answer = "";
    send.disabled = true;
    wait.textContent = "Waiting for your endpoint. A GPU that was off takes a few minutes to start.";
    try {
      const r = await fetch(url + "/v1/chat/completions", {
        method: "POST", credentials: "omit", referrerPolicy: "no-referrer",
        headers: { "Authorization": "Bearer " + key, "Content-Type": "application/json", "ngrok-skip-browser-warning": "1" },
        body: JSON.stringify({ messages: history, stream: true }),
      });
      if (!r.ok) throw new Error("HTTP " + r.status);
      const reader = r.body.getReader();
      const text = new TextDecoder();
      let buf = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += text.decode(value, { stream: true });
        const lines = buf.split("\n");
        buf = lines.pop();
        for (const line of lines) {
          if (!line.startsWith("data: ") || line === "data: [DONE]") continue;
          const part = JSON.parse(line.slice(6)).choices?.[0]?.delta || {};
          const delta = part.content || "";
          if (delta) wait.textContent = "";
          else if (part.reasoning_content) wait.textContent = "The model is thinking.";
          answer += delta;
          out.textContent += delta;
        }
      }
      if (!answer) throw new Error("the answer was empty");
      out.textContent += "\n";
      history.push({ role: "assistant", content: answer });
    } catch (e) {
      history.pop();
      out.textContent += "(no answer from the endpoint: " + e.message + ". Try again in a minute, or use the notebook link below.)\n";
    }
    send.disabled = false;
    wait.textContent = "";
  });
});
