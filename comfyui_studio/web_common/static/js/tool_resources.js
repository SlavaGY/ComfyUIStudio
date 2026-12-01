// In Remote, the web tool uses the same workstation snapshot as the home page.
(() => {
  "use strict";

  const token = window.__REMOTE_TOKEN__;
  const topbar = document.querySelector("header.topbar");
  if (!token || !topbar) return;

  const root = document.documentElement;
  const themes = new Set(["Glass City", "Black Terminal"]);
  const fields = {
    ramMemory: ["Память RAM", "RAM memory"],
    gpu: ["Видеокарта", "Graphics card"],
    gpuUtil: ["Нагрузка GPU", "GPU load"],
    gpuTemp: ["Температура GPU", "GPU temperature"],
    vram: ["VRAM", "VRAM"],
    queue: ["Очередь ComfyUI", "ComfyUI queue"],
    completed: ["Готово за сессию", "Completed this session"],
    eta: ["Осталось (ETA)", "Time remaining (ETA)"],
    steps: ["Шаги ComfyUI", "ComfyUI steps"],
  };
  const panel = document.createElement("details");
  panel.className = "studio-tool-resources";
  panel.hidden = true;
  panel.innerHTML = `
    <summary>
      <span class="studio-resource-title"></span>
      <span class="studio-resource-metric" data-value="cpu">CPU —</span>
      <span class="studio-resource-metric" data-value="ram">RAM —</span>
      <span class="studio-tool-progress" hidden>
        <span class="studio-step-chip" aria-hidden="true"><span class="studio-step-chip__body"></span></span>
        <progress class="studio-step-progress" value="0" max="100"></progress>
      </span>
    </summary>
    <p class="studio-resource-connection" hidden></p>
    <dl>${Object.keys(fields).map(key => `<div data-row="${key}"><dt></dt><dd data-value="${key}">—</dd></div>`).join("")}</dl>`;
  topbar.after(panel);

  const title = panel.querySelector(".studio-resource-title");
  const connection = panel.querySelector(".studio-resource-connection");
  const chip = panel.querySelector(".studio-step-chip");
  const percent = chip.firstElementChild;
  const progress = panel.querySelector("progress");
  const values = Object.fromEntries([...panel.querySelectorAll("[data-value]")].map(node => [node.dataset.value, node]));
  const rows = Object.fromEntries([...panel.querySelectorAll("[data-row]")].map(node => [node.dataset.row, node]));
  let poll, activeRequest, snapshot;

  function setText(node, text) {
    if (node.textContent !== text) node.textContent = text;
  }

  function setLevel(node, value, warn = 60, critical = 85) {
    node.dataset.level = value == null ? "" : value >= critical ? "high" : value >= warn ? "medium" : "low";
  }

  function render() {
    const en = root.lang === "en";
    const tr = (ru, english) => en ? english : ru;
    const locale = en ? "en" : "ru";
    const number = new Intl.NumberFormat(locale, { maximumFractionDigits: 0 });
    const amount = new Intl.NumberFormat(locale, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    const memory = (used, total) => used == null || total == null ? "—" :
      `${amount.format(used)} / ${amount.format(total)} ${tr("ГБ", "GB")}`;
    const pct = value => value == null ? "—" : `${number.format(value)}%`;
    const stats = snapshot || {};
    setText(title, tr("Состояние ПК", "PC status"));
    setText(connection, tr("Нет свежих данных от Studio", "No recent data from Studio"));
    connection.hidden = snapshot != null;
    for (const [key, labels] of Object.entries(fields)) setText(rows[key].firstElementChild, tr(...labels));

    setText(values.cpu, `CPU ${pct(stats.cpu_percent)}`);
    setText(values.ram, `RAM ${pct(stats.ram_percent)}`);
    setLevel(values.cpu, stats.cpu_percent);
    setLevel(values.ram, stats.ram_percent);
    setText(values.ramMemory, memory(stats.ram_used_gb, stats.ram_total_gb));
    setText(values.gpu, stats.gpu_name || "—");
    setText(values.gpuUtil, pct(stats.gpu_util));
    setText(values.gpuTemp, stats.gpu_temp == null ? "—" : `${stats.gpu_temp} °C`);
    setLevel(values.gpuUtil, stats.gpu_util);
    setLevel(values.gpuTemp, stats.gpu_temp, 70, 84);
    setText(values.vram, memory(stats.gpu_mem_used_gb, stats.gpu_mem_total_gb));
    setText(values.queue, stats.queue_running == null ? "—" :
      `${stats.queue_running} ${tr("в работе", "running")} / ${stats.queue_pending} ${tr("ожидает", "pending")}`);
    setText(values.completed, String(stats.queue_completed_session ?? "—"));
    const active = stats.queue_running > 0 || stats.queue_pending > 0;
    const seconds = Math.round(stats.queue_eta_seconds);
    const eta = (seconds >= 60 ? `${Math.floor(seconds / 60)} ${tr("мин", "min")} ` : "") +
      `${seconds % 60} ${tr("с", "s")}`;
    setText(values.eta, !active ? "—" : stats.queue_eta_seconds == null ? tr("оценка…", "estimating…") :
      stats.queue_eta_seconds < 1 ? tr("< 1 с", "< 1 s") : eta);

    const known = stats.queue_running > 0 && stats.queue_step != null && stats.queue_total_steps > 0;
    progress.parentElement.hidden = rows.steps.hidden = !known;
    if (known) {
      progress.max = stats.queue_total_steps;
      progress.value = Math.max(0, Math.min(stats.queue_step, progress.max));
      progress.setAttribute("aria-label", tr(...fields.steps));
      const stepLabel = `${progress.value} / ${progress.max}`;
      chip.style.setProperty("--chip-fill", progress.position);
      chip.title = `${tr(...fields.steps)} ${stepLabel}`;
      setText(percent, pct(progress.position * 100));
      setText(values.steps, stepLabel);
    } else {
      chip.style.removeProperty("--chip-fill");
    }
  }

  async function fetchStatus() {
    const request = activeRequest = new AbortController();
    const timeout = setTimeout(() => request.abort(), 4500);
    try {
      const response = await fetch("/api/v1/remote/pc-status", {
        headers: { Authorization: `Bearer ${token}` },
        signal: request.signal,
        cache: "no-store",
      });
      const data = response.ok ? await response.json() : null;
      if (request === activeRequest && !document.hidden) {
        snapshot = data;
        render();
      }
      return response.ok;
    } catch {
      if (request === activeRequest && !document.hidden) {
        snapshot = null;
        render();
      }
      return false;
    } finally {
      clearTimeout(timeout);
      if (request === activeRequest) activeRequest = null;
    }
  }

  function sync() {
    panel.hidden = !themes.has(root.dataset.theme);
    if (panel.hidden) {
      poll?.stop();
      poll = null;
      const request = activeRequest;
      activeRequest = null;
      request?.abort();
      snapshot = null;
      return;
    }
    let motion = root.dataset.studioMotion !== "off";
    try { motion = motion && localStorage.getItem("studio-motion") !== "off"; } catch { /* use launcher setting */ }
    panel.dataset.motion = motion ? "on" : "off";
    render();
    poll ??= window.createBackgroundPoll(fetchStatus, 2500, { immediate: true });
  }

  new MutationObserver(sync).observe(root, { attributeFilter: ["data-theme", "data-studio-motion", "lang"] });
  window.addEventListener("storage", event => { if (event.key === "studio-motion") sync(); });
  sync();
})();
