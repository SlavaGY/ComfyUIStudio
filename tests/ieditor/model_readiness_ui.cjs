const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const script = process.argv[2];
const html = readFileSync(path.join(path.dirname(script), "../index.html"), "utf8");
const elements = new Map(Array.from(html.matchAll(/\bid="([^"]+)"/g), ([, id]) => [id, {
  value: "", handlers: {}, attributes: {}, dataset: {}, classList: {toggle() {}},
  addEventListener(event, handler) { this.handlers[event] = handler; },
  setAttribute(name, val) { this.attributes[name] = val; },
  getAttribute(name) { return this.attributes[name]; },
  removeAttribute(name) { delete this.attributes[name]; },
  replaceChildren(...options) { this.value = options[0]?.value || ""; },
  reportValidity: () => true,
}]));
const get = (id) => elements.get(id);
const listeners = new Map(), polls = new Map();
const document = {getElementById: get, addEventListener: (event, fn) => listeners.set(event, fn)};
const window = {
  createEditorHistory: () => ({render() {}}),
  createBackgroundPoll: (task, interval) => polls.set(interval, task),
  location: {search: ""},
};
const defaults = {
  model: "model.safetensors", text_encoder: "encoder.safetensors", sampler_name: "euler_ancestral",
  steps: 4, megapixels: 1, cfg: 1, seed: 42, randomize_seed: false,
};
const images = ["ieditor/source.png"];
const sent = [];
let online = true;
const config = (missing) => ({alive: true, defaults, samplers: ["euler_ancestral", "heun"], missing});
let nextConfig = async () => config(["model.safetensors", "encoder.safetensors"]);
async function fetch(url, options) {
  const data = await (async () => {
    if (url === "api/config") return nextConfig();
    if (url === "api/comfyui/status") return {alive: online};
    if (url === "api/state") return {prompt: "Saved text", images, sampler_name: "heun"};
    if (url === "api/jobs") return {jobs: []};
    if (url === "api/generate") {
      sent.push(JSON.parse(options.body));
      return {prompt_id: "edited", seed: 42, created_at: Date.now() / 1000};
    }
    if (url === "api/generate/edited/status") return {state: "running"};
    throw new Error(`Unexpected request: ${url}`);
  })();
  return {ok: true, json: async () => data};
}
vm.runInNewContext(readFileSync(script, "utf8"), {
  window, document, fetch, AbortSignal, URLSearchParams, Date,
  I18N: {init: async () => {}, getLanguage: () => "ru"},
  t: (key, values = {}) => key.replace(/\{(\w+)\}/g, (_match, name) => values[name]),
  Option: function (_label, value) { this.value = value; },
  setInterval() {}, setTimeout() {}, clearTimeout() {},
});

async function test() {
  listeners.get("DOMContentLoaded")();
  await new Promise(setImmediate);
  assert.equal(get("prompt").value, "Saved text");
  assert.equal(get("modelWarning").hidden, false);
  assert.match(get("modelWarningText").textContent, /model\.safetensors, encoder\.safetensors/);
  assert.equal(get("generate").disabled, true);
  const submit = () => get("editForm").handlers.submit({preventDefault() {}});
  await submit();
  assert.equal(sent.length, 0);

  get("prompt").value = "Keep this new prompt";
  nextConfig = async () => { throw new Error("Temporary request failure"); };
  await get("checkModels").handlers.click();
  assert.equal(get("generate").disabled, true);
  assert.equal(get("checkModels").disabled, false);
  assert.equal(get("modelWarning").hidden, false);

  let resolveConfig;
  nextConfig = () => new Promise((resolve) => { resolveConfig = resolve; });
  const check = get("checkModels").handlers.click();
  assert.equal(get("checkModels").disabled, true);
  assert.equal(get("generate").disabled, true);
  resolveConfig({...config([]), samplers: ["euler_ancestral"]});
  await check;
  assert.equal(get("modelWarning").hidden, true);
  assert.equal(get("generate").disabled, false);
  await submit();
  assert.deepEqual(sent[0].images, images);
  assert.equal(sent[0].prompt, "Keep this new prompt");
  assert.equal(sent[0].sampler_name, "heun");

  online = false;
  await polls.get(6000)();
  assert.equal(get("generate").disabled, true);
  online = true;
  nextConfig = async () => config(["model.safetensors"]);
  await polls.get(6000)();
  await new Promise(setImmediate);
  assert.equal(get("generate").disabled, true);
  assert.equal(get("modelWarning").hidden, false);
  assert.match(get("modelWarningText").textContent, /model\.safetensors/);
}
test().catch((error) => { console.error(error); process.exitCode = 1; });
