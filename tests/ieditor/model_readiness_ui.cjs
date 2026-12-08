const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const script = process.argv[2];
const app = readFileSync(script, "utf8");
const html = readFileSync(path.join(path.dirname(script), "../index.html"), "utf8");
const ids = Array.from(html.matchAll(/\bid="([^"]+)"/g), ([, id]) => id);
const images = ["ieditor/source.png", "ieditor/reference.png"];
const defaults = {model: "model.safetensors", text_encoder: "encoder.safetensors"};
const config = (missing) => ({alive: true, defaults, samplers: ["euler_ancestral", "heun"], missing});
const tick = () => new Promise(setImmediate);
const response = (data, status = 200) => ({ok: status < 400, status, json: async () => data});

function makeServer() {
  return {
    state: {prompt: "Saved text", images, sampler_name: "heun", revision: 1},
    online: true,
    sent: [],
    saved: [],
    requests: [],
    getModels: async () => config([]),
    getJobs: async () => ({jobs: []}),
    getCalendar: async () => ({days: [], total: 0}),
    getActive: async () => ({jobs: []}),
    getJob: (id) => ({prompt_id: id}),
    getState() { return this.state; },
    async fetch(url, options = {}) {
      this.requests.push([url, options]);
      if (url.startsWith("api/jobs/page?")) return response(await this.getJobs(new URLSearchParams(url.split("?")[1])));
      if (url.startsWith("api/jobs/calendar?")) return response(await this.getCalendar(new URLSearchParams(url.split("?")[1])));
      switch (url) {
        case "api/config": return response(await this.getModels());
        case "api/comfyui/status": return response({alive: this.online});
        case "api/state": {
          if (options.method !== "PUT") return response(await this.getState());
          const draft = JSON.parse(options.body);
          this.saved.push({draft, keepalive: options.keepalive});
          if (draft.revision !== this.state.revision) {
            return response({detail: {code: "draft_conflict", draft: this.state}}, 409);
          }
          this.state = {...draft, revision: draft.revision + 1};
          return response({revision: this.state.revision});
        }
        case "api/jobs/health": return response(this.historyHealth || {status: "ok"});
        case "api/jobs/recover": return response(await this.recoverJobs());
        case "api/jobs/active": return response(await this.getActive());
        case "api/jobs/status": {
          const {prompt_ids} = JSON.parse(options.body);
          return response({statuses: Object.fromEntries(prompt_ids.map((id) => [id, {state: "running"}]))});
        }
        case "api/generate": {
          this.sent.push(JSON.parse(options.body));
          return response({prompt_id: "edited", seed: 42, created_at: Date.now() / 1000});
        }
        default:
          if (url.startsWith("api/jobs/")) return response(await this.getJob(url.slice("api/jobs/".length)));
          throw new Error(`Unexpected request: ${url}`);
      }
    },
  };
}

function startEditor(server, search = "") {
  const elements = new Map(ids.map((id) => [id, {
    value: "", handlers: {}, attributes: {}, dataset: {}, classList: {toggle() {}},
    addEventListener(event, handler) { this.handlers[event] = handler; },
    setAttribute(name, val) { this.attributes[name] = val; },
    getAttribute(name) { return this.attributes[name]; },
    removeAttribute(name) { delete this.attributes[name]; },
    replaceChildren(...options) { this.value = options[0]?.value || ""; },
    checkValidity: () => true,
    reportValidity: () => true,
  }]));
  const get = (id) => elements.get(id);
  const listeners = new Map(), polls = new Map(), timeouts = new Map();
  let visibleJobs = [], nextTimer = 0, historyOptions, historyViewOptions;
  const document = {getElementById: get, addEventListener: (event, fn) => listeners.set(event, fn)};
  const window = {
    addEventListener: (event, fn) => listeners.set(event, fn),
    createStudioResultReceiver: () => ({receiveLocation: () => false}),
    createEditorHistory: (_root, options) => {
      historyOptions = options;
      return {render(jobs, _selected, _now, viewOptions) {
        visibleJobs = Array.from(jobs); historyViewOptions = viewOptions;
      }};
    },
    createBackgroundPoll: (task, interval) => polls.set(interval, task),
    location: {search},
    confirm: () => true,
  };
  vm.runInNewContext(app, {
    window, document, fetch: server.fetch.bind(server), AbortSignal, URLSearchParams, Date,
    I18N: {init: async () => {}, getLanguage: () => "ru"},
    t: (key, values = {}) => key.replace(/\{(\w+)\}/g, (_match, name) => values[name]),
    Option: function (_label, value) { this.value = value; },
    setInterval() {},
    setTimeout(task, delay) { timeouts.set(++nextTimer, {task, delay}); return nextTimer; },
    clearTimeout(id) { timeouts.delete(id); },
  });
  listeners.get("DOMContentLoaded")();
  return {
    get, polls, window,
    jobs: () => visibleJobs,
    history: () => ({options: historyOptions, view: historyViewOptions}),
    submit: () => get("editForm").handlers.submit({preventDefault() {}}),
    edit(prompt) { get("prompt").value = prompt; get("editForm").handlers.input(); },
    hide() { document.hidden = true; listeners.get("visibilitychange")(); },
    debounce(targetDelay = 400) {
      for (const [id, {task, delay}] of timeouts) {
        if (delay === targetDelay) { timeouts.delete(id); task(); }
      }
      return tick();
    },
  };
}

async function testModelReadiness() {
  const server = makeServer();
  server.getModels = async () => config(["model.safetensors", "encoder.safetensors"]);
  const editor = startEditor(server);
  const {get} = editor;
  await tick();
  assert.equal(get("prompt").value, "Saved text");
  assert.equal(get("modelWarning").hidden, false);
  assert.match(get("modelWarningText").textContent, /model\.safetensors, encoder\.safetensors/);
  assert.equal(get("generate").disabled, true);
  await editor.submit();
  assert.equal(server.sent.length, 0);

  editor.edit("Keep this new prompt");
  server.getModels = async () => { throw new Error("Temporary request failure"); };
  await get("checkModels").handlers.click();
  assert.equal(get("generate").disabled, true);
  assert.equal(get("checkModels").disabled, false);
  assert.equal(get("modelWarning").hidden, false);

  let resolveConfig;
  server.getModels = () => new Promise((resolve) => { resolveConfig = resolve; });
  const check = get("checkModels").handlers.click();
  assert.equal(get("checkModels").disabled, true);
  assert.equal(get("generate").disabled, true);
  resolveConfig({...config([]), samplers: ["euler_ancestral"]});
  await check;
  assert.equal(get("modelWarning").hidden, true);
  assert.equal(get("generate").disabled, false);
  await editor.submit();
  assert.deepEqual(server.sent[0].images, images);
  assert.equal(server.sent[0].prompt, "Keep this new prompt");
  assert.equal(server.sent[0].sampler_name, "heun");

  server.online = false;
  await editor.polls.get(6000)();
  assert.equal(get("generate").disabled, true);
  server.online = true;
  server.getModels = async () => config(["model.safetensors"]);
  await editor.polls.get(6000)();
  await tick();
  assert.equal(get("generate").disabled, true);
  assert.equal(get("modelWarning").hidden, false);
  assert.match(get("modelWarningText").textContent, /model\.safetensors/);
}

async function testDelayedModelsAndHistory() {
  const server = makeServer();
  let finishModels, finishHistory;
  const delayedModels = new Promise((resolve) => { finishModels = resolve; });
  const delayedHistory = new Promise((resolve) => { finishHistory = resolve; });
  server.getModels = () => delayedModels;
  server.getJobs = () => delayedHistory;
  const editor = startEditor(server);
  await tick();
  assert.equal(editor.get("draftFields").disabled, false);
  assert.equal(editor.get("generate").disabled, true);
  editor.edit("Edit while both requests are pending");
  editor.get("sampler").value = "dpmpp_2m";
  await editor.debounce();
  assert.equal(server.state.prompt, "Edit while both requests are pending");
  assert.deepEqual(server.state.images, images);
  assert.equal(server.state.sampler_name, "dpmpp_2m");

  const reloaded = startEditor(server);
  await tick();
  assert.equal(reloaded.get("prompt").value, server.state.prompt);
  assert.equal(reloaded.get("imageCount").textContent, "2 / 2");
  assert.equal(reloaded.get("generate").disabled, true);

  finishModels({...config([]), samplers: ["euler_ancestral"]});
  await tick();
  assert.equal(editor.get("sampler").value, "dpmpp_2m");
  assert.equal(editor.get("generate").disabled, false);
  await editor.submit();
  finishHistory({jobs: [
    {prompt_id: "edited", created_at: Date.now() / 1000},
    {prompt_id: "older", created_at: 1700000000, result: {state: "cancelled"}},
  ]});
  await tick();
  assert.deepEqual(editor.jobs().map((job) => job.prompt_id), ["edited", "older"]);
  assert.equal(editor.jobs()[0].state, "running");
}

async function testFailedStartupReads() {
  const server = makeServer();
  server.getState = () => { throw new Error("Draft file unavailable"); };
  server.getJobs = () => { throw new Error("History file unavailable"); };
  const editor = startEditor(server);
  await tick();
  assert.equal(editor.get("draftFields").disabled, true);
  assert.equal(editor.get("generate").disabled, true);
  assert.equal(editor.get("retryDraft").hidden, false);
  assert.equal(editor.get("retryHistory").hidden, false);
  editor.edit("Ignored before successful restoration");
  assert.equal(await editor.window.flushIEditorDraft(), true);
  assert.equal(server.saved.length, 0);
  assert.equal(server.state.prompt, "Saved text");

  server.getState = () => server.state;
  editor.get("retryDraft").handlers.click();
  await tick();
  assert.equal(editor.get("prompt").value, "Saved text");
  assert.equal(editor.get("generate").disabled, false);
  assert.equal(editor.get("historyNotice").hidden, false);

  server.getJobs = () => ({jobs: []});
  editor.get("retryHistory").handlers.click();
  await tick();
  assert.equal(editor.get("historyNotice").hidden, true);
}

async function testConcurrentSessions() {
  const server = makeServer();
  const desktop = startEditor(server);
  const phone = startEditor(server);
  await tick();

  desktop.edit("Desktop draft");
  desktop.hide();
  await tick();
  assert.equal(server.state.prompt, "Desktop draft");
  assert.equal(server.saved.at(-1).keepalive, true);
  phone.edit("Phone draft");
  await phone.debounce();
  assert.equal(phone.get("draftNotice").hidden, false);
  assert.equal(server.state.prompt, "Desktop draft");
  assert.equal(phone.get("prompt").value, "Phone draft");
  assert.equal(await phone.window.flushIEditorDraft(), false);
  phone.get("useServerDraft").handlers.click();
  assert.equal(phone.get("prompt").value, "Desktop draft");
  assert.equal(phone.get("imageCount").textContent, "2 / 2");
  assert.equal(phone.get("draftNotice").hidden, true);

  desktop.edit("Desktop draft again");
  await desktop.window.flushIEditorDraft();
  phone.edit("Phone draft again");
  await phone.debounce();
  phone.get("keepDraft").handlers.click();
  await tick();
  assert.equal(server.state.prompt, "Phone draft again");
  assert.deepEqual(server.state.images, images);
  assert.equal(phone.get("draftNotice").hidden, true);
}

async function testHistoryRecovery() {
  const server = makeServer();
  server.historyHealth = {status: "corrupt", backup_available: true, stale: true, snapshot_at: 1700000000};
  server.getJobs = () => ({jobs: [], history: server.historyHealth});
  server.recoverJobs = () => {
    server.historyHealth = {status: "ok"};
    const restored = {jobs: [{prompt_id: "restored", created_at: 1700000000, result: {state: "cancelled"}}], history: server.historyHealth};
    server.getJobs = () => restored;
    return restored;
  };
  const editor = startEditor(server);
  await tick();
  assert.match(editor.get("historyNoticeText").textContent, /повреждён/);
  assert.equal(editor.get("recoverHistory").hidden, false);
  editor.get("recoverHistory").handlers.click();
  await tick();
  assert.equal(editor.get("historyNotice").hidden, true);
  assert.deepEqual(editor.jobs().map((job) => job.prompt_id), ["restored"]);
}

async function testArchivePaginationAndDirectLink() {
  const server = makeServer();
  const id = "00000000-0000-4000-8000-000000000001";
  const older = {prompt_id: id, created_at: 1700000000, prompt: "Archived prompt", seed: 8,
    result: {state: "done", images: [{url: "api/image?id=older", filename: "old.png"}]}};
  const newest = {prompt_id: "latest", created_at: 1800000001, prompt: "Top preview", result: {state: "cancelled"}};
  const ongoing = {prompt_id: "ongoing", created_at: 1800000002, prompt: "Queued edit"};
  let releaseFirstPage;
  const scheduledPage = new Promise((resolve) => { releaseFirstPage = resolve; });
  server.getJob = (jobId) => jobId === id ? older : newest;
  server.getActive = () => ({jobs: [ongoing]});
  server.getCalendar = (params) => ({days: [{date: "2023-11-15", count: 53}], total: params.get("q") ? 1 : 53});
  server.getJobs = (params) => {
    if (params.get("date") === "2023-11-15" || params.get("q")) return {jobs: [older], next_cursor: null};
    if (params.get("cursor") === "next") return {jobs: [newest, older], next_cursor: null};
    return scheduledPage;
  };
  const editor = startEditor(server, `?prompt_id=${id}`);
  await tick();
  assert.equal(editor.get("resultImage").src, "api/image?id=older", "direct link opens before first page arrives");
  assert.match(server.requests.find(([url]) => url.startsWith("api/jobs/page"))[0], /limit=50/);
  assert.equal(server.requests.some(([url]) => url === "api/jobs"), false);
  releaseFirstPage({jobs: [newest], next_cursor: "next"});
  await tick();
  assert.equal(editor.get("historyMore").hidden, false);
  assert.equal(editor.history().view.days[0].count, 53);
  editor.get("historyMore").handlers.click();
  await tick();
  assert.equal(editor.jobs().filter((job) => job.prompt_id === "latest").length, 1);
  assert.equal(editor.get("historyMore").hidden, true);
  assert.equal(editor.get("resultImage").src, "api/image?id=older");

  editor.history().options.openDay("2023-11-15");
  await tick();
  assert.equal(server.requests.some(([url]) => url.includes("date=2023-11-15")), true);
  await editor.polls.get(2000)();
  const batch = server.requests.find(([url]) => url === "api/jobs/status");
  assert.deepEqual(JSON.parse(batch[1].body), {prompt_ids: ["ongoing"]});

  editor.get("historySearch").value = "Archived prompt";
  editor.get("historySearch").handlers.input();
  await editor.debounce(250);
  assert.equal(server.requests.some(([url]) => url.includes("q=Archived+prompt")), true);
  assert.deepEqual(editor.jobs().map((job) => job.prompt_id), [id]);
  editor.get("historyDate").value = "2023-11-15";
  editor.get("historyDate").handlers.change();
  await tick();
  assert.equal(server.requests.some(([url]) => url.includes("date=2023-11-15") && url.includes("q=Archived+prompt")), true);
  assert.equal(await editor.window.openStudioJob(id), true);
}

async function test() {
  await testModelReadiness();
  await testDelayedModelsAndHistory();
  await testFailedStartupReads();
  await testConcurrentSessions();
  await testHistoryRecovery();
  await testArchivePaginationAndDirectLink();
}
test().catch((error) => { console.error(error); process.exitCode = 1; });
