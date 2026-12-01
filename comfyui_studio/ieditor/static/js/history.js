/* Calendar folders and keyed DOM updates: polling never recreates thumbnails. */
(() => {
  "use strict";
  const locale = () => window.I18N.getLanguage() === "en" ? "en-US" : "ru-RU";
  const dayKey = (date) => `${date.getFullYear()}-${date.getMonth()}-${date.getDate()}`;

  function groupJobs(jobs, now = new Date()) {
    const root = [], folders = new Map();
    function folder(parent, key, label) {
      if (!folders.has(key)) {
        const entry = {key, label, children: [], count: 0};
        folders.set(key, entry); parent.push(entry);
      }
      const entry = folders.get(key);
      entry.count++;
      return entry.children;
    }
    for (const job of [...jobs].sort((a, b) => b.created_at - a.created_at)) {
      const date = new Date(job.created_at * 1000);
      if (!Number.isFinite(date.getTime())) {
        folder(root, "undated", t("Без даты")).push(job);
        continue;
      }
      if (dayKey(date) === dayKey(now)) { root.push(job); continue; }
      let parent = root;
      if (date.getFullYear() !== now.getFullYear() || date.getMonth() !== now.getMonth()) {
        parent = folder(root, `month-${date.getFullYear()}-${date.getMonth()}`,
          date.toLocaleDateString(locale(), {month: "long", year: "numeric"}));
      }
      folder(parent, `day-${dayKey(date)}`, date.toLocaleDateString(locale(),
        {day: "2-digit", month: "2-digit", year: "numeric"})).push(job);
    }
    return root;
  }

  window.createEditorHistory = (root, {onSelect, statusLabel}) => {
    const views = new Map();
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
      view.caption.textContent = `${new Date(job.created_at * 1000).toLocaleTimeString(locale(),
        {hour: "2-digit", minute: "2-digit"})} · ${job.image_count ?? 0} ${t("реф.")}`;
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
        }
        view.summary.textContent = `${entry.label} · ${entry.count}`;
        renderEntries(view.body, entry.children, selected, live);
        return view.node;
      });
      // Keep nodes attached and src untouched when order/content is unchanged.
      nodes.forEach((node, index) => {
        if (parent.children[index] !== node) parent.insertBefore(node, parent.children[index] || null);
      });
      while (parent.children.length > nodes.length) parent.lastElementChild.remove();
    }
    return {
      render(jobs, selected, now) {
        const live = new Set();
        renderEntries(root, groupJobs(jobs, now), selected, live);
        for (const key of views.keys()) if (!live.has(key)) views.delete(key);
      },
    };
  };
  window.editorHistoryGroups = groupJobs;
})();
