// Focused browserless checks for active-only inventory polling and app-note work.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('script.blood', 'utf8').split('<script>')[1].split('</script>')[0];
const adapter = fs.readFileSync('client_host.blood', 'utf8').split('<script>')[1].split('</script>')[0];
const moduleBytes = fs.readFileSync(process.argv[2] || 'out/client-v1.wasm');
const clientModule = new WebAssembly.Module(moduleBytes);

class Node {
  children = [];
  dataset = {};
  style = { setProperty() {} };
  classList = {
    _set: new Set(),
    add(...xs) { xs.forEach(x => this._set.add(x)); },
    remove(...xs) { xs.forEach(x => this._set.delete(x)); },
    toggle(x, force) {
      const on = force === undefined ? !this._set.has(x) : !!force;
      if (on) this._set.add(x); else this._set.delete(x);
      return on;
    },
    contains(x) { return this._set.has(x); }
  };
  parentNode = null;
  hidden = false;
  open = false;
  value = '';
  className = '';
  constructor(id = '') {
    this.id = id;
    this.attrs = new Map();
  }
  append(...items) {
    for (const item of items) {
      if (item && typeof item === 'object') { item.parentNode = this; this.children.push(item); }
      else this.children.push({ textContent: String(item) });
    }
  }
  prepend(...items) { this.children.unshift(...items); }
  replaceChildren(...items) {
    for (const c of this.children) if (c && typeof c === 'object') c.parentNode = null;
    this.children = [];
    this.append(...items);
  }
  insertBefore(item, next) {
    const old = this.children.indexOf(item);
    if (old !== -1) this.children.splice(old, 1);
    const at = next ? this.children.indexOf(next) : -1;
    if (at === -1) this.children.push(item); else this.children.splice(at, 0, item);
    item.parentNode = this;
    return item;
  }
  remove() {
    if (this.parentNode) this.parentNode.children = this.parentNode.children.filter(c => c !== this);
    this.parentNode = null;
  }
  setAttribute(k, v) { this.attrs.set(k, String(v)); }
  getAttribute(k) { return this.attrs.get(k) ?? null; }
  removeAttribute(k) { this.attrs.delete(k); }
  addEventListener() {}
  focus() {}
  select() {}
  scrollIntoView() {}
  showModal() { this.open = true; }
  close() { this.open = false; }
  createTHead() {
    const head = new Node();
    this.tHead = head;
    this.append(head);
    return head;
  }
  createTBody() {
    const body = new Node();
    this.tBodies = [body];
    this.append(body);
    return body;
  }
  get firstChild() { return this.children[0] ?? null; }
  get lastChild() { return this.children.at(-1) ?? null; }
  get nextSibling() {
    if (!this.parentNode) return null;
    const list = this.parentNode.children;
    return list[list.indexOf(this) + 1] ?? null;
  }
  get cells() { return this.children; }
  get rows() { return this.children; }
  set textContent(value) {
    this.value = value;
    for (const c of this.children) if (c && typeof c === 'object') c.parentNode = null;
    this.children = [];
  }
  get textContent() { return (this.value ?? '') + this.children.map(n => n.textContent ?? '').join(''); }
}

function setup({ limited = false } = {}) {
  const ids = {};
  const document = {
    createElement: () => new Node(),
    createElementNS: () => new Node(),
    getElementById: id => ids[id] ??= new Node(id),
    querySelectorAll: () => [],
    addEventListener() {},
    documentElement: new Node()
  };
  document.hidden = false;
  for (const view of ['stacks', 'containers', 'images', 'volumes', 'networks', 'history']) {
    const anchor = new Node();
    anchor.dataset.view = view;
    document.getElementById('views').append(anchor);
    const tab = document.getElementById('nav-' + view);
    tab.append(new Node(), new Node(), new Node());
  }
  document.getElementById('attention').append(new Node());
  document.getElementById('ask').open = false;
  document.getElementById('inspect').open = false;
  const requests = [];
  const handlers = new Map();
  const context = vm.createContext({
    document,
    window: {},
    location: { hash: '', hostname: 'dock.fixture', href: 'http://dock.fixture/' },
    history: { state: null, replaceState() {}, pushState() {}, back() {} },
    addEventListener() {},
    scrollTo() {},
    setInterval() {},
    setTimeout,
    clearTimeout,
    matchMedia: () => ({ matches: false }),
    onhashchange: null,
    ResizeObserver: class { observe() {} },
    WebAssembly, TextEncoder, TextDecoder, AbortSignal,
    client: new WebAssembly.Instance(clientModule),
    __requests: requests,
    __handlers: handlers
  });
  context.fetch = async (path, options) => {
    requests.push(path);
    const endpoint = path.split('?')[0];
    const handler = handlers.get(endpoint) || handlers.get('*');
    const reply = handler ? handler(path, options) : { status: 200, body: [] };
    const value = await reply;
    return {
      ok: value.status >= 200 && value.status < 300,
      status: value.status,
      json: async () => value.body
    };
  };
  const counts = {};
  context.__counts = counts;
  const prelude = adapter + `
globalThis.window = globalThis;
DockClient.attach(client);
const __run = DockClient.run;
DockClient.run = (op, input) => { globalThis.__counts[op] = (globalThis.__counts[op] || 0) + 1; return __run(op, input); };
`;
  const injected = source.replace('  window.HD = {', () => `
  globalThis.fixture = {
    get data() { return data; },
    get view() { return view; },
    setView(v) { view = v; },
    get session() { return session; },
    get started() { return started; },
    setStarted(v) { started = v; },
    get online() { return online; },
    setOnline(v) { online = v; },
    setSigned(v) { signed = v; },
    get inventory() { return inventory; },
    get refreshInventory() { return refreshInventory; },
    identity, loadInventory, requestInventory, reload, change, render, appNote, badge, badges, timeline,
    makeStack, stack, setLimited(v) { data.limited = v; },
    row(v, x) { const old = view; view = v; const tr = makeRecord(); try { record(tr, x); } finally { view = old; } return tr; },
    tabText(v) { return tabs[v].lastChild.textContent; }
  };
  window.HD = {`);
  vm.runInContext(prelude + '\n' + injected, context);
  const fixture = context.fixture;
  if (limited) fixture.setLimited(true);
  fixture.setStarted(true);
  fixture.setOnline(true);
  return { context, fixture, requests, handlers, document, counts };
}

const tick = () => new Promise(resolve => setImmediate(resolve));
async function settle() { for (let i = 0; i < 8; i++) await tick(); }
const json = body => ({ status: 200, body });
const overview = {
  host: 'host', docker: 'fixture', version: 'test', passwordless_lan: false, actions_allowed: false, manage_allowed: false,
  shell_allowed: false, limited: false, app_health: { state: 'disabled' }, observations: [], stacks: [], containers: [],
  usage: [], cores: 1, memory: 1, step: 5, now: 1, level: 1, dashboard: {
    children: [], loose: [], loose_running: 0, running: [], stopped: [], attention: [], engine_attention: [],
    unhealthy: 0, engine_unhealthy: 0, restarting: 0, blocked: 0
  }
};

(async () => {
  // Active navigation loads only the new view (history included), never unrelated inventory.
  {
    const { context, fixture, requests, handlers, document } = setup();
    handlers.set('*', () => json([]));
    handlers.set('/api/images', () => json([{ id: 'img', tags: ['one'], size: 10, created: 1, used: false }]));
    handlers.set('/api/volumes', () => json([{ name: 'data', driver: 'local', used: true, stack: null }]));
    handlers.set('/api/history', () => json([{ at: 2, action: 'deploy', kind: 'stack', target: 'fixture', source: 'web', seconds: 1, ok: true }]));
    handlers.set('/api/overview', () => json(overview));
    context.__fixture = fixture;
    fixture.data.observations = [];
    document.getElementById('overview').hidden = true;
    context.location.hash = '#stacks';
    fixture.change();
    await settle();
    assert.deepEqual(requests, [], 'stacks view uses the overview, not inventory reads');
    assert.equal(fixture.tabText('images'), '—');

    context.location.hash = '#images';
    fixture.change();
    await settle();
    assert.deepEqual(requests, ['/api/images'], 'navigation lazily reads only images');
    assert.equal(fixture.data.images.length, 1);
    assert.equal(fixture.tabText('images'), '1');
    assert.equal(fixture.tabText('history'), '—');

    context.location.hash = '#stacks';
    fixture.change();
    await settle();
    assert.deepEqual(requests, ['/api/images'], 'returning to stacks adds no inventory work');

    fixture.data.observations = [{ at: 1, action: 'image update', kind: 'container', target: 'fixture', source: 'docker', result: 'observed', before: null, after: null }];
    context.location.hash = '#history';
    fixture.change();
    await settle();
    assert.deepEqual(requests, ['/api/images', '/api/history'], 'history is active inventory and merges observations');
    assert.equal(fixture.data.history.length, 1);
    assert.equal(fixture.tabText('history'), '2');
    assert.equal(fixture.tabText('volumes'), '—');

    fixture.reload();
    await settle();
    assert.deepEqual(requests, ['/api/images', '/api/history', '/api/overview', '/api/icons', '/api/history'],
      'explicit refresh refreshes the active view only');
  }

  // Stack-limited accounts only read history while history is active; badges stay safe dashes.
  {
    const { context, fixture, requests, handlers, document } = setup({ limited: true });
    handlers.set('*', () => json([]));
    handlers.set('/api/history', () => json([{ at: 3, action: 'deploy', kind: 'stack', target: 'fixture', source: 'web', ok: true }]));
    handlers.set('/api/overview', () => json({ ...overview, limited: true }));
    document.getElementById('overview').hidden = true;
    context.location.hash = '#images';
    fixture.change();
    await settle();
    assert.deepEqual(requests, [], 'limited images view performs no forbidden inventory read');
    assert.equal(fixture.tabText('images'), '—');

    context.location.hash = '#history';
    fixture.change();
    await settle();
    assert.deepEqual(requests, ['/api/history'], 'limited history view reads allowed history only');
    assert.equal(fixture.tabText('history'), '1');
    assert.equal(fixture.tabText('images'), '—');
  }

  // A stale session reply must not populate data or badges for the new server/session.
  {
    const { fixture, requests, handlers, context } = setup();
    let release;
    const held = new Promise(resolve => { release = resolve; });
    handlers.set('*', () => json([]));
    handlers.set('/api/images', async () => { await held; return json([{ id: 'old', tags: ['old'], size: 1, created: 1, used: false }]); });
    context.location.hash = '#images';
    fixture.change();
    await settle();
    assert.deepEqual(requests, ['/api/images']);
    fixture.identity('server', 'two');
    release();
    await settle();
    assert.equal(fixture.data.images, undefined, 'stale session inventory reply discarded');
    assert.equal(fixture.tabText('images'), '—', 'stale session reply does not change badge');
  }

  // Navigating away while a read is pending discards that stale view reply, then loads the new view.
  {
    const { fixture, requests, handlers, context } = setup();
    let release;
    const held = new Promise(resolve => { release = resolve; });
    handlers.set('*', () => json([]));
    handlers.set('/api/images', async () => { await held; return json([{ id: 'old', tags: ['old'], size: 1, created: 1, used: false }]); });
    handlers.set('/api/volumes', () => json([{ name: 'data', driver: 'local', used: true, stack: null }]));
    context.location.hash = '#images';
    fixture.change();
    await settle();
    context.location.hash = '#volumes';
    fixture.change();
    assert.deepEqual(requests, ['/api/images']);
    release();
    await settle();
    assert.equal(fixture.data.images, undefined, 'stale view reply discarded');
    assert.deepEqual(fixture.data.volumes, [{ name: 'data', driver: 'local', used: true, stack: null }]);
    assert.deepEqual(requests, ['/api/images', '/api/volumes']);
    assert.equal(fixture.tabText('images'), '—');
    assert.equal(fixture.tabText('volumes'), '1');
  }

  // Unrelated containers and unchanged app rows do not repeat the app-status projection.
  {
    const { fixture, counts } = setup();
    fixture.setOnline(true);
    const feed = { at: 1000, state: 'fresh', apps: [
      { name: 'plex', ok: false, since: 880, failure_seconds: 120, last_ok: 860 },
      { name: 'sonarr', ok: true, since: 900, failure_seconds: null, last_ok: 1000 }
    ] };
    fixture.data.app_health = feed;
    const card = fixture.makeStack();
    const plex = { name: 'plex', state: 'running', status: 'Up', health: 'healthy', ports: [], image: 'example', created: 1 };
    const web = { name: 'web', state: 'running', status: 'Up', health: 'healthy', ports: [], image: 'example', created: 1 };
    const group = { name: 'fixture', running: 2, total: 2, state: 'running', drift: 'none observed', children: [plex, web] };
    const before = counts[75] || 0;
    fixture.stack(card, group);
    const initial = (counts[75] || 0) - before;
    assert.equal(initial, 1, 'unrelated web container never invokes the app projection');
    assert.match(card.textContent, /App: failed for 2 min/);

    counts[75] = 0;
    fixture.stack(card, group);
    assert.equal(counts[75] || 0, 0, 'unchanged stack rows skip appNote entirely');

    fixture.data.app_health = { at: 1000, state: 'fresh', apps: [
      { name: 'plex', ok: false, since: 880, failure_seconds: 180, last_ok: 860 },
      { name: 'sonarr', ok: true, since: 900, failure_seconds: null, last_ok: 1000 }
    ] };
    fixture.stack(card, group);
    assert.equal(counts[75] || 0, 1, 'only the changed app container reprojects; unrelated web is skipped');
    assert.match(card.textContent, /App: failed for 3 min/);

    counts[75] = 0;
    const row = fixture.row('containers', plex);
    const second = fixture.row('containers', plex);
    assert.equal(counts[75] || 0, 0, 'cached app presentation applies to a fresh row without WASM work');
    assert.equal(row.textContent, second.textContent);
  }

  console.log('Telemetry inventory fixtures passed');
})().catch(e => { console.error(e); process.exitCode = 1; });
