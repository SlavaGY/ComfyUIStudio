/* IEditor uses the same theme/language engine as the other Studio apps. */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const slots = [null, null];
  const uploads = [null, null];
  const jobs = [];
  const formFields = {steps: "steps", megapixels: "megapixels", cfg: "cfg", seed: "seed"};
  const formDefaults = {steps: 4, megapixels: 1, cfg: 1, seed: 0, sampler_name: "euler_ancestral", randomize_seed: true};
  let selected = null, online = null, submitting = false, restoring = false, reusingResult = false, saveTimer, toastTimer;
  let missingModels = null, checkingModels = false, modelSamplers = [formDefaults.sampler_name];
  let draftRevision = null, draftLoading = false, draftReadFailed = false;
  let draftDirty = false, draftWriteFailed = false, draftConflict = null, saveInFlight = null;
  let historyView, historyHealth, historyLoading = false, historyLoadFailed = false;

  async function api(path, options = {}) {
    const response = await fetch(path, { signal: AbortSignal.timeout(60000), ...options });
    const data = await response.json();
    if (!response.ok) {
      const detail = data.detail;
      const error = new Error(typeof detail === "string" ? detail : JSON.stringify(detail || data));
      error.detail = detail;
      error.status = response.status;
      throw error;
    }
    return data;
  }
  function jsonBody(data) {
    return { headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) };
  }
  function showError(message) {
    $("formError").textContent = message || "";
    $("formError").hidden = !message;
  }
  function toast(message) {
    $("toast").textContent = message;
    $("toast").hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { $("toast").hidden = true; }, 4500);
  }
  function formData() {
    return {
      prompt: $("prompt").value,
      images: slots.filter(Boolean).map((slot) => slot.image),
      steps: Number($("steps").value), cfg: Number($("cfg").value),
      sampler_name: $("sampler").value, megapixels: Number($("megapixels").value),
      seed: Number($("seed").value), randomize_seed: $("randomSeed").checked,
    };
  }
  function saveForm() {
    if (draftRevision === null) return;
    draftDirty = true;
    clearTimeout(saveTimer);
    if (!draftConflict) saveTimer = setTimeout(() => { void flushDraft(); }, 400);
  }
  function flushDraft(keepalive = false) {
    clearTimeout(saveTimer);
    if (saveInFlight) {
      return saveInFlight.then(() => !draftWriteFailed && !draftConflict && flushDraft(keepalive));
    }
    if (!draftDirty) return Promise.resolve(true);
    if (draftConflict || !$("editForm").checkValidity()) return Promise.resolve(false);
    draftDirty = false;
    draftWriteFailed = false;
    const data = {...formData(), revision: draftRevision};
    saveInFlight = api("api/state", {method: "PUT", ...jsonBody(data), keepalive})
      .then(({revision}) => { draftRevision = revision; })
      .catch((error) => {
        draftDirty = true;
        if (error.status === 409 && error.detail?.code === "draft_conflict") draftConflict = error.detail.draft;
        else draftWriteFailed = true;
      })
      .finally(() => { saveInFlight = null; renderDraftStatus(); });
    return saveInFlight.then(() => !draftDirty);
  }
  function renderDraftStatus() {
    const message = draftConflict ? "Черновик изменён в другой сессии. Выберите, какую версию оставить."
      : draftReadFailed ? "Не удалось загрузить сохранённый черновик."
      : draftWriteFailed ? "Не удалось сохранить состояние формы"
      : draftRevision === null ? "Загрузка черновика…" : "";
    $("draftNotice").hidden = !message;
    $("draftNoticeText").textContent = message ? t(message) : "";
    $("retryDraft").hidden = !draftReadFailed && !draftWriteFailed;
    $("retryDraft").disabled = draftLoading;
    $("keepDraft").hidden = $("useServerDraft").hidden = !draftConflict;
    $("useServerDraft").disabled = restoring || reusingResult || uploads.some(Boolean);
  }
  function renderSamplers(value) {
    const options = new Set(modelSamplers);
    if (value) options.add(value);
    $("sampler").replaceChildren(...Array.from(options, (name) => new Option(name, name)));
    if (value) $("sampler").value = value;
  }
  function applyDraft(state) {
    const data = {...formDefaults, ...state};
    $("prompt").value = data.prompt || "";
    for (const [id, key] of Object.entries(formFields)) $(id).value = String(data[key]);
    const resolution = $("megapixels");
    if (!resolution.value) {
      resolution.add(new Option(`${data.megapixels} MP`, String(data.megapixels)));
      resolution.value = String(data.megapixels);
    }
    renderSamplers(data.sampler_name);
    $("randomSeed").checked = data.randomize_seed;
    for (let index = 0; index < slots.length; index++) {
      const image = data.images?.[index];
      slots[index] = image ? {image, url: inputUrl(image)} : null;
    }
    draftRevision = state.revision;
    renderSlot(0); renderSlot(1);
  }
  async function loadDraft() {
    if (draftLoading) return;
    draftLoading = true;
    draftReadFailed = false;
    renderDraftStatus();
    try { applyDraft(await api("api/state")); }
    catch (error) { draftReadFailed = true; }
    finally { draftLoading = false; renderDraftStatus(); }
  }
  function resolveDraftConflict(keepLocal) {
    if (!draftConflict) return;
    const server = draftConflict;
    draftConflict = null;
    if (keepLocal) {
      draftRevision = server.revision;
      void flushDraft();
    } else {
      draftDirty = false;
      applyDraft(server);
    }
    renderDraftStatus();
  }
  function updateButton() {
    const busy = restoring || reusingResult || uploads.some(Boolean);
    const draftLocked = draftRevision === null;
    $("draftFields").disabled = draftLocked;
    $("generate").disabled = draftLocked || !online || missingModels?.length !== 0 || checkingModels
      || busy || submitting || !slots[0] || !$("prompt").value.trim();
    $("generate").textContent = busy ? t("Загрузка изображения…") : submitting ? t("Отправка…") : t("Обработать изображение");
    $("imageCount").textContent = `${slots.filter(Boolean).length} / 2`;
    $("seed").disabled = $("randomSeed").checked;
    for (let index = 0; index < 2; index++) {
      $("file" + index).disabled = draftLocked || restoring;
      $("remove" + index).disabled = draftLocked || restoring;
      $("drop" + index).tabIndex = draftLocked || restoring ? -1 : 0;
      $("drop" + index).setAttribute("aria-disabled", String(draftLocked || restoring));
    }
    $("restoreInputs").disabled = draftLocked || busy || !selected?.input_images?.length;
    $("reuseResult").disabled = draftLocked || busy;
    $("useServerDraft").disabled = busy;
    $("restoreInputs").textContent = t(restoring ? "Восстановление исходников…" : "Перенести исходники и промпт в форму");
  }
  function inputUrl(ref) {
    const slash = ref.lastIndexOf("/");
    return "api/image?" + new URLSearchParams({filename: ref.slice(slash + 1), subfolder: ref.slice(0, slash), type: "input"});
  }
  function renderSlot(index) {
    const slot = slots[index];
    const busy = Boolean(uploads[index]);
    $("drop" + index).setAttribute("aria-label", t(index === 0 ? "Исходное изображение" : "Второе изображение"));
    $("remove" + index).setAttribute("aria-label", t("Убрать изображение"));
    $("drop" + index).classList.toggle("busy", busy);
    $("preview" + index).hidden = !slot;
    $("empty" + index).hidden = Boolean(slot);
    $("remove" + index).hidden = !slot || busy;
    if (slot) {
      if ($("preview" + index).getAttribute("src") !== slot.url) $("preview" + index).src = slot.url;
    } else $("preview" + index).removeAttribute("src");
    $("caption" + index).textContent = busy ? t("Загрузка изображения…") : slot ? slot.name || t("Изображение загружено") : index === 0 ? t("PNG, JPEG, WebP, GIF · до 32 МБ") : t("Одежда, стиль, предмет или другой образец");
    updateButton();
  }
  async function upload(index, file) {
    if (!file || draftRevision === null || restoring) return;
    if (file.size > 32 * 1024 * 1024) throw new Error(t("Изображение больше 32 МБ"));
    uploads[index]?.abort();
    const controller = new AbortController();
    uploads[index] = controller;
    renderSlot(index);
    try {
      const body = new FormData();
      body.append("file", file);
      const result = await api("api/upload-image", {method: "POST", body, signal: controller.signal});
      if (uploads[index] !== controller) return;
      slots[index] = {...result, name: file.name};
      showError("");
      saveForm();
    } catch (error) {
      if (controller.signal.aborted) return;
      throw error;
    } finally {
      if (uploads[index] === controller) uploads[index] = null;
      renderSlot(index);
    }
  }
  async function uploadFiles(index, files) {
    if (draftRevision === null || restoring) return;
    if (!files.length) return;
    if (files.length > 2) { showError(t("Можно прикрепить не больше двух изображений")); return; }
    try {
      if (files.length === 2) await Promise.all([upload(0, files[0]), upload(1, files[1])]);
      else await upload(index, files[0]);
    } catch (error) { showError(error.message); }
  }
  function wireUploads() {
    for (let index = 0; index < 2; index++) {
      $("file" + index).addEventListener("change", (event) => {
        void uploadFiles(index, Array.from(event.target.files));
        event.target.value = "";
      });
      const drop = $("drop" + index);
      drop.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") { event.preventDefault(); $("file" + index).click(); }
      });
      drop.addEventListener("dragover", (event) => { event.preventDefault(); drop.classList.add("dragover"); });
      drop.addEventListener("dragleave", () => drop.classList.remove("dragover"));
      drop.addEventListener("drop", (event) => {
        event.preventDefault(); drop.classList.remove("dragover");
        void uploadFiles(index, Array.from(event.dataTransfer.files));
      });
      $("remove" + index).addEventListener("click", () => {
        if (draftRevision === null || restoring) return;
        slots[index] = null;
        if (index === 0 && slots[1]) { slots[0] = slots[1]; slots[1] = null; }
        renderSlot(0); renderSlot(1); saveForm();
      });
    }
  }
  function statusLabel(job) {
    if (job.connectionError) return t("Восстанавливаем связь с ComfyUI…");
    switch (job.state) {
      case "done": return t("Готово");
      case "error": return t("Ошибка обработки");
      case "cancelled": return t("Остановлено");
      case "running": return t("Обработка изображения…");
      case "pending": return t("В очереди: {n}", {n: job.queue_position || 1});
      default: return t("Ожидание ComfyUI…");
    }
  }
  function renderHistory() {
    $("historyCount").textContent = jobs.length ? String(jobs.length) : "";
    historyView ??= window.createEditorHistory($("history"), {
      statusLabel,
      onSelect(job) { selected = job; renderResult(); renderHistory(); },
    });
    historyView.render(jobs, selected);
  }
  function isFinished(job) {
    return ["done", "error", "cancelled"].includes(job.state);
  }
  function mergeHistory(savedJobs) {
    const byId = new Map(jobs.map((job) => [job.prompt_id, job]));
    for (const saved of savedJobs) {
      const incoming = {state: "pending", ...saved, ...saved.result};
      const local = byId.get(incoming.prompt_id);
      if (!local) byId.set(incoming.prompt_id, incoming);
      else if (isFinished(incoming) && !isFinished(local)) Object.assign(local, incoming, {connectionError: false});
      else Object.assign(local, {...incoming, ...local});
    }
    jobs.length = 0;
    for (const job of byId.values()) jobs.push(job);
    jobs.sort((a, b) => b.created_at - a.created_at || a.prompt_id.localeCompare(b.prompt_id));
    const requested = new URLSearchParams(window.location.search).get("prompt_id");
    selected ??= byId.get(requested) || jobs[0] || null;
    renderResult(); renderHistory();
  }
  function renderHistoryNotice() {
    const messages = [];
    if (historyLoadFailed || historyHealth?.status === "unreadable") messages.push(t("Не удалось прочитать или сохранить историю."));
    if (historyHealth?.status === "corrupt") messages.push(t("Файл истории повреждён."));
    if (historyHealth?.status === "missing") messages.push(t("Файл истории не найден."));
    if (historyHealth?.stale && historyHealth.snapshot_at != null) {
      messages.push(t("Показана последняя доступная копия от {date}.", {date: new Date(historyHealth.snapshot_at * 1000).toLocaleString()}));
    }
    if (historyHealth?.persistence_pending || jobs.some((job) => job.persistence_pending)) {
      messages.push(t("Задание принято, но ещё не сохранено в истории. При закрытии IEditor запись может потеряться."));
    }
    $("historyNotice").hidden = !messages.length;
    $("historyNoticeText").textContent = messages.join(" ");
    $("retryHistory").hidden = !historyLoadFailed && (!historyHealth || historyHealth.status === "ok");
    $("recoverHistory").hidden = !historyHealth?.backup_available || !["missing", "corrupt"].includes(historyHealth.status);
    $("retryHistory").disabled = $("recoverHistory").disabled = historyLoading;
  }
  async function loadHistory(recover = false) {
    if (historyLoading) return;
    historyLoading = true;
    renderHistoryNotice();
    try {
      const saved = await (recover ? api("api/jobs/recover", {method: "POST"}) : api("api/jobs"));
      historyHealth = saved.history;
      mergeHistory(saved.jobs);
      historyLoadFailed = false;
    } catch (error) {
      historyHealth = error.detail?.history || historyHealth;
      historyLoadFailed = true;
    } finally { historyLoading = false; renderHistoryNotice(); }
  }
  async function refreshHistoryHealth() {
    const diskWarning = historyHealth && (historyHealth.status !== "ok" || historyHealth.persistence_pending);
    if (historyLoading || (!diskWarning && !jobs.some((job) => job.persistence_pending))) return;
    try {
      const health = await api("api/jobs/health");
      const restored = historyHealth?.status !== "ok" && health.status === "ok";
      historyHealth = health;
      if (!health.persistence_pending) for (const job of jobs) delete job.persistence_pending;
      renderHistoryNotice();
      if (restored) void loadHistory();
    } catch (error) { /* Keep the last known history warning until the connection returns. */ }
  }
  function renderGenerationInfo() {
    const job = selected;
    if (!job) return;
    const details = $("generationDetails");
    details.replaceChildren();
    function detail(label, value) {
      if (value === undefined || value === null) return;
      const term = document.createElement("dt"), description = document.createElement("dd");
      term.textContent = t(label); description.textContent = String(value);
      details.append(term, description);
    }
    detail("Создано", new Date(job.created_at * 1000).toLocaleString());
    if (job.completed_at) detail("Завершено", new Date(job.completed_at * 1000).toLocaleString());
    detail("Статус", statusLabel(job));
    detail("Исходных изображений", job.image_count);
    detail("Сид", job.seed);
    const params = job.parameters || {};
    for (const [label, key] of [["Шаги", "steps"], ["CFG", "cfg"], ["Сэмплер", "sampler_name"],
      ["Разрешение (МП)", "megapixels"], ["Модель", "model"], ["Кодировщик текста", "text_encoder"], ["VAE", "vae"]]) {
      detail(label, params[key]);
    }
    detail("ID генерации", job.prompt_id);
    if (job.error) detail("Ошибка обработки", job.error);
    $("generationPrompt").textContent = job.prompt || t("Нет сохранённого промпта");
    const sources = $("generationSources");
    const sourceKey = JSON.stringify([job.prompt_id, job.input_images, I18N.getLanguage()]);
    if (sources.dataset.key !== sourceKey) {
      $("restoreError").hidden = true;
      sources.dataset.key = sourceKey;
      sources.replaceChildren();
      for (const [index, ref] of (job.input_images || []).entries()) {
        const button = document.createElement("button"), image = document.createElement("img");
        const caption = document.createElement("span");
        const label = t(index === 0 ? "Исходное изображение" : "Второе изображение");
        button.type = "button"; button.className = "generation-source";
        button.setAttribute("aria-label", t("Открыть: {name}", {name: label}));
        image.src = inputUrl(ref); image.alt = label; image.loading = "lazy";
        caption.textContent = label;
        button.append(image, caption);
        button.addEventListener("click", () => openImage(inputUrl(ref), label));
        image.addEventListener("error", () => {
          image.hidden = true; caption.textContent = `${label}: ${t("Изображение недоступно")}`;
          button.disabled = true;
        });
        sources.append(button);
      }
      if (!job.input_images?.length) sources.textContent = t("В этой старой записи сохранено только количество изображений.");
    }
    updateButton();
  }
  function openImage(url, label) {
    $("largeImage").src = url;
    $("largeImage").alt = label;
    $("imageDialog").showModal();
  }
  async function restoreInputs() {
    const job = selected;
    if (draftRevision === null || !job?.input_images?.length || restoring || uploads.some(Boolean)) return;
    restoring = true; updateButton();
    $("restoreError").hidden = true;
    try {
      const restored = await api(`api/jobs/${job.prompt_id}/restore`, {method: "POST"});
      // Update both slots together only after every source has been restored.
      slots[0] = restored.images[0] || null;
      slots[1] = restored.images[1] || null;
      $("prompt").value = restored.prompt;
      renderSlot(0); renderSlot(1); saveForm(); showError("");
      $("infoDialog").close();
      $("prompt").focus();
      toast(t("Исходники и промпт перенесены в форму"));
    } catch (error) {
      $("restoreError").textContent = error.message; $("restoreError").hidden = false;
    }
    finally { restoring = false; updateButton(); }
  }
  function renderResult(reveal = false) {
    const job = selected;
    $("resultImageButton").setAttribute("aria-label", t("Результат"));
    $("resultImage").alt = t("Результат");
    $("resultInfo").hidden = !job;
    $("resultInfo").setAttribute("aria-label", t("Информация о генерации"));
    const done = job?.state === "done" && job.images?.length;
    const failed = job && ["error", "cancelled"].includes(job.state);
    $("resultEmpty").hidden = Boolean(job);
    $("resultImageButton").hidden = !done;
    $("resultActions").hidden = !done;
    $("jobProgress").hidden = !job || done || failed;
    $("resultError").hidden = !failed;
    $("resultError").textContent = failed ? job.error || statusLabel(job) : "";
    $("jobInfo").textContent = job ? statusLabel(job) : "";
    if (job && !done && !failed) $("progressText").textContent = statusLabel(job);
    if (done) {
      const image = $("resultImage");
      if (image.getAttribute("src") !== job.images[0].url) {
        image.src = job.images[0].url;
        if (reveal) window.studioRevealPreview?.(image);
      }
      $("downloadResult").href = job.images[0].url;
      $("downloadResult").download = job.images[0].filename || "IEditor.png";
      $("resultSeed").textContent = `${t("Сид")}: ${job.seed}`;
    }
    updateElapsed();
    if ($("infoDialog").open) renderGenerationInfo();
    updateButton();
  }
  function updateElapsed() {
    if (selected) $("elapsed").textContent = t("Прошло {n} с", {n: Math.max(0, Math.floor((selected.completed_at || Date.now() / 1000) - selected.created_at))});
  }
  async function refreshJobs() {
    let failed = false, changed = false, completed = null;
    await Promise.all(jobs.filter((job) => !isFinished(job) || job.persistence_pending).map(async (job) => {
      try {
        const result = await api(`api/generate/${job.prompt_id}/status`);
        if (job.connectionError) changed = true;
        job.connectionError = false;
        if (result.state === "unknown") {
          job.unknownSince ??= Date.now();
          if (Date.now() - job.unknownSince > 20000) Object.assign(result, {state: "error", error: t("Задание больше не найдено в ComfyUI. Запустите обработку повторно.")});
        } else delete job.unknownSince;
        if (job.persistence_pending && !result.persistence_pending) delete job.persistence_pending;
        if (Object.entries(result).some(([key, value]) => JSON.stringify(job[key]) !== JSON.stringify(value))) {
          if (job === selected && result.state === "done") completed = job;
          Object.assign(job, result); changed = true;
        }
      } catch (error) { if (!job.connectionError) changed = true; job.connectionError = true; failed = true; }
    }));
    if (changed) { renderResult(completed === selected && completed !== null); renderHistory(); }
    renderHistoryNotice();
    return !failed;
  }
  function renderComfyStatus() {
    $("statusDot").className = "status-dot " + (online ? "alive" : "dead");
    $("statusText").textContent = online === null
      ? t("Проверка ComfyUI…") : online ? t("ComfyUI на связи") : t("ComfyUI недоступен");
  }
  function renderModelWarning() {
    $("modelWarning").hidden = missingModels?.length === 0;
    const message = missingModels?.length
      ? t("В ComfyUI не найдены файлы: {files}", {files: missingModels.join(", ")})
      : missingModels === null ? t(checkingModels ? "Проверка моделей…" : "Не удалось проверить модели IEditor.") : "";
    const warning = $("modelWarningText");
    if (warning.textContent !== message) warning.textContent = message;
    $("checkModels").disabled = checkingModels;
  }
  function applyModelConfig(config) {
    missingModels = config.alive && Array.isArray(config.missing) ? config.missing : null;
    $("modelName").textContent = config.defaults.model;
    $("encoderName").textContent = config.defaults.text_encoder;
    modelSamplers = config.samplers;
    renderSamplers($("sampler").value || formDefaults.sampler_name);
  }
  async function refreshModels() {
    if (checkingModels) return;
    checkingModels = true;
    renderModelWarning();
    updateButton();
    try {
      const config = await api("api/config");
      applyModelConfig(config);
      if (config.alive) {
        online = true;
        renderComfyStatus();
      }
    } catch (error) { missingModels = null; }
    finally {
      checkingModels = false;
      renderModelWarning();
      updateButton();
    }
  }
  async function refreshStatus() {
    const wasOnline = online;
    try {
      const result = await api("api/comfyui/status"); online = result.alive;
    } catch (error) { online = false; }
    if (!online) missingModels = null;
    renderComfyStatus();
    renderModelWarning();
    updateButton();
    if (online && !wasOnline && missingModels === null) void refreshModels();
    void refreshHistoryHealth();
    return online;
  }
  async function generate(event) {
    event.preventDefault();
    if ($("generate").disabled) return;
    if (!$("editForm").reportValidity()) return;
    submitting = true; updateButton(); showError("");
    try {
      const job = await api("api/generate", {method: "POST", ...jsonBody(formData())});
      job.state = "pending"; jobs.unshift(job); selected = job;
      $("seed").value = String(job.seed); saveForm(); renderResult(); renderHistory();
      renderHistoryNotice();
      void refreshJobs();
    } catch (error) {
      if (error.detail?.code === "history_unavailable") {
        historyHealth = error.detail.history;
        renderHistoryNotice();
        showError(t("История недоступна. Задание не отправлено."));
      } else showError(error.message);
    }
    finally { submitting = false; updateButton(); }
  }
  async function init() {
    wireUploads();
    $("checkModels").addEventListener("click", refreshModels);
    $("retryDraft").addEventListener("click", () => { void (draftRevision === null ? loadDraft() : flushDraft()); });
    $("keepDraft").addEventListener("click", () => resolveDraftConflict(true));
    $("useServerDraft").addEventListener("click", () => resolveDraftConflict(false));
    $("retryHistory").addEventListener("click", () => { void loadHistory(); });
    $("recoverHistory").addEventListener("click", () => {
      if (window.confirm(t("Восстановить историю из проверенной резервной копии?"))) void loadHistory(true);
    });
    $("editForm").addEventListener("submit", generate);
    $("editForm").addEventListener("input", () => { saveForm(); updateButton(); });
    window.flushIEditorDraft = () => flushDraft(true);
    document.addEventListener("visibilitychange", () => { if (document.hidden) void window.flushIEditorDraft(); });
    window.addEventListener("pagehide", window.flushIEditorDraft);
    $("prompt").addEventListener("keydown", (event) => {
      if ((event.ctrlKey || event.metaKey) && event.key === "Enter") { event.preventDefault(); $("editForm").requestSubmit(); }
    });
    $("cancelJob").addEventListener("click", async () => {
      const job = selected;
      if (!job) return;
      $("cancelJob").disabled = true;
      try {
        const result = await api(`api/generate/${job.prompt_id}/interrupt`, {method: "POST"});
        if (result.state !== "interrupting") Object.assign(job, result);
        renderResult(); renderHistory();
        void refreshJobs();
      } catch (error) { showError(error.message); }
      finally { $("cancelJob").disabled = false; }
    });
    $("freeMemory").addEventListener("click", async () => {
      $("freeMemory").disabled = true;
      try { await api("api/comfyui/free-memory", {method: "POST"}); toast(t("Модели выгружены из памяти")); }
      catch (error) { showError(error.message); }
      finally { $("freeMemory").disabled = false; }
    });
    $("resultImageButton").addEventListener("click", () => {
      openImage($("resultImage").src, t("Результат"));
    });
    $("closeDialog").addEventListener("click", () => $("imageDialog").close());
    $("imageDialog").addEventListener("click", (event) => { if (event.target === $("imageDialog")) $("imageDialog").close(); });
    $("resultInfo").addEventListener("click", () => { renderGenerationInfo(); $("infoDialog").showModal(); });
    $("closeInfoDialog").addEventListener("click", () => $("infoDialog").close());
    $("infoDialog").addEventListener("click", (event) => { if (event.target === $("infoDialog")) $("infoDialog").close(); });
    $("restoreInputs").addEventListener("click", () => { void restoreInputs(); });
    $("reuseResult").addEventListener("click", async () => {
      const result = selected?.images?.[0];
      if (!result || draftRevision === null || reusingResult) return;
      reusingResult = true;
      updateButton();
      try {
        const response = await fetch(result.url);
        if (!response.ok) throw new Error(t("Не удалось загрузить результат"));
        await upload(0, new File([await response.blob()], result.filename || "IEditor.png", {type: "image/png"}));
        toast(t("Результат добавлен как исходник"));
      } catch (error) { showError(error.message); }
      finally { reusingResult = false; updateButton(); }
    });
    renderSlot(0); renderSlot(1); renderResult(); renderHistory();
    void loadDraft();
    void refreshModels();
    void loadHistory();
    void refreshStatus();
    await I18N.init();
    window.createBackgroundPoll(refreshStatus, 6000);
    window.createBackgroundPoll(refreshJobs, 2000, {immediate: true});
    let historyDay = new Date().toDateString();
    setInterval(() => {
      updateElapsed();
      const day = new Date().toDateString();
      if (day !== historyDay) { historyDay = day; renderHistory(); }
    }, 1000);
  }
  document.addEventListener("imagine:languagechange", () => {
    renderSlot(0); renderSlot(1); renderResult(); renderHistory();
    renderComfyStatus(); renderModelWarning(); renderDraftStatus(); renderHistoryNotice();
  });
  document.addEventListener("DOMContentLoaded", () => { void init().catch((error) => showError(error.message)); });
})();
