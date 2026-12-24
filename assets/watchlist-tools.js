(function () {
  "use strict";
  const core = window.HWMGWatchlistCore;
  const toolbar = document.createElement("section");
  toolbar.id = "wlTools";
  toolbar.setAttribute("aria-label", "Saved list sharing and export");
  const count = document.createElement("span");
  const status = document.createElement("p");
  status.setAttribute("aria-live", "polite");
  status.className = "wl-status";
  toolbar.append(count);
  const buttons = {};
  for (const [key, label] of [["share", "Copy Share Link"], ["syllabus", "Study Syllabus"], ["csv", "Download CSV"], ["copy", "Copy Markdown"], ["markdown", "Download Markdown"]]) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "btn"; b.textContent = label;
    buttons[key] = b; toolbar.append(b);
  }
  toolbar.append(status);
  document.getElementById("filterBar").after(toolbar);

  const importDlg = document.createElement("dialog");
  importDlg.id = "wlImportDlg";
  importDlg.setAttribute("aria-labelledby", "wlImportTitle");
  const syllabusDlg = document.createElement("dialog");
  syllabusDlg.id = "wlSyllabusDlg";
  syllabusDlg.setAttribute("aria-labelledby", "wlSyllabusTitle");
  document.body.append(importDlg, syllabusDlg);
  let archivePromise, importHash = "", previousFocus = null, serial = 0;

  function element(tag, text, cls) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  }
  function button(label, action) {
    const b = element("button", label, "btn");
    b.type = "button"; b.addEventListener("click", action);
    return b;
  }
  function updateToolbar() {
    count.textContent = "Saved: " + saved.size + (LS.failed ? " (not saved: browser storage is full or blocked)" : "");
    Object.values(buttons).forEach(b => { b.disabled = saved.size === 0; });
    if (!saved.size) status.textContent = "Save an item to use sharing and export.";
    else if (status.textContent === "Save an item to use sharing and export.") status.textContent = "";
  }
  document.body.addEventListener("click", e => {
    if (e.target.closest("[data-save]")) updateToolbar();
  });
  updateToolbar();
  window.addEventListener("storage", e => { if (e.key === "hwmg.saved" || e.key === null) updateToolbar(); });

  async function archive() {
    if (EA && Array.isArray(EA.titles)) return EA;
    if (!archivePromise) {
      archivePromise = fetch("extended_archive.json", {cache: "no-cache"}).then(response => {
        if (!response.ok) throw new Error("Archive unavailable");
        return response.json();
      }).then(data => {
        if (!data || !Array.isArray(data.titles)) throw new Error("Invalid archive");
        return data;
      }).catch(() => { archivePromise = null; return null; });
    }
    return archivePromise;
  }
  async function resolveArchive(ids) {
    const known = core.catalog(DATA, null).allowed;
    return ids.some(id => typeof id === "string" && id.startsWith("hw:") && !known.has(id)) ? archive() : EA;
  }
  function reportSkipped(n, failed) {
    return (n ? " " + n + " saved entries were left out." : "") + (failed ? " The Extended Archive could not be loaded." : "");
  }
  async function selection() {
    const ext = await resolveArchive([...saved]);
    const result = core.shareLink(location.href, saved, DATA, ext);
    return {ext, result, failed: !ext && [...saved].some(id => typeof id === "string" && id.startsWith("hw:") && !core.catalog(DATA, null).allowed.has(id))};
  }
  function restoreFocus() {
    if (previousFocus && previousFocus.isConnected) previousFocus.focus();
    previousFocus = null;
  }
  function openDialog(dialog) {
    previousFocus = document.activeElement;
    dialog.showModal();
    const first = dialog.querySelector("button");
    if (first) first.focus();
  }
  function clearSharedHash() {
    if (location.hash === importHash && location.hash.startsWith("#saved=")) history.replaceState(null, "", location.href.split("#")[0]);
    importHash = "";
  }
  importDlg.addEventListener("close", () => { clearSharedHash(); restoreFocus(); });
  // PR #86 print lifecycle: "wl-printing" is set ONLY while the syllabus Print action runs,
  // never when the syllabus dialog merely opens, so normal whole-page printing is unaffected.
  // PR #89: every cleanup is bound to the active print attempt (monotonically increasing
  // activePrintId). There is no zero-delay timer: window.print() may return before print media
  // becomes active, so an attempt that has not started rendering stays active until
  // afterprint, until print media is entered and then left, until the dialog closes/cancels,
  // or until a bounded fallback timeout for that attempt.
  let syllabusPrintActive = false;
  let activePrintId = 0;
  let attemptSawBeforePrint = false; // beforeprint fired for the active attempt
  let attemptEnteredMedia = false;   // print media observed active during the active attempt
  let attemptTimer = null;
  const PRINT_START_GRACE_MS = 10000;  // print() returned, rendering never observed to start
  const PRINT_WATCH_INTERVAL_MS = 250;
  const STALE_AFTERPRINT_WINDOW_MS = 60000;

  function printMediaActive() {
    try { return !!(window.matchMedia && window.matchMedia("print").matches); } catch (e) { return false; }
  }
  function clearAttemptTimer() {
    if (attemptTimer !== null) { clearInterval(attemptTimer); attemptTimer = null; }
  }
  // MVHC-132 (Copilot spot-check): afterprint events carry no attempt id, so print()
  // calls are matched to afterprint events in call order. Every syllabus print() call gets
  // one entry here; an afterprint settles the oldest entry still awaiting one. An attempt
  // that ends without its afterprint (fallback timeout, leaving print media, dialog
  // close/cancel) keeps its entry as "ended", so a later stale afterprint for it settles
  // that old entry instead of ending a newer attempt.
  const printCalls = []; // {attemptId, state: null | "ended" | "afterprint", endedAt}
  function settleCallWithoutAfterprint(attemptId) {
    for (const c of printCalls) {
      if (c.attemptId === attemptId && !c.state) { c.state = "ended"; c.endedAt = Date.now(); return; }
    }
  }
  // Ends the active attempt. With an attemptId, a stale callback from an earlier attempt is ignored.
  function endSyllabusPrint(attemptId, viaAfterprint) {
    if (typeof attemptId === "number" && attemptId !== activePrintId) return;
    if (!viaAfterprint && syllabusPrintActive) settleCallWithoutAfterprint(activePrintId);
    clearAttemptTimer();
    syllabusPrintActive = false;
    attemptSawBeforePrint = false;
    attemptEnteredMedia = false;
    document.body.classList.remove("wl-printing");
  }
  // Polls this attempt's print-media state (matchMedia change events can be delivered late or
  // coalesced, so the state is read directly). Marks media entry, ends the attempt once media
  // was entered and left again, and applies the bounded start grace if rendering never starts.
  function startAttemptWatch(attemptId) {
    clearAttemptTimer();
    const startedAt = Date.now();
    attemptTimer = setInterval(() => {
      if (attemptId !== activePrintId || !syllabusPrintActive) { clearAttemptTimer(); return; } // stale attempt
      if (printMediaActive()) { attemptEnteredMedia = true; return; }
      if (attemptEnteredMedia) { endSyllabusPrint(attemptId); return; } // entered print media, now left it
      if (Date.now() - startedAt >= PRINT_START_GRACE_MS) endSyllabusPrint(attemptId); // rendering never started
    }, PRINT_WATCH_INTERVAL_MS);
  }
  function printSyllabus() {
    if (!syllabusDlg.open) return;
    // New attempt: invalidate any earlier attempt and cancel its pending timer.
    clearAttemptTimer();
    activePrintId += 1;
    const attemptId = activePrintId;
    syllabusPrintActive = true;
    attemptSawBeforePrint = false;
    attemptEnteredMedia = printMediaActive();
    document.body.classList.add("wl-printing");
    let returned = false;
    const call = { attemptId, state: null, endedAt: 0, sawBefore: false };
    printCalls.push(call);
    try {
      window.print();
      returned = true;
    } finally {
      if (attemptId !== activePrintId) {
        // Superseded while print() ran (e.g. dialog closed): leave the newer state alone.
      } else if (!returned) {
        printCalls.splice(printCalls.indexOf(call), 1); // threw: no afterprint will follow
        endSyllabusPrint(attemptId); // window.print() threw
      } else if (syllabusPrintActive) {
        // Blocking browsers return after the dialog closes (afterprint already cleared it).
        // Otherwise keep wl-printing until this attempt's lifecycle ends or its fallback fires.
        startAttemptWatch(attemptId);
      }
    }
  }
  window.addEventListener("beforeprint", () => {
    // Attribute beforeprint to the newest print() call still awaiting its afterprint.
    for (let i = printCalls.length - 1; i >= 0; i--) {
      if (printCalls[i].state !== "afterprint") { printCalls[i].sawBefore = true; break; }
    }
    if (!syllabusPrintActive) return;
    attemptSawBeforePrint = true;
    if (printMediaActive()) attemptEnteredMedia = true;
  });
  window.addEventListener("afterprint", () => {
    const now = Date.now();
    for (let i = printCalls.length - 1; i >= 0; i--) {
      const c = printCalls[i];
      if (c.attemptId === activePrintId && syllabusPrintActive) continue;
      // Completed calls of inactive attempts are finished business.
      if (c.state === "afterprint") printCalls.splice(i, 1);
      // A call that ended without afterprint and never produced one within the window is
      // treated as never going to, so it cannot absorb a later attempt's real completion.
      else if (c.state === "ended" && now - c.endedAt > STALE_AFTERPRINT_WINDOW_MS) printCalls.splice(i, 1);
    }
    // Which print() call does this afterprint finish? In order of preference:
    //  1. the oldest call whose attempt already ended without afterprint (late stale one);
    //  2. the oldest call that started rendering (saw beforeprint) and awaits afterprint;
    //  3. the oldest call still awaiting afterprint.
    // A newer print() call supersedes an earlier one that never started rendering, so such
    // an earlier call does not claim the newer attempt's own afterprint (race test R3).
    const awaiting = c => c.state !== "afterprint";
    const call = printCalls.find(c => c.state === "ended")
      || printCalls.find(c => awaiting(c) && c.sawBefore)
      || printCalls.find(awaiting);
    if (call) call.state = "afterprint";
    if (!syllabusPrintActive) return;
    if (!call) return; // afterprint with no outstanding syllabus print() (e.g. normal page print)
    if (call.attemptId !== activePrintId) return; // stale completion of an earlier attempt
    endSyllabusPrint(activePrintId, true);
  });
  if (window.matchMedia) {
    const printMedia = window.matchMedia("print");
    const onPrintChange = event => {
      if (!syllabusPrintActive) return;
      if (event.matches) { attemptEnteredMedia = true; return; }
      // Leaving print media ends the attempt only if this attempt actually entered it.
      if (attemptEnteredMedia) endSyllabusPrint(activePrintId);
    };
    if (printMedia.addEventListener) printMedia.addEventListener("change", onPrintChange);
    else if (printMedia.addListener) printMedia.addListener(onPrintChange);
  }
  // Dialog close / cancel (Escape) invalidate the active attempt so late callbacks are stale.
  // End first so the ending attempt's own print() call is the one marked settled.
  function endAndInvalidate() { endSyllabusPrint(); activePrintId += 1; }
  syllabusDlg.addEventListener("close", () => { endAndInvalidate(); restoreFocus(); });
  syllabusDlg.addEventListener("cancel", endAndInvalidate);

  async function checkHash() {
    const hash = location.hash;
    const sequence = ++serial;
    if (!hash.startsWith("#saved=")) {
      if (importDlg.open) { importHash = ""; importDlg.close(); }
      return;
    }
    let preliminary = core.parseHash(hash, DATA, null, false);
    let ext = null;
    if (!preliminary.tooLong && preliminary.unknown) {
      const tokens = hash.slice(7).split(",").slice(0, 1000).map(raw => {
        try { return decodeURIComponent(raw).trim(); } catch (_) { return ""; }
      });
      if (tokens.some(id => id.startsWith("hw:") && !core.catalog(DATA, null).allowed.has(id))) ext = await archive();
    }
    // Replace must never drop saved Extended Archive titles that could not be checked.
    const outsideCore = id => typeof id === "string" && id.startsWith("hw:") && !core.catalog(DATA, null).allowed.has(id);
    let savedUnchecked = false;
    if (!ext && !preliminary.tooLong && [...saved].some(outsideCore)) { ext = await archive(); savedUnchecked = !ext; }
    if (sequence !== serial || location.hash !== hash) return;
    const parsed = core.parseHash(hash, DATA, ext, !ext && preliminary.unknown > 0);
    importHash = hash;
    importDlg.replaceChildren();
    const title = element("h2", "Import shared list");
    title.id = "wlImportTitle"; importDlg.append(title);
    if (parsed.tooLong) importDlg.append(element("p", "This shared list is too long to import. Ask the sender to share a shorter list."));
    else {
      const c = parsed.counts;
      importDlg.append(element("p", "Someone shared a Saved list with " + parsed.valid.length + " titles (" + c.films + " paired films, " + c.pairs + " double features, " + c.extended + " Extended Archive titles)."));
      importDlg.append(element("p", parsed.unknown + " entries were not recognized and were skipped; " + parsed.invalid + " invalid, " + parsed.empty + " empty, and " + parsed.overflow + " over the limit."));
      if (parsed.unchecked) importDlg.append(element("p", parsed.unchecked + " entries could not be checked because the Extended Archive did not load."));
      const incoming = new Set(parsed.valid);
      importDlg.append(element("p", "Replacing would remove " + [...saved].filter(id => !incoming.has(id)).length + " currently saved items."));
      if (parsed.valid.length) {
        const noReplace = parsed.unchecked > 0 || savedUnchecked;
        function apply(replace) {
          if (location.hash !== hash) {
            status.textContent = "That shared list is no longer open. Nothing changed.";
            importDlg.close();
            return;
          }
          if (replace && noReplace) return;
          if (replace) saved.clear();
          parsed.valid.forEach(id => saved.add(id));
          const stored = LS.set("hwmg.saved", [...saved]);
          render();
          updateToolbar();
          status.textContent = parsed.valid.length + (replace ? " titles imported" : " titles merged") + (stored ? "." : " for this visit only. Your browser could not save the list (storage is full or blocked).");
          importDlg.close();
        }
        const replaceButton = button("Replace my Saved list", () => apply(true));
        if (noReplace) {
          replaceButton.disabled = true;
          importDlg.append(element("p", "Replace is turned off because the Extended Archive did not load, so your saved titles cannot all be checked. Merge keeps everything you have. Reload the page to try Replace again."));
        }
        importDlg.append(button("Merge into my Saved list", () => apply(false)), replaceButton);
      }
    }
    importDlg.append(button(parsed.valid.length ? "Cancel" : "Close", () => importDlg.close()));
    if (!importDlg.open) openDialog(importDlg);
    else importDlg.querySelector("button").focus();
  }
  window.addEventListener("hashchange", checkHash);
  checkHash();

  async function copy(value) {
    const opener = document.activeElement;
    const clearManual = () => toolbar.querySelectorAll(".wl-manual-copy").forEach(node => node.remove());
    try { if (navigator.clipboard && navigator.clipboard.writeText) { await navigator.clipboard.writeText(value); clearManual(); return true; } } catch (_) {}
    clearManual();
    const textarea = element("textarea");
    textarea.value = value; textarea.setAttribute("readonly", ""); textarea.className = "wl-copy-fallback";
    document.body.append(textarea); textarea.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (_) {}
    if (ok) { textarea.remove(); if (opener && opener.isConnected) opener.focus(); }
    else {
      textarea.className = "wl-manual-copy"; textarea.setAttribute("aria-label", "Text to copy manually (press Escape to close)");
      textarea.addEventListener("keydown", e => { if (e.key === "Escape") { e.preventDefault(); textarea.remove(); if (opener && opener.isConnected) opener.focus(); } });
      toolbar.append(textarea); textarea.focus(); textarea.select();
    }
    return ok;
  }
  function download(content, extension, mime) {
    const url = URL.createObjectURL(new Blob([content], {type: mime}));
    const a = document.createElement("a");
    a.href = url; a.download = "history-war-saved-list-" + new Date().toISOString().slice(0, 10) + "." + extension;
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  buttons.share.addEventListener("click", async () => {
    const {result, failed} = await selection();
    if (!result.ids.length) { status.textContent = "No recognized saved items to share." + reportSkipped(result.skipped, failed); return; }
    if (result.tooLong) { status.textContent = "This list is too long to share as a link. Download CSV or Markdown instead."; return; }
    const ok = await copy(result.url);
    status.textContent = (ok ? "Link copied." : "Copy the link from the text box.") + " Anyone you send it to can see the titles on your list." + reportSkipped(result.skipped, failed) + (result.url.length > 2000 ? " This link is longer than 2,000 characters and may be truncated by some apps." : "");
  });
  for (const key of ["csv", "copy", "markdown"]) buttons[key].addEventListener("click", async () => {
    const {ext, result, failed} = await selection();
    if (!result.ids.length) { status.textContent = "No recognized saved items to export." + reportSkipped(result.skipped, failed); return; }
    if (key === "csv") download(core.csv(saved, DATA, ext), "csv", "text/csv;charset=utf-8");
    else {
      const text = core.markdown(saved, DATA, ext);
      if (key === "copy") {
        const ok = await copy(text);
        status.textContent = (ok ? "Markdown copied." : "Copy the Markdown from the text box.") + reportSkipped(result.skipped, failed);
        return;
      }
      download(text, "md", "text/markdown;charset=utf-8");
    }
    status.textContent = "Download started." + (key === "csv" ? " Each film is listed once." : "") + reportSkipped(result.skipped, failed);
  });

  function filmEntry(f, label) {
    const article = element("article", null, "wl-entry");
    if (label) article.append(element("strong", label));
    article.append(element("h4", f.title + " (" + f.release_year + ") · " + f.format));
    for (const [name, value] of [["Depicted", (f.era || "") + " · " + core.period(f)], ["Historical event", f.historical_event], ["Historical accuracy", f.accuracy_tier], ["What it gets right", f.what_it_gets_right], ["What it invents or changes", f.what_it_invents], ["Where historians disagree", f.disputed_note]]) {
      if (value) article.append(element("p", name + ": " + value));
    }
    if (f.book_title) {
      article.append(element("p", "Read the book: " + [f.book_title, f.book_author, f.book_year, f.book_relation, f.book_isbn13 ? "ISBN-13: " + f.book_isbn13 : ""].filter(Boolean).join(" · ")));
      if (core.amazonOk(f.book_amazon_url)) {
        const p = element("p"), a = element("a", f.book_amazon_url);
        a.href = f.book_amazon_url; a.rel = "noopener sponsored"; p.append(a); article.append(p);
      }
    } else article.append(element("p", "Companion book not yet listed."));
    return article;
  }
  buttons.syllabus.addEventListener("click", async () => {
    const {ext, result, failed} = await selection();
    const m = core.model(saved, DATA, ext);
    if (!m.count) { status.textContent = "No recognized saved items for the syllabus." + reportSkipped(result.skipped, failed); return; }
    syllabusDlg.replaceChildren();
    const heading = element("h2", "Read the Book, Watch the Film: Study Syllabus");
    heading.id = "wlSyllabusTitle"; syllabusDlg.append(heading);
    syllabusDlg.append(element("p", "The History & War Movie Guide · historymoviearchive.com"), element("p", m.count + " saved items." + reportSkipped(m.skipped, failed)));
    if ([...m.doubles.flatMap(g => g.films), ...m.singles.map(g => g.film), ...m.standalone.map(g => g.film)].some(f => core.amazonOk(f.book_amazon_url))) syllabusDlg.append(element("p", "As an Amazon Associate, this site may earn from qualifying purchases."));
    const actions = element("div", null, "wl-actions");
    actions.append(button("Print / Save as PDF", printSyllabus), button("Close", () => syllabusDlg.close()));
    syllabusDlg.append(actions);
    if (m.doubles.length) {
      syllabusDlg.append(element("h3", "Double features"));
      for (const g of m.doubles) {
        syllabusDlg.append(element("h3", g.pair.pair_id + " · " + g.pair.pair_title), element("p", g.pair.pairing_question));
        syllabusDlg.append(filmEntry(g.films[0], "Watch first"), filmEntry(g.films[1], "Then watch"));
      }
    }
    if (m.singles.length) {
      syllabusDlg.append(element("h3", "Paired films saved singly"));
      for (const item of m.singles) {
        const entry = filmEntry(item.film);
        if (item.counterpart) entry.append(element("p", "Pairs with: " + item.counterpart.title + " (" + item.counterpart.release_year + ") · not saved"));
        syllabusDlg.append(entry);
      }
    }
    if (m.standalone.length) {
      syllabusDlg.append(element("h3", "Extended Archive · standalone"));
      for (const item of m.standalone) syllabusDlg.append(filmEntry(item.film));
    }
    endAndInvalidate();
    try {
      openDialog(syllabusDlg);
    } catch (error) {
      endAndInvalidate();
      throw error;
    }
  });
})();
