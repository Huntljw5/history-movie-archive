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
  //
  // PR #20 Round 4 (Dot bridge PR #138 / #141, owner-approved bounded correction): the syllabus
  // is printed from its OWN print document. "Print / Save as PDF" copies the syllabus into a
  // dedicated same-origin iframe and calls print() on that iframe's window. The iframe document
  // always renders the syllabus only, so:
  //   * the main page is never switched into the syllabus print layout: body.wl-printing is no
  //     longer set, and ordinary Ctrl+P / whole-page printing of the main page is unaffected
  //     whatever state an earlier syllabus print is in (R2-B, D-B2 ordinary-print guarantee);
  //   * beforeprint / afterprint / print-media events of a syllabus print are delivered to the
  //     iframe's window, and each attempt owns its iframe, so a late completion from an earlier
  //     attempt can only ever release that earlier attempt's own iframe (High r5049399464,
  //     High r5049399495). No shared queue of untagged completions is kept, so there is no
  //     retention window or cap that could discard an unresolved owner.
  // Syllabus print attempts are serialized: while an attempt is unresolved, another click on
  // "Print / Save as PDF" is declined (status message) instead of superseding it. An attempt ends
  // on its own iframe's afterprint, when print media it entered is left, on dialog close/cancel,
  // when its print() throws, or by the start grace if rendering never starts. Released iframes
  // are kept (hidden, inert) for a bounded grace so a blocking print() that returns after its
  // preview closes is not cut off, then removed; at most PRINT_FRAMES_MAX released iframes stay.
  let syllabusPrintActive = false;
  let activePrintId = 0;
  let activeFrame = null;            // iframe of the unresolved syllabus print attempt
  let attemptSawBeforePrint = false; // beforeprint fired in the active attempt's iframe
  let attemptEnteredMedia = false;   // print media observed active in the active attempt's iframe
  let attemptTimer = null;
  const PRINT_START_GRACE_MS = 10000;  // print() returned, rendering never observed to start
  const PRINT_WATCH_INTERVAL_MS = 250;
  const PRINT_FRAME_RELEASE_MS = 60000; // released iframe kept this long before removal
  const PRINT_FRAMES_MAX = 2;           // released iframes kept at once (oldest removed first)
  const PRINT_FRAME_ID = "wlSyllabusPrintFrame";
  let printFrameSeq = 0;             // Round 5: unique id per attempt (no reused DOM ids)
  const releasedFrames = [];
  // Round 5 (Dot bridge PR #149 gap 1 / #154 priority 2): printing the MAIN page also runs the
  // print lifecycle in its child frames, so an unrelated whole-page print (Ctrl+P, Save as PDF)
  // delivers beforeprint / afterprint and page-wide print-media changes to the syllabus print
  // iframe. Those signals belong to the main-page print, not to the syllabus attempt.
  //
  // Round 6 (Dot bridge #177 issue 4, HIGH): print-state ownership is generation-scoped.
  //   * Every trusted main-window beforeprint opens a new main-page print generation
  //     (parentGen). Each generation records whether its afterprint was seen.
  //   * The delivery window (parentDispatchGen) is tied to the generation that opened it, and
  //     every deferred close carries its own sequence token, so a previously queued
  //     MessageChannel task can never close a later delivery window.
  //   * A main-page print generation ends on its afterprint once the main page is back in
  //     screen media, OR, when that afterprint never arrives, by fallback recovery: once the
  //     main page is back in screen media and the window is visible / focused again, a bounded
  //     fallback timer closes that generation. The fallback never closes a generation while the
  //     main page is still in print media.
  //   * A syllabus attempt remembers the main-page print generation it started in and whether a
  //     main-page print overlapped it. Once overlapped, a trusted child-frame afterprint can no
  //     longer end that attempt, however late it arrives (it may belong to the main-page print);
  //     the attempt then ends on its own print-media exit, on dialog close/cancel, or on a
  //     synthetic (untrusted) completion. Attempts never overlapped keep Round 5 behaviour.
  let parentGen = 0;                 // id of the latest main-page print generation
  let parentOpenGen = 0;             // generation of the main-page print still open (0 = none)
  let parentAfterGen = 0;            // generation whose main-window afterprint was seen
  let parentDispatchGen = 0;         // generation whose lifecycle delivery is in progress (0 = none)
  let parentDispatchSeq = 0;         // token of the latest scheduled delivery-window close
  let parentPrintMedia = false;      // page-wide print media entered during an open main-page print
  let parentFallbackTimer = null;
  let parentFallbackGen = 0;
  const PARENT_FALLBACK_MS = 1500;   // missing main afterprint: close once screen media is back
  let attemptGraceRestart = null;    // restarts the active attempt's start grace
  let attemptParentGen = 0;          // main-page print generation when the active attempt started
  let attemptOverlappedByParent = false; // a main-page print overlapped the active attempt
  // Round 7 (Jeff, Dec 29, 2026: an overlapped attempt must self-recover without Escape/Close):
  //   * attemptOverlapGens: main-page print generations that overlapped the active attempt, each
  //     with the attempt id and whether this frame's trusted afterprint was delivered while that
  //     generation's delivery window was open.
  //   * attemptOwedParentAfterprints: overlapping generations that closed without that delivery;
  //     each may still deliver one late trusted child afterprint, which must be ignored.
  //   * If the attempt's own completion is never attributable (for example its own afterprint was
  //     swallowed as an owed late delivery), a bounded fallback ends the overlapped attempt once
  //     printing is over: no main-page print in progress, main page and frame in screen media,
  //     page visible, and OVERLAP_RECOVERY_MS (60 s) since the overlapping main-page print closed.
  let attemptOverlapGens = [];
  let attemptOwedParentAfterprints = 0;
  let overlapRecoveryTimer = null;
  let overlapRecoveryId = 0;
  const OVERLAP_RECOVERY_MS = 60000;
  function noteOverlap(gen) {
    if (!syllabusPrintActive || !gen) return;
    if (!attemptOverlapGens.some(g => g.gen === gen && g.attemptId === activePrintId)) {
      attemptOverlapGens.push({ gen, attemptId: activePrintId, delivered: false });
    }
  }
  function clearOverlapRecovery() {
    if (overlapRecoveryTimer !== null) { clearTimeout(overlapRecoveryTimer); overlapRecoveryTimer = null; }
    overlapRecoveryId = 0;
  }
  function overlapRecoveryReady() {
    return syllabusPrintActive && attemptOverlappedByParent && !parentPrintInProgress() && !mainInPrintMedia()
      && pageVisible() && !(activeFrame && frameMediaActive(activeFrame));
  }
  function scheduleOverlapRecovery() {
    if (!syllabusPrintActive || !attemptOverlappedByParent) return;
    const attemptId = activePrintId;
    if (overlapRecoveryTimer !== null && overlapRecoveryId === attemptId) return;
    clearOverlapRecovery();
    overlapRecoveryId = attemptId;
    overlapRecoveryTimer = setTimeout(() => {
      overlapRecoveryTimer = null; overlapRecoveryId = 0;
      if (attemptId !== activePrintId || !overlapRecoveryReady()) return;
      endSyllabusPrint(attemptId);
    }, OVERLAP_RECOVERY_MS);
  }
  function recoverOverlappedAttempt() {
    if (overlapRecoveryTimer !== null || !overlapRecoveryReady()) return;
    scheduleOverlapRecovery();
  }
  function settleOverlapGen(gen) {
    const i = attemptOverlapGens.findIndex(g => g.gen === gen);
    if (i < 0) return;
    const entry = attemptOverlapGens.splice(i, 1)[0];
    if (!syllabusPrintActive || entry.attemptId !== activePrintId) return;
    if (!entry.delivered) attemptOwedParentAfterprints += 1;
    scheduleOverlapRecovery();
  }
  function mainInPrintMedia() {
    try { return window.matchMedia("print").matches; } catch (e) { return false; }
  }
  function pageVisible() {
    try { return document.visibilityState !== "hidden"; } catch (e) { return true; }
  }
  function clearParentFallback() {
    if (parentFallbackTimer !== null) { clearTimeout(parentFallbackTimer); parentFallbackTimer = null; }
    parentFallbackGen = 0;
  }
  function closeParentPrint(gen) {
    if (!parentOpenGen || gen !== parentOpenGen) return; // stale close for an earlier generation
    parentOpenGen = 0;
    parentAfterGen = 0;
    parentPrintMedia = false;
    if (parentDispatchGen === gen) parentDispatchGen = 0;
    clearParentFallback();
    settleOverlapGen(gen); // Round 7: account for this generation's child afterprint delivery
    document.body.classList.remove("wl-main-page-print");
    // The unrelated print is over: restart a not-yet-started attempt's start grace so the time
    // spent in the unrelated print preview does not expire it.
    if (attemptGraceRestart) attemptGraceRestart();
  }
  function endParentPrintIfDone() {
    if (parentOpenGen && parentAfterGen === parentOpenGen && !mainInPrintMedia()) closeParentPrint(parentOpenGen);
  }
  // Fallback for a main-page print whose afterprint never arrives.
  function scheduleParentFallback() {
    if (!parentOpenGen || mainInPrintMedia()) return;
    const gen = parentOpenGen;
    if (parentFallbackTimer !== null && parentFallbackGen === gen) return; // already pending
    clearParentFallback();
    parentFallbackGen = gen;
    parentFallbackTimer = setTimeout(() => {
      parentFallbackTimer = null; parentFallbackGen = 0;
      if (parentOpenGen !== gen || mainInPrintMedia()) return;
      closeParentPrint(gen);
    }, PARENT_FALLBACK_MS);
  }
  function recoverParentPrint() {
    if (!parentOpenGen || mainInPrintMedia() || !pageVisible()) return;
    if (parentAfterGen === parentOpenGen) { closeParentPrint(parentOpenGen); return; }
    scheduleParentFallback();
  }
  function parentPrintEndTask(gen) {
    const seq = ++parentDispatchSeq;
    const done = () => {
      // Only the latest scheduled close ends the delivery window, and only for its own generation.
      if (seq === parentDispatchSeq && parentDispatchGen === gen) parentDispatchGen = 0;
      endParentPrintIfDone();
    };
    try {
      const ch = new MessageChannel();
      ch.port1.onmessage = () => { try { ch.port1.close(); ch.port2.close(); } catch (e) {} done(); };
      ch.port2.postMessage(0);
    } catch (e) { setTimeout(done, 0); }
  }
  window.addEventListener("beforeprint", event => {
    if (!event.isTrusted) return; // synthetic test events on the main window keep Round 4 behaviour
    parentGen += 1;
    parentOpenGen = parentGen;
    parentAfterGen = 0;
    parentDispatchGen = parentGen;
    clearParentFallback();
    document.body.classList.add("wl-main-page-print"); // hide the open syllabus dialog in this print
    if (syllabusPrintActive) { attemptOverlappedByParent = true; noteOverlap(parentGen); }
    parentPrintEndTask(parentGen);
  });
  window.addEventListener("afterprint", event => {
    if (!event.isTrusted) return;
    const gen = parentOpenGen || parentGen;
    if (parentOpenGen) parentAfterGen = parentOpenGen;
    parentDispatchGen = gen;
    parentPrintEndTask(gen);
  });
  try {
    const mainMedia = window.matchMedia("print");
    const onMainMedia = event => {
      if (event.matches) { if (parentOpenGen) parentPrintMedia = true; return; }
      queueMicrotask(() => {
        endParentPrintIfDone();
        if (parentOpenGen && parentAfterGen !== parentOpenGen) scheduleParentFallback();
      });
    };
    if (mainMedia.addEventListener) mainMedia.addEventListener("change", onMainMedia);
    else if (mainMedia.addListener) mainMedia.addListener(onMainMedia);
  } catch (e) {}
  window.addEventListener("focus", () => { recoverParentPrint(); recoverOverlappedAttempt(); });
  window.addEventListener("pageshow", () => { recoverParentPrint(); recoverOverlappedAttempt(); });
  document.addEventListener("visibilitychange", () => { if (pageVisible()) { recoverParentPrint(); recoverOverlappedAttempt(); } });
  // Page-wide print media that belongs to an unrelated main-page print.
  function parentOwnedMedia() { return parentPrintMedia && parentOpenGen !== 0; }
  function parentPrintInProgress() { return parentOpenGen !== 0 || parentDispatchGen !== 0; }
  // A trusted child-frame lifecycle event that belongs to a main-page print, not to the attempt.
  function parentOwnsChildEvent(event) {
    if (!event || !event.isTrusted) return false;
    return parentDispatchGen !== 0 || parentOpenGen !== 0;
  }
  // Round 7: record that the active frame received a main-page print's trusted afterprint while
  // that generation's delivery window was open (so no late delivery is owed for it).
  function noteParentChildAfterprint(event) {
    if (!event || !event.isTrusted || !parentOwnsChildEvent(event)) return;
    if (attemptOwedParentAfterprints > 0) {
      // An earlier generation's late delivery, arriving while a newer main-page print delivers.
      attemptOwedParentAfterprints -= 1;
      return;
    }
    const gen = parentDispatchGen || parentOpenGen;
    for (const g of attemptOverlapGens) if (g.gen === gen && g.attemptId === activePrintId) g.delivered = true;
  }
  const PRINT_FRAME_CSS = "html,body{margin:0;padding:0;background:#fff;color:#000;font-family:Georgia,serif}"
    + "dialog{display:block;position:static;border:0;margin:0;padding:0;max-width:none;max-height:none;overflow:visible;background:#fff;color:#000}"
    + "a{color:#000;overflow-wrap:anywhere}.wl-entry{border-top:1px solid #000;padding:.5rem 0;break-inside:avoid}.wl-entry h4{margin:.5rem 0}"
    + "h2,h3,p{color:#000}";

  function frameMediaActive(frame) {
    try { return !!(frame && frame.contentWindow && frame.contentWindow.matchMedia && frame.contentWindow.matchMedia("print").matches); } catch (e) { return false; }
  }
  function clearAttemptTimer() {
    if (attemptTimer !== null) { clearInterval(attemptTimer); attemptTimer = null; }
  }
  function removeFrame(frame) {
    if (frame && frame.parentNode) frame.parentNode.removeChild(frame);
  }
  function releaseFrame(frame) {
    if (!frame) return;
    // Kept rendered (off-screen), so a print preview that is still closing is not blanked.
    frame.setAttribute("data-wl-print-released", "");
    releasedFrames.push(frame);
    setTimeout(() => {
      const i = releasedFrames.indexOf(frame);
      if (i >= 0) { releasedFrames.splice(i, 1); removeFrame(frame); }
    }, PRINT_FRAME_RELEASE_MS);
    while (releasedFrames.length > PRINT_FRAMES_MAX) removeFrame(releasedFrames.shift());
  }
  function setPrintStatus(text) {
    const el = syllabusDlg.querySelector(".wl-print-status");
    if (el) el.textContent = text;
  }
  // Builds the isolated print document: a static copy of the syllabus without its buttons.
  function buildPrintFrame() {
    const frame = document.createElement("iframe");
    frame.id = PRINT_FRAME_ID + "-" + (++printFrameSeq);
    frame.className = "wl-print-frame";
    frame.setAttribute("aria-hidden", "true");
    frame.setAttribute("tabindex", "-1");
    // Round 6 (Dot bridge #177 issue 5): the print frame and everything inside it (including the
    // copied syllabus links) is inert: not focusable, skipped by Tab / Shift+Tab and absent from
    // the accessibility tree, while it is active and after it is released. inert does not change
    // rendering, so print output is unaffected. (A sandbox attribute was rejected: without
    // allow-modals Chromium does not run the frame's print(), see Round 6 notes.)
    frame.setAttribute("inert", "");
    try { frame.inert = true; } catch (e) {}
    frame.setAttribute("title", "Study syllabus print document");
    // Off-screen but laid out with a real size (a zero-size frame can print blank in some browsers).
    frame.style.cssText = "position:fixed;left:-10000px;top:0;width:800px;height:1100px;border:0;";
    document.body.appendChild(frame);
    try {
      const doc = frame.contentDocument;
      doc.open();
      doc.write("<!doctype html><html><head><meta charset=\"utf-8\"><title>Study Syllabus</title></head><body></body></html>");
      doc.close();
      const style = doc.createElement("style");
      style.textContent = PRINT_FRAME_CSS;
      doc.head.appendChild(style);
      const copy = syllabusDlg.cloneNode(true);
      copy.removeAttribute("id");
      copy.removeAttribute("aria-labelledby");
      copy.setAttribute("open", "");
      copy.querySelectorAll(".wl-actions, script, style, iframe, .wl-print-status").forEach(n => n.remove());
      copy.querySelectorAll("a, button, input, select, textarea, [tabindex]").forEach(n => n.setAttribute("tabindex", "-1"));
      doc.body.appendChild(doc.importNode(copy, true));
      return frame;
    } catch (e) {
      // Round 5 (Dot #149 gap 2): construction failed after appending; remove exactly this new
      // frame by object identity. Earlier released frames are never touched.
      removeFrame(frame);
      throw e;
    }
  }
  // Ends the active attempt and releases its iframe. With an attemptId, a stale callback from an
  // earlier attempt is ignored. The iframe released is always the active attempt's own.
  function endSyllabusPrint(attemptId) {
    if (typeof attemptId === "number" && attemptId !== activePrintId) return;
    clearAttemptTimer();
    const frame = activeFrame;
    activeFrame = null;
    syllabusPrintActive = false;
    attemptSawBeforePrint = false;
    attemptEnteredMedia = false;
    attemptOverlappedByParent = false;
    attemptParentGen = parentGen;
    attemptOverlapGens = [];
    attemptOwedParentAfterprints = 0;
    clearOverlapRecovery();
    attemptGraceRestart = null;
    document.body.classList.remove("wl-printing"); // never set by Round 4; kept as a safety reset
    releaseFrame(frame);
    if (frame) setPrintStatus("");
  }
  // Polls the active attempt's own iframe print-media state. Marks media entry, ends the attempt
  // once that media was entered and left again, and applies the bounded start grace if rendering
  // never starts. Once beforeprint fired, the print dialog has started, so a slow or unobservable
  // print-media transition must not end the attempt (R2-A); recovery is its afterprint,
  // print-media exit, or dialog close/cancel.
  function startAttemptWatch(attemptId, frame) {
    clearAttemptTimer();
    let startedAt = Date.now();
    attemptGraceRestart = () => { startedAt = Date.now(); };
    attemptTimer = setInterval(() => {
      if (attemptId !== activePrintId || !syllabusPrintActive || activeFrame !== frame) { clearAttemptTimer(); return; }
      if (parentOwnedMedia()) return; // unrelated main-page print media: neither entry nor exit of this attempt
      if (frameMediaActive(frame)) { attemptEnteredMedia = true; return; }
      if (attemptEnteredMedia) { endSyllabusPrint(attemptId); return; }
      if (parentPrintInProgress()) {
        // Unrelated main-page print running: do not expire the start grace. If that main-page
        // print lost its afterprint and the page is back on screen, recover its state here too.
        recoverParentPrint();
        return;
      }
      recoverOverlappedAttempt(); // Round 7: re-arm the bounded self-recovery if it was deferred
      if (!attemptSawBeforePrint && Date.now() - startedAt >= PRINT_START_GRACE_MS) endSyllabusPrint(attemptId);
    }, PRINT_WATCH_INTERVAL_MS);
  }
  function printSyllabus() {
    if (!syllabusDlg.open) return;
    if (syllabusPrintActive) {
      // Serialized: decline the new attempt; the unresolved attempt keeps its own print document.
      setPrintStatus("A syllabus print is still open. Finish or cancel it, or close the syllabus, before printing again.");
      return;
    }
    activePrintId += 1;
    const attemptId = activePrintId;
    let frame;
    frame = buildPrintFrame(); // cleans up its own new frame if construction fails
    activeFrame = frame;
    syllabusPrintActive = true;
    attemptParentGen = parentGen;
    attemptOverlappedByParent = parentOpenGen !== 0;
    attemptOverlapGens = [];
    attemptOwedParentAfterprints = 0;
    clearOverlapRecovery();
    if (attemptOverlappedByParent) noteOverlap(parentOpenGen);
    attemptSawBeforePrint = false;
    attemptEnteredMedia = frameMediaActive(frame);
    setPrintStatus("");
    const win = frame.contentWindow;
    const isCurrent = () => attemptId === activePrintId && activeFrame === frame;
    win.addEventListener("beforeprint", event => {
      if (!isCurrent()) return;
      if (parentOwnsChildEvent(event)) return; // unrelated main-page print delivered to this child frame
      attemptSawBeforePrint = true;
      if (frameMediaActive(frame) && !parentOwnedMedia()) attemptEnteredMedia = true;
    });
    win.addEventListener("afterprint", event => {
      if (!isCurrent()) return; // completion of a released attempt: only its own iframe is affected
      if (parentOwnsChildEvent(event)) { noteParentChildAfterprint(event); return; } // unrelated main-page print delivered to this child frame
      // Round 6: a late trusted child afterprint after an overlapping main-page print may be that
      // print's delivery, however late. It never ends an overlapped attempt.
      // Round 7: each overlapping main-page print generation that closed without this frame's
      // trusted afterprint being delivered inside its delivery window still owes one late child
      // afterprint. The first owed late afterprints are stale/other-generation deliveries and are
      // ignored. A trusted afterprint beyond the owed ones is this attempt's own completion.
      if (event.isTrusted && (attemptOverlappedByParent || attemptParentGen !== parentGen)) {
        if (attemptOwedParentAfterprints > 0) { attemptOwedParentAfterprints -= 1; return; }
        if (parentPrintInProgress()) return; // a main-page print is still delivering: not attributable
        endSyllabusPrint(attemptId);
        return;
      }
      endSyllabusPrint(attemptId);
    });
    try {
      const media = win.matchMedia("print");
      const onChange = event => {
        if (!isCurrent()) return;
        if (parentOwnedMedia()) return; // page-wide print media of an unrelated main-page print
        if (event.matches) { attemptEnteredMedia = true; return; }
        if (attemptEnteredMedia) endSyllabusPrint(attemptId);
      };
      if (media.addEventListener) media.addEventListener("change", onChange);
      else if (media.addListener) media.addListener(onChange);
    } catch (e) {}
    let returned = false;
    try {
      // Do not focus the iframe: keyboard focus stays in the syllabus dialog so Escape still cancels it.
      win.print();
      returned = true;
    } finally {
      if (!isCurrent()) {
        // Ended while print() ran (blocking afterprint, dialog closed): leave newer state alone.
      } else if (!returned) {
        endSyllabusPrint(attemptId); // print() threw
      } else {
        // Blocking browsers return after the dialog closes (afterprint already ended it).
        // Otherwise keep this attempt until its own lifecycle ends or its start grace fires.
        startAttemptWatch(attemptId, frame);
      }
    }
  }
  // Dialog close / cancel (Escape) end the active attempt and release its own iframe.
  function endAndInvalidate() { endSyllabusPrint(); activePrintId += 1; setPrintStatus(""); }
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
    const printStatus = element("p", "", "wl-print-status");
    printStatus.setAttribute("aria-live", "polite");
    syllabusDlg.append(printStatus);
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
