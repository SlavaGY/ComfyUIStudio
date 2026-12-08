/* Calendar folders and keyed DOM updates: polling never recreates thumbnails. */
(() => {
  "use strict";
  const locale = () => window.I18N.getLanguage() === "en" ? "en-US" : "ru-RU";
  const dayKey = (date) => `${date.getFullYear()}-${date.getMonth()}-${date.getDate()}`;
  const localDate = (date) => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;

  function groupJobs(jobs, now = new Date(), days = [], dateFilter = "") {
    const root = [], folders = new Map();
    if (dateFilter) return [...jobs].sort((a, b) => b.created_at - a.created_at);
    const language = locale();
    const monthLabel = new Intl.DateTimeFormat(language, {month: "long", year: "numeric"});
    const dateLabel = new Intl.DateTimeFormat(language, {day: "2-digit", month: "2-digit", year: "numeric"});
    const today = dayKey(now);
    function folder(parent, key, label, date = null) {
      if (!folders.has(key)) {
        const entry = {key, label: label(), children: [], count: 0, date};
        folders.set(key, entry); parent.push(entry);
      }
      return folders.get(key);
    }
    function getDateFolder(date) {
      if (!date || !Number.isFinite(date.getTime())) return {day: folder(root, "undated", () => t("Без даты"), "undated")};
      const key = dayKey(date);
      if (key === today) return {};
      let month;
      let parent = root;
      if (date.getFullYear() !== now.getFullYear() || date.getMonth() !== now.getMonth()) {
        month = folder(root, `month-${date.getFullYear()}-${date.getMonth()}`,
          () => monthLabel.format(date));
        parent = month.children;
      }
      return {day: folder(parent, `day-${key}`, () => dateLabel.format(date), localDate(date)), month};
    }
    for (const {date, count} of days) {
      // Local midnight keeps calendar dates stable across time zone and DST boundaries.
      const dateInBrowser = date === "undated" ? null : new Date(`${date}T00:00:00`);
      const {day} = getDateFolder(dateInBrowser);
      if (day) day.count = count;
    }
    for (const job of [...jobs].sort((a, b) => b.created_at - a.created_at)) {
      const date = job.created_at == null ? null : new Date(job.created_at * 1000);
      const {day} = getDateFolder(date);
      if (day) { day.children.push(job); day.count = Math.max(day.count, day.children.length); }
      else root.push(job);
    }
    for (const entry of root) {
      if (!entry.children || entry.date) continue;
      entry.count = entry.children.reduce((sum, day) => sum + day.count, 0);
      entry.children.sort((a, b) => b.date.localeCompare(a.date));
    }
    function sortTime(entry) {
      if (!entry.children) return entry.created_at ?? -Infinity;
      const date = entry.date || entry.children[0]?.date;
      return date && date !== "undated" ? new Date(`${date}T00:00:00`).getTime() / 1000 : -Infinity;
    }
    root.sort((a, b) => sortTime(b) - sortTime(a));
    return root;
  }

  window.createEditorHistory = (root, {onSelect, statusLabel, openDay, dayPage}) => {
    const views = new Map();
    const openFolders = new Set();
    let groups = [], selectedJob, timeLabel;
    let previousDays, previousFilter, previousDay, previousLocale, previousJobs = [];
    function jobView(job, selected) {
      const key = job.prompt_id;
      let view = views.get(key);
      if (!view) {
        const node = document.createElement("button");
        node.type = "button"; node.className = "history-item";
        node.dataset.jobId = key;
        const media = document.createElement("span"), caption = document.createElement("span");
        caption.className = "history-caption";
        node.append(media, caption);
        view = {node, media, caption};
        node.addEventListener("click", () => onSelect(view.job));
        views.set(key, view);
      }
      view.job = job;
      view.node.classList.toggle("selected", job === selected);
      view.node.setAttribute("aria-pressed", String(job === selected));
      view.node.title = job.prompt || statusLabel(job);
      view.node.setAttribute("aria-label", `${statusLabel(job)}. ${job.prompt || ""}`);
      const url = job.images?.[0]?.url;
      if (url) {
        if (!view.image) {
          view.image = document.createElement("img");
          view.image.alt = ""; view.image.loading = "lazy";
          view.media.replaceChildren(view.image);
        }
        if (view.image.getAttribute("src") !== url) view.image.src = url;
      } else {
        view.media.className = "history-placeholder";
        view.media.textContent = statusLabel(job);
      }
      if (url) view.media.className = "history-media";
      const date = job.created_at == null ? null : new Date(job.created_at * 1000);
      const time = date && Number.isFinite(date.getTime()) ? timeLabel.format(date) : "—";
      view.caption.textContent = `${time} · ${job.image_count ?? 0} ${t("реф.")}`;
      return view.node;
    }
    function renderEntries(parent, entries, selected, live) {
      const nodes = entries.map((entry) => {
        if (!entry.children) { live.add(entry.prompt_id); return jobView(entry, selected); }
        live.add(entry.key);
        let view = views.get(entry.key);
        if (!view) {
          const node = document.createElement("details"), summary = document.createElement("summary");
          const body = document.createElement("div");
          node.className = "history-folder"; body.className = "job-history";
          node.append(summary, body); view = {node, summary, body}; views.set(entry.key, view);
          const key = entry.key;
          node.open = openFolders.has(key);
          node.addEventListener("toggle", () => {
            if (views.get(key) !== view || node.open === openFolders.has(key)) return;
            if (node.open) {
              openFolders.add(key);
              if (entry.date) openDay?.(entry.date);
            }
            else openFolders.delete(key);
            renderVisible();
          });
        }
        view.summary.textContent = `${entry.label} · ${entry.count}`;
        if (view.node.open) renderEntries(view.body, entry.children, selected, live);
        else if (view.body.children.length) view.body.replaceChildren();
        if (entry.date && dayPage) {
          const page = dayPage(entry.date);
          if (view.node.open && !page) void Promise.resolve().then(() => {
            if (view.node.open && !dayPage(entry.date)) openDay(entry.date);
          });
          if (!view.more) {
            const button = document.createElement("button");
            button.type = "button"; button.className = "btn-ghost history-more";
            button.addEventListener("click", () => openDay(entry.date, true));
            view.node.append(button); view.more = button;
          }
          view.more.hidden = !view.node.open || !(page?.cursor || page?.failed || page?.loading);
          view.more.disabled = Boolean(page?.loading);
          view.more.textContent = t(page?.loading ? "Загрузка истории…" : page?.failed ? "Повторить" : "Показать ещё");
        }
        return view.node;
      });
      // Keep nodes attached and src untouched when order/content is unchanged.
      nodes.forEach((node, index) => {
        if (parent.children[index] !== node) parent.insertBefore(node, parent.children[index] || null);
      });
      while (parent.children.length > nodes.length) parent.lastElementChild.remove();
    }
    function renderVisible() {
      const live = new Set();
      renderEntries(root, groups, selectedJob, live);
      for (const key of views.keys()) if (!live.has(key)) views.delete(key);
    }
    return {
      render(jobs, selected, now = new Date(), {days, dateFilter} = {}) {
        const day = dayKey(now), language = locale();
        if (previousDays !== days || previousFilter !== dateFilter || previousDay !== day || previousLocale !== language
          || previousJobs.length !== jobs.length || jobs.some((job, index) => previousJobs[index].job !== job || previousJobs[index].created !== job.created_at)) {
          groups = groupJobs(jobs, now, days, dateFilter);
          previousDays = days; previousFilter = dateFilter; previousDay = day; previousLocale = language;
          previousJobs = jobs.map((job) => ({job, created: job.created_at}));
        }
        selectedJob = selected;
        timeLabel = new Intl.DateTimeFormat(language, {hour: "2-digit", minute: "2-digit"});
        renderVisible();
      },
    };
  };
  window.editorHistoryGroups = groupJobs;
})();
