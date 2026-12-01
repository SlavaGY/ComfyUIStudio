(() => {
    "use strict";

    const root = document.documentElement;
    if (/\bwv\b/.test(navigator.userAgent)) root.dataset.studioWebview = "";
    const appearance = document.getElementById("appearance");
    const modeSelect = document.getElementById("home-interface");
    const motionToggle = document.getElementById("home-motion");
    const connection = document.getElementById("pc-connection");
    const step = document.getElementById("pc-step-progress");
    const chip = document.getElementById("pc-chip");
    const stationLog = document.getElementById("station-log");
    const modes = new Set(Array.from(modeSelect.options, option => option.value));
    const number = new Intl.NumberFormat("ru", { maximumFractionDigits: 0 });
    const amount = new Intl.NumberFormat("ru", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    const clock = new Intl.DateTimeFormat("ru", { hour: "2-digit", minute: "2-digit" });
    const noData = "—";
    let request, nextPoll, completionTimer, lastReport;

    function readPreference(key) {
        try {
            return localStorage.getItem(key);
        } catch {
            return null;
        }
    }

    function savePreference(key, value) {
        try {
            localStorage.setItem(key, value);
        } catch {
            // Keep the setting for this page if storage is blocked.
        }
    }

    function modern() {
        return modeSelect.value !== "legacy";
    }

    function applyMode() {
        if (modern()) {
            root.dataset.interface = modeSelect.value;
        } else {
            delete root.dataset.interface;
        }
        clearTimeout(nextPoll);
        if (modern() && !document.hidden && !request) {
            pollStatus();
        } else if (!modern()) {
            request?.abort();
        }
    }

    function applyMotion() {
        const enabled = root.dataset.studioMotion !== "off";
        motionToggle.disabled = !enabled;
        root.dataset.motion = enabled && motionToggle.checked ? "on" : "off";
    }

    function setValue(id, value) {
        const item = document.getElementById(id);
        const label = value == null ? noData : String(value);
        if (item.textContent !== label) item.textContent = label;
        return item;
    }

    function pct(value) {
        return value == null ? noData : number.format(value) + "%";
    }

    function memory(used, total) {
        return used == null || total == null ? noData : amount.format(used) + " / " + amount.format(total) + " ГБ";
    }

    function level(item, reading, warn = 60, critical = 85) {
        if (reading == null) {
            delete item.dataset.level;
        } else {
            item.dataset.level = reading >= critical ? "high" : reading >= warn ? "medium" : "low";
        }
    }

    function eta(stats) {
        if (!(stats.queue_running || stats.queue_pending)) return noData;
        if (stats.queue_eta_seconds == null) return "оценка…";
        if (stats.queue_eta_seconds < 1) return "< 1 с";
        const seconds = Math.round(stats.queue_eta_seconds);
        const minutes = Math.floor(seconds / 60);
        return (minutes ? minutes + " мин " : "") + seconds % 60 + " с";
    }

    function log(message) {
        const line = document.createElement("li");
        const time = document.createElement("time");
        time.textContent = clock.format(new Date());
        const entry = document.createElement("span");
        entry.textContent = message;
        line.append(time, entry);
        stationLog.append(line);
        if (stationLog.children.length > 6) stationLog.firstElementChild.remove();
    }

    function updateCheck(name, label, ready) {
        const check = document.getElementById("pc-check-" + name);
        const state = String(ready);
        if (check.dataset.ready !== state || !check.hasAttribute("aria-label")) {
            check.dataset.ready = state;
            check.firstElementChild.textContent = ready ? "✓" : "○";
            check.setAttribute("aria-label", label + " · " + (ready ? "готово" : "ожидание"));
        }
    }

    function renderStatus(stats) {
        const available = stats != null;
        const values = stats || {};
        const comfyReady = values.queue_running != null;
        const message = !available ? "Нет свежих данных от Studio" :
            comfyReady ? "ComfyUI на связи" : "ПК на связи · очередь недоступна";
        connection.dataset.state = available ? "ready" : "unavailable";
        setValue("pc-connection-text", message);
        setValue("station-link-text", available ? "Состояние ПК" : "Состояние ПК · ожидание");
        updateCheck("pc", "Связь с ПК", available);
        updateCheck("comfy", "ComfyUI", comfyReady);
        updateCheck("history", "История очереди", values.queue_history_available === true);
        if (message !== lastReport?.message) log(message);

        const ram = memory(values.ram_used_gb, values.ram_total_gb);
        level(setValue("pc-cpu", pct(values.cpu_percent)), values.cpu_percent);
        level(setValue("pc-ram", values.ram_percent == null ? ram : pct(values.ram_percent) + " · " + ram), values.ram_percent);
        setValue("pc-gpu", values.gpu_name);
        level(setValue("pc-gpu-util", pct(values.gpu_util)), values.gpu_util);
        level(setValue("pc-gpu-temp", values.gpu_temp == null ? noData : values.gpu_temp + " °C"), values.gpu_temp, 70, 84);
        setValue("pc-vram", memory(values.gpu_mem_used_gb, values.gpu_mem_total_gb));
        setValue("pc-running", values.queue_running);
        setValue("pc-pending", values.queue_pending);
        const completed = setValue("pc-completed", values.queue_completed_session);
        setValue("pc-eta", eta(values));
        if (comfyReady && (values.queue_running !== lastReport?.running || values.queue_pending !== lastReport?.pending)) {
            log("Очередь · выполняется " + values.queue_running + ", ожидает " + values.queue_pending);
        }
        if (lastReport?.completed != null && values.queue_completed_session > lastReport.completed) {
            log("Готово за сессию · " + values.queue_completed_session);
            clearTimeout(completionTimer);
            completed.setAttribute("data-success", "");
            completionTimer = setTimeout(() => completed.removeAttribute("data-success"), 900);
        }
        lastReport = { message, running: values.queue_running, pending: values.queue_pending, completed: values.queue_completed_session };

        const knownSteps = values.queue_running > 0 && values.queue_step != null && values.queue_total_steps > 0;
        document.getElementById("pc-steps").hidden = !knownSteps;
        if (knownSteps) {
            step.max = values.queue_total_steps;
            step.value = Math.min(step.max, Math.max(0, values.queue_step));
            const percent = pct(step.position * 100);
            chip.style.setProperty("--chip-fill", step.position);
            setValue("pc-chip-percent", percent);
            setValue("pc-step-label", "Шаги " + step.value + " / " + step.max + " · " + percent);
        } else {
            chip.style.removeProperty("--chip-fill");
        }
    }

    async function pollStatus() {
        const controller = new AbortController();
        request = controller;
        const timeout = setTimeout(() => controller.abort(), 4500);
        try {
            const response = await fetch("/api/v1/remote/pc-status", {
                headers: { Authorization: "Bearer " + window.__REMOTE_TOKEN__ },
                signal: controller.signal,
                cache: "no-store",
            });
            const snapshot = response.ok ? await response.json() : null;
            if (modern() && !document.hidden) renderStatus(snapshot);
        } catch {
            if (modern() && !document.hidden) renderStatus(null);
        } finally {
            clearTimeout(timeout);
            request = null;
            if (modern() && !document.hidden) nextPoll = setTimeout(pollStatus, 2500);
        }
    }

    document.querySelectorAll('a[href="#appearance"]').forEach(link => {
        link.addEventListener("click", () => { appearance.open = true; });
    });
    motionToggle.checked = readPreference("studio-motion") !== "off";
    async function syncAppearance() {
        const response = await fetch("/api/v1/remote/appearance", {
            headers: { Authorization: "Bearer " + window.__REMOTE_TOKEN__ },
            cache: "no-store",
        });
        if (!response.ok) return false;
        const state = await response.json();
        root.dataset.theme = state.theme || "GitHub Dark";
        root.dataset.studioMotion = state.motion === false ? "off" : "on";
        applyMotion();
        if (modes.has(state.interface) && state.interface !== modeSelect.value) {
            modeSelect.value = state.interface;
            applyMode();
        }
        return true;
    }
    window.createBackgroundPoll(syncAppearance, 5000);
    motionToggle.addEventListener("change", () => {
        applyMotion();
        savePreference("studio-motion", root.dataset.motion);
    });
    document.addEventListener("visibilitychange", () => {
        if (document.hidden) {
            clearTimeout(nextPoll);
            request?.abort();
        } else {
            applyMode();
        }
    });

    const imagine = document.querySelector('#tiles [data-app-id="imagine"]');
    if (imagine?.matches("a,button")) {
        const shortcut = document.createElement(imagine.tagName.toLowerCase());
        shortcut.className = "glass-quick";
        if (imagine.matches("a")) {
            shortcut.href = imagine.href;
            shortcut.textContent = "Открыть Imagine";
        } else {
            shortcut.type = "button";
            shortcut.textContent = "Запустить Imagine";
            shortcut.addEventListener("click", () => {
                imagine.scrollIntoView({ block: "nearest" });
                imagine.click();
            });
        }
        document.querySelector(".workspace-copy").append(shortcut);
    }
    applyMotion();
    applyMode();
})();
