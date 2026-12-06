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
    getModels: async () => config([]),
    getJobs: async () => ({jobs: []}),
    getState() { return this.state; },
    async fetch(url, options = {}) {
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
        case "api/jobs": return response(await this.getJobs());
        case "api/jobs/health": return response(this.historyHealth || {status: "ok"});
        case "api/jobs/recover": return response(await this.recoverJobs());
        case "api/generate": {
          this.sent.push(JSON.parse(options.body));
          return response({prompt_id: "edited", seed: 42, created_at: Date.now() / 1000});
        }
        case "api/generate/edited/status": return response({state: "running"});
        default: throw new Error(`Unexpected request: ${url}`);
      }
    },
  };
}

function startEditor(server) {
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
  let visibleJobs = [], nextTimer = 0;
  const document = {getElementById: get, addEventListener: (event, fn) => listeners.set(event, fn)};
  const window = {
    addEventListener: (event, fn) => listeners.set(event, fn),
    createEditorHistory: () => ({render(jobs) { visibleJobs = Array.from(jobs); }}),
    createBackgroundPoll: (task, interval) => polls.set(interval, task),
    location: {search: ""},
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
    submit: () => get("editForm").handlers.submit({preventDefault() {}}),
    edit(prompt) { get("prompt").value = prompt; get("editForm").handlers.input(); },
    hide() { document.hidden = true; listeners.get("visibilitychange")(); },
    debounce() {
      for (const [id, {task, delay}] of timeouts) {
        if (delay === 400) { timeouts.delete(id); task(); }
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
    return {jobs: [{prompt_id: "restored", created_at: 1700000000, result: {state: "cancelled"}}], history: server.historyHealth};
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

async function test() {
  await testModelReadiness();
  await testDelayedModelsAndHistory();
  await testFailedStartupReads();
  await testConcurrentSessions();
  await testHistoryRecovery();
}
test().catch((error) => { console.error(error); process.exitCode = 1; });
