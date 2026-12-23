(function (root, factory) {
  const core = factory();
  if (typeof module !== "undefined" && module.exports) module.exports = core;
  else root.HWMGWatchlistCore = core;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const columns = ["saved_id", "saved_kind", "title", "release_year", "format", "pair_id", "pair_title", "paired_with_title", "paired_with_saved", "era", "depicted_period", "historical_event", "accuracy_tier", "what_it_gets_right", "what_it_invents", "disputed_note", "book_title", "book_author", "book_year", "book_relation", "book_isbn13", "book_amazon_url", "site_link"];
  const idPattern = /^(?:hw:[a-z0-9:-]{1,80}|P\d{1,4})$/;
  const trimASCII = s => s.replace(/^[\t\n\f\r ]+|[\t\n\f\r ]+$/g, "");
  const amazonOk = url => typeof url === "string" && /^https:\/\/www\.amazon\.com\//.test(url) && /\?tag=YOURTAG-20$/.test(url) && !/happyhousew[0]c/.test(url);

  function catalog(data, extended) {
    const films = data.films || [], pairs = data.pairs || [], titles = (extended && extended.titles) || [];
    const ids = [...films.map(f => f.film_id), ...pairs.map(p => p.pair_id), ...titles.map(f => f.film_id)];
    return {films, pairs, titles, ids, allowed: new Set(ids)};
  }

  function parseHash(hash, data, extended, archiveFailed) {
    if (!hash.startsWith("#saved=")) return {share: false};
    const result = {share: true, tooLong: hash.length > 16000, valid: [], unknown: 0, invalid: 0, empty: 0, overflow: 0, unchecked: 0, counts: {films: 0, pairs: 0, extended: 0}};
    if (result.tooLong) return result;
    const c = catalog(data, extended), found = new Set(), tokens = hash.slice(7).split(",");
    result.overflow = Math.max(0, tokens.length - 1000);
    for (const raw of tokens.slice(0, 1000)) {
      let token;
      try { token = trimASCII(decodeURIComponent(raw)); } catch (_) { result.invalid++; continue; }
      if (!token) { result.empty++; continue; }
      if (!idPattern.test(token)) { result.invalid++; continue; }
      if (c.allowed.has(token)) found.add(token);
      else if (archiveFailed && token.startsWith("hw:")) result.unchecked++;
      else result.unknown++;
    }
    result.valid = c.ids.filter(id => found.has(id));
    result.counts.films = c.films.filter(f => found.has(f.film_id)).length;
    result.counts.pairs = c.pairs.filter(p => found.has(p.pair_id)).length;
    result.counts.extended = c.titles.filter(f => found.has(f.film_id)).length;
    return result;
  }

  function shareLink(base, selected, data, extended) {
    const c = catalog(data, extended), chosen = new Set(selected);
    const ids = c.ids.filter(id => chosen.has(id));
    const u = new URL(base), hash = "#saved=" + ids.join(",");
    return {url: u.origin + u.pathname + hash, ids, tooLong: hash.length > 16000, skipped: [...chosen].filter(id => !c.allowed.has(id)).length};
  }

  function year(y) {
    if (y === "" || y == null) return "Undated";
    const n = Number(y);
    return Number.isNaN(n) ? String(y) : n < 0 ? Math.abs(n) + " BCE" : String(n);
  }
  function period(f) {
    if (f.year_depicted_start === "" || f.year_depicted_start == null) return "Undated";
    const start = year(f.year_depicted_start);
    return f.year_depicted_end !== "" && f.year_depicted_end != null && String(f.year_depicted_end) !== String(f.year_depicted_start) ? start + "–" + year(f.year_depicted_end) : start;
  }

  function model(selected, data, extended) {
    const c = catalog(data, extended), chosen = new Set(selected), films = new Map(c.films.map(f => [f.film_id, f]));
    const doubles = [], singles = [], standalone = [], grouped = new Set();
    for (const p of c.pairs) {
      const a = films.get(p.film_a_id), b = films.get(p.film_b_id);
      if (!a || !b) continue;
      if (chosen.has(p.pair_id) || (chosen.has(a.film_id) && chosen.has(b.film_id))) {
        doubles.push({pair: p, films: [a, b]});
        grouped.add(a.film_id); grouped.add(b.film_id);
      }
    }
    for (const f of c.films) if (chosen.has(f.film_id) && !grouped.has(f.film_id)) singles.push({film: f, counterpart: films.get(f.paired_film_id) || null});
    for (const f of c.titles) if (chosen.has(f.film_id)) standalone.push({film: f});
    return {doubles, singles, standalone, skipped: [...chosen].filter(id => !c.allowed.has(id)).length, count: [...chosen].filter(id => c.allowed.has(id)).length};
  }

  function csvSafe(value) {
    const s = String(value == null ? "" : value);
    return /^[\t\r\n]|^\s*[=+\-@＝＋－＠\t\r\n]/u.test(s) ? "'" + s : s;
  }
  function csv(selected, data, extended) {
    const c = catalog(data, extended), chosen = new Set(selected);
    const filmMap = new Map(c.films.map(f => [f.film_id, f]));
    const pairMap = new Map(c.pairs.map(p => [p.pair_id, p]));
    const rows = [];
    const emitted = new Set(), inPair = new Set();
    for (const p of c.pairs) if (chosen.has(p.pair_id)) { inPair.add(p.film_a_id); inPair.add(p.film_b_id); }
    function add(id, kind, f) {
      if (emitted.has(f.film_id)) return;
      emitted.add(f.film_id);
      const p = pairMap.get(f.pair_id), other = filmMap.get(f.paired_film_id);
      const row = { ...f, saved_id: id, saved_kind: kind, pair_title: p ? p.pair_title : "", paired_with_title: other ? other.title : "", paired_with_saved: other ? String(chosen.has(other.film_id) || chosen.has(f.pair_id)) : "", depicted_period: period(f), book_amazon_url: amazonOk(f.book_amazon_url) ? f.book_amazon_url : "", site_link: kind === "extended_archive" ? "" : "https://historymoviearchive.com/#film=" + f.film_id };
      rows.push(columns.map(k => '"' + csvSafe(row[k]).replace(/"/g, '""') + '"').join(","));
    }
    for (const f of c.films) if (chosen.has(f.film_id) && !inPair.has(f.film_id)) add(f.film_id, "paired_film", f);
    for (const p of c.pairs) if (chosen.has(p.pair_id)) for (const id of [p.film_a_id, p.film_b_id]) if (filmMap.has(id)) add(p.pair_id, "double_feature", filmMap.get(id));
    for (const f of c.titles) if (chosen.has(f.film_id)) add(f.film_id, "extended_archive", f);
    return "\ufeff" + [columns.map(k => '"' + k + '"').join(","), ...rows].join("\r\n") + "\r\n";
  }

  function mdEscape(value) {
    return String(value == null ? "" : value).replace(/[\r\n]+/g, " ").replace(/[\\[\]*_<>`|]/g, "\\$&");
  }
  function markdown(selected, data, extended) {
    const m = model(selected, data, extended), lines = ["# Read the Book, Watch the Film: Study Syllabus", ""];
    function film(f) {
      let book = f.book_title ? "*" + mdEscape(f.book_title) + "* by " + mdEscape(f.book_author) + (f.book_year ? " (" + mdEscape(f.book_year) + ")" : "") : "Companion book not yet listed.";
      if (f.book_title && amazonOk(f.book_amazon_url)) book += " (" + f.book_amazon_url + ")";
      return "- " + mdEscape(f.title) + " (" + mdEscape(f.release_year) + ") · " + mdEscape(period(f)) + " · " + mdEscape(f.accuracy_tier) + " · " + mdEscape(f.what_it_gets_right) + " · " + book;
    }
    if (m.doubles.length) {
      lines.push("## Double features", "");
      for (const group of m.doubles) lines.push("### " + mdEscape(group.pair.pair_id) + " · " + mdEscape(group.pair.pair_title), "", mdEscape(group.pair.pairing_question), ...group.films.map(film), "");
    }
    if (m.singles.length) {
      lines.push("## Paired films saved singly", "");
      for (const item of m.singles) lines.push(film(item.film), item.counterpart ? "  Pairs with: " + mdEscape(item.counterpart.title) + " (" + mdEscape(item.counterpart.release_year) + ") (not saved)" : "", "");
    }
    if (m.standalone.length) {
      lines.push("## Extended Archive · standalone", "");
      for (const item of m.standalone) lines.push(film(item.film));
    }
    if (lines.some(line => line.includes("?tag=YOURTAG-20"))) lines.splice(2, 0, "As an Amazon Associate, this site may earn from qualifying purchases.", "");
    return lines.join("\n") + "\n";
  }
  return {catalog, parseHash, shareLink, year, period, model, csvSafe, csv, mdEscape, markdown, amazonOk, columns};
});
