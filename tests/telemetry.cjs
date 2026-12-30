// Run the shipped renderers without a browser, host, credentials or network.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('script.blood', 'utf8').split('<script>')[1].split('</script>')[0];
new vm.Script(source);
class Node extends EventTarget {
  children = []; dataset = {}; style = {setProperty() {}}; classList = {add() {}, remove() {}};
  append(...items) { this.children.push(...items); }
  prepend(...items) { this.children.unshift(...items); }
  replaceChildren(...items) { this.children = items; }
  insertBefore(item) { this.append(item); }
  setAttribute() {}
  get firstChild() { return this.children[0]; }
  get lastChild() { return this.children.at(-1); }
  get cells() { return this.children; }
  set textContent(value) { this.value = value; this.children = []; }
  get textContent() { return (this.value || '') + this.children.map(n => n.textContent).join(''); }
}
const ids = {};
const document = {
  createElement: () => new Node(), createElementNS: () => new Node(),
  getElementById: id => ids[id] ??= new Node(), querySelectorAll: () => [], addEventListener() {}
};
document.getElementById('attention').append(new Node());
const context = {document, window: {}, location: {hash: ''}, addEventListener() {}, setInterval() {}, matchMedia: () => ({}), onhashchange: null,
  ResizeObserver: class {observe() {}}};
vm.runInNewContext(source.replace('  window.HD = {', () => `
  online = true;
  globalThis.fixture = {data, timeline, appStatus, problem, makeStack, stack,
    row(v, x) { view = v; const tr = makeRecord(); record(tr, x); return tr; }};
  window.HD = {`), context);
const {data, timeline, appStatus, problem, makeStack, stack, row} = context.fixture;
const c = {name:'plex', state:'running', status:'Up', health:'healthy', ports:[], image:'example'};
assert.equal(appStatus('plex'), '');
const feed = data.app_health = {at:1000, state:'fresh', apps:[
  {name:'plex', ok:false, since:880, failure_seconds:120, last_ok:860},
  {name:'sonarr', ok:true, since:900, failure_seconds:null, last_ok:1000}
]};
assert.equal(problem(c), true);
assert.match(appStatus('sonarr'), /healthy/);
assert.match(appStatus('radarr'), /missing/);
const card = makeStack();
stack(card, {name:'example', running:1, total:1, state:'running', drift:'replica configurations differ', children:[c]});
assert.match(card.textContent, /Compose drift: replica configurations differ/);
assert.match(card.textContent, /App: failed for 2 min.*Last success/);
assert.equal(card.firstChild.lastChild.children.length, 0);
stack(card, {name:'example', running:1, total:1, state:'running', drift:'unknown', children:[c]});
assert.match(card.textContent, /Compose configuration not verified/);
assert.doesNotMatch(card.textContent, /Compose drift/);
stack(card, {name:'example', running:1, total:1, state:'running', drift:'none observed', children:[c]});
assert.doesNotMatch(card.textContent, /Compose (drift|configuration)/);

const tr = row('containers', c);
assert.match(tr.textContent, /App: failed for 2 min/);
assert.equal(tr.cells[2].textContent, 'Healthy');
for (const state of ['stale', 'error', 'invalid']) {
  feed.state = state;
  assert.ok(appStatus('plex').startsWith('App: ' + state));
  assert.equal(problem(c), false);
}
data.history = [{at:700, action:'deploy', kind:'stack', target:'example', ok:true, seconds:1, source:'web'}];
data.observations = [{at:830, target:'plex', action:'image update', result:'observed', source:'docker',
  before:{at:800, cpu:0, memory:200}, after:null}];
const events = timeline();
assert.equal(events[0].at,830);
assert.match(row('history',events[0]).textContent, /Before: .*CPU.*RAM.*After: unavailable.*Observed/);
assert.match(row('history',events[1]).textContent, /Deploy stack.*Done/);
console.log('Telemetry UI fixtures passed');
