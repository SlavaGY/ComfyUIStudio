const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const vm = require("node:vm");

const prompt = "00000000-0000-4000-8000-000000000001";
const callbacks = new Map(), applied = [], errors = [];
let lastUrl, dialogs = 0, hasSource = false, finishReady, fail = false;
const addReference = {};
const dialog = {
  addEventListener(event, callback, options) {
    assert.equal(options.once, true);
    callbacks.set(event, callback);
  },
  showModal() { dialogs++; },
  close(value) {
    this.returnValue = value;
    const callback = callbacks.get("close");
    callbacks.delete("close");
    callback();
  },
};
const window = {
  location: {href: `http://localhost/apps/ieditor/?token=example&source=imagine&prompt_id=${prompt}&output_index=2`},
  history: {state: null, replaceState(_state, _title, url) { lastUrl = url; }},
};
vm.runInNewContext(readFileSync(process.argv[2], "utf8"), {
  window, URL, document: {getElementById: (id) => id === "studioResultDialog" ? dialog : addReference},
});
const ready = new Promise((resolve) => { finishReady = resolve; });
const receiver = window.createStudioResultReceiver({
  ready: () => ready,
  hasSource: () => hasSource,
  async accept(request, index) {
    if (fail) throw new Error("Unavailable result");
    applied.push([JSON.parse(JSON.stringify(request)), index]);
  },
  onError: (error) => errors.push(error.message),
});
const request = {source: "imagine", prompt_id: prompt, output_index: 2};
const tick = () => new Promise(setImmediate);

async function test() {
  assert.equal(await receiver.receiveStudioResult({...request, source: "other"}), false);
  assert.equal(await receiver.receiveStudioResult({...request, output_index: -1}), false);
  assert.equal(receiver.receiveLocation(), true);
  assert.equal(lastUrl.href, "http://localhost/apps/ieditor/?token=example");
  const waiting = receiver.receiveStudioResult(request);
  assert.equal(receiver.receiveStudioResult(request), waiting);
  await tick();
  assert.equal(dialogs, 0, "wait for draft restoration");
  finishReady();
  await tick();
  assert.equal(dialogs, 1);
  assert.equal(addReference.disabled, true);
  dialog.close("cancel");
  assert.equal(await waiting, false);
  assert.deepEqual(applied, []);

  hasSource = true;
  fail = true;
  const refused = receiver.receiveStudioResult(request);
  await tick();
  assert.equal(addReference.disabled, false);
  dialog.close("source");
  assert.equal(await refused, false);
  assert.deepEqual(applied, []);
  assert.deepEqual(errors, ["Unavailable result"]);

  fail = false;
  const accepted = receiver.receiveStudioResult(request);
  await tick();
  dialog.close("reference");
  assert.equal(await accepted, true);
  assert.deepEqual(applied, [[request, 1]], "send the selected third output to the reference slot once");
  assert.equal(await receiver.receiveStudioResult(request), true);
  assert.equal(dialogs, 3);
}
test().catch((error) => { console.error(error); process.exitCode = 1; });
