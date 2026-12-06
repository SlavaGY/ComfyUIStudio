/* Calendar folders and keyed DOM updates: polling never recreates thumbnails. */
(() => {
  "use strict";
  const locale = () => window.I18N.getLanguage() === "en" ? "en-US" : "ru-RU";
  const dayKey = (date) => `${date.getFullYear()}-${date.getMonth()}-${date.getDate()}`;

  function groupJobs(jobs, now = new Date()) {
    const root = [], folders = new Map();
    const language = locale();
    const monthLabel = new Intl.DateTimeFormat(language, {month: "long", year: "numeric"});
    const dateLabel = new Intl.DateTimeFormat(language, {day: "2-digit", month: "2-digit", year: "numeric"});
    const today = dayKey(now);
    function folder(parent, key, label) {
      if (!folders.has(key)) {
        const entry = {key, label: label(), children: [], count: 0};
        folders.set(key, entry); parent.push(entry);
      }
      const entry = folders.get(key);
      entry.count++;
      return entry.children;
    }
    for (const job of [...jobs].sort((a, b) => b.created_at - a.created_at)) {
      const date = new Date(job.created_at * 1000);
      if (!Number.isFinite(date.getTime())) {
        folder(root, "undated", () => t("Без даты")).push(job);
        continue;
      }
      const day = dayKey(date);
      if (day === today) { root.push(job); continue; }
      let parent = root;
      if (date.getFullYear() !== now.getFullYear() || date.getMonth() !== now.getMonth()) {
        parent = folder(root, `month-${date.getFullYear()}-${date.getMonth()}`,
          () => monthLabel.format(date));
      }
      folder(parent, `day-${day}`, () => dateLabel.format(date)).push(job);
    }
    return root;
  }

  window.createEditorHistory = (root, {onSelect, statusLabel}) => {
    const views = new Map();
    const openFolders = new Set();
    let groups = [], selectedJob, timeLabel;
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
      const date = new Date(job.created_at * 1000);
      const time = Number.isFinite(date.getTime()) ? timeLabel.format(date) : "—";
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
            if (node.open) openFolders.add(key);
            else openFolders.delete(key);
            renderVisible();
          });
        }
        view.summary.textContent = `${entry.label} · ${entry.count}`;
        if (view.node.open) renderEntries(view.body, entry.children, selected, live);
        else if (view.body.children.length) view.body.replaceChildren();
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
      render(jobs, selected, now) {
        groups = groupJobs(jobs, now);
        selectedJob = selected;
        timeLabel = new Intl.DateTimeFormat(locale(), {hour: "2-digit", minute: "2-digit"});
        renderVisible();
      },
    };
  };
  window.editorHistoryGroups = groupJobs;
})();
