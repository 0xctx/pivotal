// Search and prompt building for the KB site: BM25 over the static chunks, no server. Pure functions, tested by node.

const UNSPACED = /[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff]/;

// Words of any script; a script that writes no spaces (Thai to Chinese) is cut into pairs of characters.
export function tokens(text) {
  const words = (text.normalize("NFKC").toLowerCase().match(/[\p{L}\p{M}\p{N}]+/gu) || []).filter((t) => t.length > 1);
  return words.flatMap((w) => UNSPACED.test(w) ? Array.from({ length: w.length - 1 }, (_, i) => w.slice(i, i + 2)) : [w]);
}

export function makeIndex(chunks) {
  const docs = chunks.map((c) => tokens(`${c.t} ${c.x}`));
  const df = new Map();
  for (const d of docs) for (const t of new Set(d)) df.set(t, (df.get(t) || 0) + 1);
  const avg = docs.reduce((a, d) => a + d.length, 0) / Math.max(docs.length, 1);
  return { chunks, docs, df, avg };
}

export function search(index, query, k = 8) {
  const q = tokens(query);
  const n = index.docs.length;
  const scored = [];
  index.docs.forEach((d, i) => {
    let s = 0;
    for (const t of q) {
      const tf = d.filter((x) => x === t).length;
      if (!tf) continue;
      const idf = Math.log(1 + (n - (index.df.get(t) || 0) + 0.5) / ((index.df.get(t) || 0) + 0.5));
      s += idf * (tf * 2.2) / (tf + 1.2 * (0.25 + 0.75 * d.length / index.avg));
    }
    if (s > 0) scored.push([s, i]);
  });
  scored.sort((a, b) => b[0] - a[0]);
  return scored.slice(0, k).map(([score, i]) => ({ score, ...index.chunks[i] }));
}

export function prompt(question, hits) {
  const ctx = hits.map((h, i) => `[${i + 1}] ${h.t}\n${h.x}`).join("\n\n");
  return "Answer the question using only the numbered passages. Cite passages like [1]. " +
    "If they do not contain the answer, say so.\n\n" + ctx + "\n\nQuestion: " + question;
}
