// This week: dates for the reader's own day, and new-since-last-visit markers.
//
// The page carries absolute dates (UTC) from the time it was built; Pages can
// rebuild it several times a day. This script relabels them ("Today",
// "Yesterday", the highlighted day) from the reader's local date, shows the last
// collection recorded on the page and warns when that is more than STALE_HOURS ago.
//
// New markers: data-built is the collection time of the newest story on the page,
// so each story is compared with the newest story the reader had already been
// shown. The reader's clock and deploy timing do not matter, and a reload of the
// same build keeps the markers. Markers use localStorage only; if storage is
// blocked, the New status keeps its default text and no story is marked. The
// date labels above do not use storage and still change.
(function () {
  function pad(n) { return (n < 10 ? "0" : "") + n; }
  function dayKey(d) { return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()); }

  const now = new Date();
  const today = dayKey(now);
  const yesterday = dayKey(new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1));

  // Week strip and day headings
  const cells = document.querySelectorAll(".week li[data-day]");
  const dayCount = document.querySelector("[data-day-count]");
  let inWeek = false;
  cells.forEach(function (cell, i) {
    const day = cell.getAttribute("data-day");
    cell.classList.toggle("today", day === today);
    cell.classList.toggle("past", day < today);
    if (day === today) {
      cell.setAttribute("aria-current", "date");
      if (dayCount) dayCount.textContent = "Day " + (i + 1) + " of 7";
      inWeek = true;
    } else {
      cell.removeAttribute("aria-current");
    }
  });
  // No day in the strip is the reader's today (the page is for another week): hide the day count.
  if (cells.length && !inWeek && dayCount) dayCount.hidden = true;
  document.querySelectorAll(".day h2 time[datetime]").forEach(function (time) {
    const day = time.getAttribute("datetime");
    if (day === today) time.textContent = "Today";
    else if (day === yesterday) time.textContent = "Yesterday";
  });

  // last_collect when the page was built (see README, Data; absent until one is recorded)
  const STALE_HOURS = 36;
  const updated = document.querySelector("[data-updated]");
  const collected = updated && new Date(updated.getAttribute("data-updated"));
  if (collected && !isNaN(collected)) {
    const stale = now - collected > STALE_HOURS * 3600 * 1000;
    const when = collected.toLocaleString(undefined, stale
      ? { weekday: "long", month: "long", day: "numeric", hour: "numeric", minute: "2-digit" }
      : { weekday: "long", hour: "numeric", minute: "2-digit" });
    if (stale) {
      updated.textContent = "Last collected " + when + ", as recorded on this page. Newer stories may be missing.";
      updated.className = "stale";
    } else {
      updated.textContent = "Last collected " + when + ".";
    }
  }

  // New since the last visit
  const key = "agentWeekly:thisWeek";
  const EMPTY = "empty"; // stored for a visit to a page with no stories
  const status = document.querySelector("[data-new-status]");
  if (!status) return;
  const built = status.getAttribute("data-built") || EMPTY;

  let state = null;
  try {
    state = JSON.parse(localStorage.getItem(key) || "null");
  } catch (e) {
    state = null; // unreadable or blocked: treat as a first visit
  }
  let baseline;
  if (state && state.built === built) {
    baseline = state.previous; // same build as last time: keep the same markers
  } else {
    baseline = state && state.built;
    try {
      localStorage.setItem(key, JSON.stringify({ built: built, previous: baseline || null }));
    } catch (e) { return; }
  }
  if (built === EMPTY) return; // nothing to mark; the visit is remembered
  // Every story on the page arrived after a visit that found none.
  const since = baseline === EMPTY ? -Infinity : Date.parse(baseline || "");
  if (isNaN(since)) {
    status.textContent = "Stories that arrive after this visit will be marked New next time.";
    return;
  }

  let count = 0;
  document.querySelectorAll("[data-seen]").forEach(function (el) {
    if (Date.parse(el.getAttribute("data-seen")) > since) {
      const tag = document.createElement("span");
      tag.className = "new-tag";
      tag.setAttribute("aria-hidden", "true");
      tag.textContent = "New";
      const meta = el.querySelector(".meta");
      if (meta) meta.insertBefore(tag, meta.firstChild);
      // Screen readers moving by heading or link hear it on the title itself.
      const title = el.querySelector("h2, h3, p");
      if (title) {
        const label = document.createElement("span");
        label.className = "visually-hidden";
        label.textContent = "New: ";
        (title.querySelector("a") || title).prepend(label);
      }
      count++;
    }
  });
  status.textContent = count
    ? count + (count === 1 ? " story is" : " stories are") + " new since your last visit."
    : "Nothing new since your last visit.";
})();
