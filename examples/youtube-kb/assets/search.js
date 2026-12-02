// Client-side search for the built site. Plain JavaScript: no library, no CDN, and every request is a relative path into
// the site: the search index, and the quote shard for the query's first letters when the site has one (search/<key>.json,
// written at deploy time; README.md, "Quote shards"). Without a shard the search is page search over the index alone.
// Results are built from text nodes only: no HTML is ever parsed from a string.
(function () {
  "use strict";
  var form = document.getElementById("search");
  var input = document.getElementById("search-input");
  var list = document.getElementById("search-results");
  if (!form || !input || !list) {
    return;
  }
  var root = form.getAttribute("data-root") || "";
  var pages = null;
  var shards = {};
  var run = 0;
  var SNIPPET_CHARS = 300;
  var VIDEO_PREFIXES = ["https://www.youtube.com/", "https://youtu.be/"];

  function load() {
    if (pages) {
      return Promise.resolve(pages);
    }
    return fetch(root + "search-index.json")
      .then(function (response) { return response.json(); })
      .then(function (index) { pages = index.pages; return pages; });
  }

  // The search words of a text, normalised the way the build normalises them: ASCII letters and digits, lowercase.
  function words(text) {
    return String(text).normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
  }

  // The shard a word is filed under: its first two letters, or its one letter; null for a word that starts with no letter.
  function shardKey(term) {
    var head = term.slice(0, 2);
    var key = /^[a-z]{2}$/.test(head) ? head : term.slice(0, 1);
    return /^[a-z]{1,2}$/.test(key) ? key : null;
  }

  // The entries of one shard, fetched the first time a query needs it. A missing shard (404) is not an error: it is null.
  function loadShard(key) {
    if (!shards[key]) {
      shards[key] = fetch(root + "search/" + key + ".json")
        .then(function (response) {
          if (!response.ok) {
            return null;
          }
          return response.json().then(function (entries) { return Array.isArray(entries) ? entries : null; });
        })
        .catch(function () { return null; });
    }
    return shards[key];
  }

  // Every query word must start some word of the snippet.
  function matchesAll(snippetWords, terms) {
    return terms.every(function (term) {
      return snippetWords.some(function (word) { return word.indexOf(term) === 0; });
    });
  }

  // Entries that match and that may be shown: a snippet of 1 to 300 characters, whole seconds, and a link to YouTube only.
  function quoteMatches(entries, terms) {
    return entries.filter(function (entry) {
      if (!entry || typeof entry.s !== "string" || entry.s.length === 0 || [...entry.s].length > SNIPPET_CHARS) {
        return false;
      }
      if (typeof entry.t !== "number" || Math.floor(entry.t) !== entry.t || entry.t < 0) {
        return false;
      }
      if (typeof entry.u !== "string" || !VIDEO_PREFIXES.some(function (prefix) { return entry.u.indexOf(prefix) === 0; })) {
        return false;
      }
      return matchesAll(words(entry.s), terms);
    });
  }

  // 0:09 or 1:02:03.
  function clock(seconds) {
    var hours = Math.floor(seconds / 3600);
    var minutes = Math.floor((seconds % 3600) / 60);
    var secs = seconds % 60;
    var pad = function (n) { return (n < 10 ? "0" : "") + n; };
    return hours > 0 ? hours + ":" + pad(minutes) + ":" + pad(secs) : minutes + ":" + pad(secs);
  }

  // A page matches when every term appears somewhere in it; a term in the title counts three times.
  function score(page, terms) {
    var fields = [page.title, page.description, page.tags.join(" "), page.channel, page.text].join(" ").toLowerCase();
    var title = page.title.toLowerCase();
    var total = 0;
    for (var i = 0; i < terms.length; i++) {
      if (fields.indexOf(terms[i]) === -1) {
        return 0;
      }
      total += title.indexOf(terms[i]) === -1 ? 1 : 3;
    }
    return total;
  }

  function showPages(matches) {
    list.textContent = "";
    matches.slice(0, 20).forEach(function (page) {
      var item = document.createElement("li");
      var link = document.createElement("a");
      link.textContent = page.title;
      link.href = root + page.path;
      item.appendChild(link);
      list.appendChild(item);
    });
    list.hidden = matches.length === 0;
  }

  function showQuotes(entries) {
    list.textContent = "";
    entries.slice(0, 20).forEach(function (entry) {
      var item = document.createElement("li");
      var quote = document.createElement("span");
      quote.textContent = "“" + entry.s + "”";
      var where = document.createElement("span");
      where.textContent = " " + clock(entry.t) + (typeof entry.c === "string" && entry.c ? " · " + entry.c : "") + " ";
      var link = document.createElement("a");
      link.textContent = "Watch at " + clock(entry.t);
      link.href = entry.u;
      link.rel = "noopener";
      item.appendChild(quote);
      item.appendChild(where);
      item.appendChild(link);
      list.appendChild(item);
    });
    list.hidden = entries.length === 0;
  }

  function pageSearch(terms, current) {
    return load().then(function (all) {
      if (current !== run) {
        return;
      }
      var scored = [];
      all.forEach(function (page) {
        var s = score(page, terms);
        if (s > 0) {
          scored.push({ page: page, score: s });
        }
      });
      scored.sort(function (a, b) {
        return b.score - a.score || (a.page.title < b.page.title ? -1 : 1);
      });
      showPages(scored.map(function (entry) { return entry.page; }));
    });
  }

  function search() {
    var current = ++run;
    var pageTerms = input.value.toLowerCase().split(/\s+/).filter(Boolean);
    var quoteTerms = words(input.value);
    if (pageTerms.length === 0) {
      showPages([]);
      return;
    }
    var key = quoteTerms.length > 0 ? shardKey(quoteTerms[0]) : null;
    var shard = key === null ? Promise.resolve(null) : loadShard(key);
    shard.then(function (entries) {
      if (current !== run) {
        return null;
      }
      var found = entries ? quoteMatches(entries, quoteTerms) : [];
      if (found.length > 0) {
        showQuotes(found);
        return null;
      }
      return pageSearch(pageTerms, current);
    }).catch(function () {
      if (current === run) {
        showPages([]);
      }
    });
  }

  input.addEventListener("input", search);
  form.addEventListener("submit", function (event) {
    event.preventDefault();
    search();
  });
})();
