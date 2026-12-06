const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

// Track DOM mutations, including src assignments, to catch the original flicker.
let moves = 0, sourceWrites = 0;
class Element {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.attributes = {}; this.dataset = {};
    this.classList = {toggle() {}}; this.handlers = {};
  }
  append(...nodes) { for (const node of nodes) this.insertBefore(node, null); }
  insertBefore(node, before) {
    moves++;
    if (node.parent) node.remove();
    const index = before ? this.children.indexOf(before) : this.children.length;
    this.children.splice(index, 0, node); node.parent = this;
  }
  remove() { this.parent.children.splice(this.parent.children.indexOf(this), 1); this.parent = null; }
  replaceChildren(...nodes) { for (const child of [...this.children]) child.remove(); this.append(...nodes); }
  get lastElementChild() { return this.children.at(-1); }
  setAttribute(key, value) { this.attributes[key] = value; }
  getAttribute(key) { return this.attributes[key]; }
  set src(value) { sourceWrites++; this.attributes.src = value; }
  addEventListener(event, handler) { this.handlers[event] = handler; }
}
const window = {I18N: {getLanguage: () => "ru"}};
vm.runInNewContext(fs.readFileSync(process.argv[2], "utf8"), {
  window, document: {createElement: (tag) => new Element(tag)}, Date, t: (key) => key,
});
const job = (id, year, month, day, extra = {}) => ({
  prompt_id: id, created_at: new Date(year, month - 1, day, 12).getTime() / 1000,
  image_count: 1, prompt: id, state: "done", images: [{url: `api/image?filename=${id}.png`}], ...extra,
});
const today = job("today", 2026, 11, 13), yesterday = job("yesterday", 2026, 11, 12);
const october = job("october", 2026, 10, 1), old = job("old", 2025, 11, 13);
const now = new Date(2026, 10, 13, 18);
const groups = window.editorHistoryGroups([old, october, yesterday, today], now);
assert.equal(groups[0].prompt_id, "today");
assert.equal(groups[1].key, "day-2026-10-12");
assert.equal(groups[2].key, "month-2026-9");
assert.equal(groups[2].children[0].children[0].prompt_id, "october");
assert.equal(groups[3].key, "month-2025-10");
const leap = window.editorHistoryGroups([job("leap", 2024, 2, 29)], new Date(2024, 2, 1));
assert.equal(leap[0].children[0].key, "day-2024-1-29");
const newYear = window.editorHistoryGroups([job("dec", 2025, 12, 31)], new Date(2026, 0, 1));
assert.equal(newYear[0].key, "month-2025-11");

const root = new Element("div");
let selected;
const view = window.createEditorHistory(root, {onSelect: (job) => selected = job, statusLabel: (job) => job.state});
const pending = job("pending", 2026, 11, 13, {state: "running", images: []});
const jobs = [pending, today, yesterday, october];
view.render(jobs, today, now);
const todayButton = root.children[1], image = todayButton.children[0].children[0];
const dayFolder = root.children[2], monthFolder = root.children[3];
assert.equal(dayFolder.children[1].children.length, 0, "closed days have no job DOM");
assert.equal(monthFolder.children[1].children.length, 0, "closed months have no day DOM");
function toggle(folder, open) {
  folder.open = open;
  folder.handlers.toggle();
}
toggle(dayFolder, true);
assert.equal(dayFolder.children[1].children[0].dataset.jobId, "yesterday");
toggle(monthFolder, true);
const octoberDay = monthFolder.children[1].children[0];
assert.equal(octoberDay.children[1].children.length, 0);
toggle(octoberDay, true);
assert.equal(octoberDay.children[1].children[0].dataset.jobId, "october");
toggle(monthFolder, false);
assert.equal(monthFolder.children[1].children.length, 0);
toggle(monthFolder, true);
assert.equal(monthFolder.children[1].children[0].open, true, "nested expansion survives opening the month again");
toggle(monthFolder, false);
moves = sourceWrites = 0;
for (let index = 0; index < 10; index++) view.render(jobs, index % 2 ? today : pending, now);
assert.equal(moves, 0, "polls and selections must keep thumbnails attached");
assert.equal(sourceWrites, 0, "polls and selections must not reload image src");
assert.equal(dayFolder.open, true, "folder expansion must survive updates");
todayButton.handlers.click(); assert.equal(selected, today);
pending.images = [{url: "api/image?filename=finished.png"}]; pending.state = "done";
view.render(jobs, pending, now);
assert.equal(sourceWrites, 1, "only the completed job receives an image");
assert.equal(todayButton.children[0].children[0], image);
jobs.unshift(job("new", 2026, 11, 13)); view.render(jobs, pending, now);
assert.equal(root.children[2], todayButton, "new jobs must preserve existing nodes");
assert.equal(dayFolder.open, true);
view.render(jobs, today, new Date(2026, 10, 14));
assert.equal(root.children[0].key, undefined);
assert.equal(root.children[0].tagName, "details", "midnight moves today's jobs into a date folder");
assert.equal(root.children[0].children[1].children.length, 0);
toggle(root.children[0], true);
assert.equal(root.children[0].children[1].children[2].dataset.jobId, "today");
console.log("Calendar boundaries, lazy folders, stable thumbnails, selection and completion passed.");
