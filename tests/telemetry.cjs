// Run the shipped renderers without a browser, host, credentials or network.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('script.blood', 'utf8').split('<script>')[1].split('</script>')[0];
const adapter = fs.readFileSync('client_host.blood', 'utf8').split('<script>')[1].split('</script>')[0];
const moduleBytes = fs.readFileSync(process.argv[2] || 'out/client-v1.wasm');
const clientModule = new WebAssembly.Module(moduleBytes);
assert.deepEqual(WebAssembly.Module.imports(clientModule), []);
new vm.Script(source);
class Node extends EventTarget {
  children = []; dataset = {}; style = {setProperty() {}}; classList = {add() {}, remove() {}};
  append(...items) { this.children.push(...items); }
  prepend(...items) { this.children.unshift(...items); }
  replaceChildren(...items) { this.children = items; }
  insertBefore(item) { this.append(item); }
  setAttribute() {}
  getAttribute() { return null; }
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
const context = vm.createContext({document, window: {}, location: {hash: '', hostname:'dock.fixture'}, addEventListener() {}, setInterval() {}, matchMedia: () => ({}), onhashchange: null,
  ResizeObserver: class {observe() {}}, WebAssembly, TextEncoder, TextDecoder, client: new WebAssembly.Instance(clientModule)});
vm.runInContext(adapter + '\nDockClient.attach(client);\n' + source.replace('  window.HD = {', () => `
  online = true;
  globalThis.fixture = {data, timeline, appStatus(name) { const node = el('small'); appNote(node, name); return node.textContent; },
    visibleAttention, setOnline(on) { online = on; }, makeStack, stack, size, value, state,
    row(v, x) { view = v; const tr = makeRecord(); record(tr, x); return tr; }};
  window.HD = {`), context);
const {data, timeline, appStatus, visibleAttention, setOnline, makeStack, stack, size, value, state, row} = context.fixture;
const c = {name:'plex', state:'running', status:'Up', health:'healthy', ports:[], image:'example'};
assert.equal(appStatus('plex'), '');
const feed = data.app_health = {at:1000, state:'fresh', apps:[
  {name:'plex', ok:false, since:880, failure_seconds:120, last_ok:860},
  {name:'sonarr', ok:true, since:900, failure_seconds:null, last_ok:1000}
]};
assert.equal(visibleAttention({attention:[0],engine_attention:[]}).length, 1);
setOnline(false);
assert.equal(visibleAttention({attention:[0],engine_attention:[]}).length, 0);
assert.match(appStatus('plex'), /^App: offline/);
setOnline(true);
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
assert.equal(tr.cells[2].className, 'dot ok');
assert.equal(tr.cells[6].textContent, 'Up');
const upRow = row('containers', {...c, status:'Up 2 hours (healthy)'});
assert.equal(upRow.cells[6].textContent, '2 hours');
const exitedRow = row('containers', {...c, state:'exited', status:'Exited (0) 2 minutes ago'});
assert.equal(exitedRow.cells[2].textContent, 'Exited');
assert.equal(exitedRow.cells[6].textContent, '—');
assert.equal(state({state:'running', health:'unhealthy'}), 'unhealthy');
assert.match(size(1000000), /^1[.,]0\u00a0MB$/);
assert.match(value('cpu', 155), /^15[.,]5%$/);
assert.equal(size(null), '—');
assert.equal(value('memory', null), '—');
for (const state of ['stale', 'error', 'invalid']) {
  feed.state = state;
  assert.ok(appStatus('plex').startsWith('App: ' + state));
  assert.equal(visibleAttention({attention:[],engine_attention:[]}).length, 0);
}
data.history = [{at:700, action:'deploy', kind:'stack', target:'example', ok:true, seconds:1, source:'web'}];
data.observations = [{at:830, target:'plex', action:'image update', result:'observed', source:'docker',
  before:{at:800, cpu:0, memory:200}, after:null}];
const events = timeline();
assert.equal(events[0].at,830);
assert.match(row('history',events[0]).textContent, /Before: .*CPU.*RAM.*After: unavailable.*Observed/);
assert.match(row('history',events[1]).textContent, /Deploy stack.*Done/);
const run = (op, payload) => JSON.parse(vm.runInContext(`JSON.stringify(DockClient.run(${op}, ${JSON.stringify(payload)}))`, context));
assert.deepEqual(run(2, [1,2,2,0]), [1,2,0,3]);
assert.deepEqual(run(4, {series:[[9,12,15],[3,6]], divisor:3}), [3,5,7]);
assert.deepEqual(run(5, {series:[10], large:true}), [{x:237,y:4},{x:240,y:4}]);
assert.deepEqual(run(3, {channel:'err', query:'[A]', needle:'🌊', rows:[{stream:'err',text:'🌊 [A] [A]'}]}),
  {count:2,rows:[{index:0,spans:[0,2]}]});
assert.throws(() => run(255, {}), /Invalid HemoDock client reply/);
assert.throws(() => run(1, []), /Invalid HemoDock client reply/);
const many = Array.from({length:5500}, (_, i) => i);
assert.deepEqual(run(2, many), many.slice().reverse()); // Forces the ABI output-buffer growth path.

const identity = {event:'server', session:3, revision:7, signed:true, online:true, server:'one', selected:'two'};
assert.deepEqual(run(50, {...identity, selected:'one'}), {...identity, selected:'one'});
assert.deepEqual(run(50, identity), {...identity, session:4, revision:8, server:'two'});
assert.deepEqual(run(50, {...identity, event:'signout'}), {...identity, event:'signout', session:4, revision:8, signed:false, online:false});
assert.deepEqual(run(50, {...identity, event:'login', signed:false}), {...identity, event:'login', session:4, revision:8});
const reply = {current:4, captured:4, path:'/api/overview', status:401, parsed:false, seen:true};
assert.deepEqual(run(51, reply), {action:'signout', message:'Signed out or session expired. Sign in again.'});
assert.deepEqual(run(51, {...reply, seen:false}), {action:'signout', message:''});
assert.deepEqual(run(51, {...reply, path:'/login'}), {action:'signout', message:'That token was not accepted.'});
assert.equal(run(51, {...reply, captured:3}).action, 'discard');
assert.equal(run(51, {...reply, status:0}).action, 'error');
assert.equal(run(51, {...reply, status:204, parsed:true}).action, 'accept');
assert.deepEqual(run(52, {path:'/api/overview', server:'two'}), {path:'/api/overview?server=two',view:true,timeout:12000});
assert.equal(run(52, {path:'/api/job?id=7', server:'two'}).path, '/api/job?id=7&server=two');
assert.equal(run(52, {path:'/api/job?id=7&server=one', server:'two'}).path, '/api/job?id=7&server=one');
assert.equal(run(52, {path:'/logout', server:'two'}).path, '/logout');
const poll = {kind:'overview', phase:'start', signed:true, online:true, hidden:false, active:false, pending:false, running:false};
assert.deepEqual(run(53, poll), {run:true,pending:false});
assert.deepEqual(run(53, {...poll, hidden:true}), {run:false,pending:false});
assert.deepEqual(run(53, {...poll, active:true}), {run:false,pending:true});
assert.deepEqual(run(53, {...poll, phase:'finish', pending:true}), {run:true,pending:false});
assert.deepEqual(run(53, {...poll, kind:'inventory', phase:'finish', pending:true, online:false}), {run:false,pending:true});
assert.deepEqual(run(53, {...poll, kind:'inventory', hidden:true}), {run:false,pending:false});
assert.deepEqual(run(53, {...poll, kind:'inventory', signed:false}), {run:false,pending:false});
assert.deepEqual(run(53, {...poll, kind:'inventory', online:false}), {run:false,pending:false});
assert.deepEqual(run(53, {...poll, kind:'inventory', phase:'finish', hidden:true, pending:true}), {run:false,pending:true});
assert.deepEqual(run(53, {...poll, kind:'job'}), {run:false,pending:false});
assert.deepEqual(run(53, {...poll, kind:'job', running:true}), {run:true,pending:false});
const order = {view:'history', base:['containers','stacks','images','volumes','networks','history'], limited:false};
assert.deepEqual(run(54, order), ['history']);
assert.deepEqual(run(54, {...order, view:'images'}), ['images']);
assert.deepEqual(run(54, {...order, view:'containers'}), []);
assert.deepEqual(run(54, {...order, view:'stacks'}), []);
assert.deepEqual(run(54, {...order, view:'extra'}), []);
assert.deepEqual(run(54, {...order, view:'images', limited:true}), []);
assert.deepEqual(run(54, {...order, limited:true}), ['history']);
assert.deepEqual(run(55, {connected:false, message:'Unavailable', seen:true, has_rows:true}), {label:'Offline',stale:true,timestamp:true,redraw:true});
assert.deepEqual(run(56, {}), {overview:5000,job:1000,logs:3000});
const logs = {auto:true, open:true, hidden:false, reader_hidden:false, fetching:false, paused:false, checked:true, selected:false};
assert.equal(run(57, logs), true);
assert.equal(run(57, {...logs, selected:true}), false);
assert.equal(run(57, {...logs, selected:true, auto:false}), true);
const overview = {passkey:false, passwordless:true, allowed:false, level:1, unseen_job:true, job_running:false, now:100,job_started:36,job_seconds:4};
assert.deepEqual(run(58, overview), {hide_logout:true,hide_readonly:true,show_job:true});
assert.equal(run(58, {...overview, now:101}).show_job, false);
assert.equal(run(63, {passkey:true, signed:true}), true);
assert.equal(run(63, {passkey:true, signed:false}), false);
assert.equal(run(63, {passkey:false, signed:true}), false);
const latest = {auto:true, open:true, selected:false, paused:false, checked:true, reader_hidden:false, current:7, captured:7};
assert.equal(run(59, latest), 'replace');
assert.equal(run(59, {...latest, selected:true}), 'keep');
assert.equal(run(59, {...latest, captured:6}), 'discard');

assert.deepEqual(run(60, ['Tue', 'Tue', 'Mon', 'Tue']), [
  {index:0, day:'Tue'}, {index:0, day:null}, {index:1, day:null}, {index:2, day:'Mon'}, {index:2, day:null},
  {index:3, day:'Tue'}, {index:3, day:null}
]);
assert.deepEqual(run(60, []), []);
const point = {cpu:'0,0%', memory:'1,5\u00a0MB', at:'vendredi'};
assert.equal(run(61, {action:'recreated', after:point}), 'Before: unavailable · After: 0,0% CPU · 1,5\u00a0MB RAM (vendredi)');
assert.equal(run(61, {action:'deploy', before:point}), '');
const chart = {kind:'cpu', panel:true, length:3, now:100, step:5};
const latestChart = run(62, chart);
assert.equal(latestChart.label, 'CPU history');
assert.equal(latestChart.caption, 'of one core');
assert.equal(latestChart.index, null);
assert.equal(latestChart.sample, 2);
assert.equal(run(62, {...chart, panel:false, cores:1}).caption, 'of 1 core');
assert.equal(run(62, {...chart, kind:'memory', capacity:'2,0 GB'}).caption, 'limit 2,0 GB');
assert.equal(run(62, {...chart, event:'key', key:'Tab'}).apply, false);
const left = run(62, {...chart, event:'key', key:'ArrowLeft'});
assert.equal(left.consume, true);
assert.equal(left.sample, 1);
assert.equal(left.at, 95);
assert.equal(run(62, {...chart, event:'key', key:'ArrowRight', index:left.index}).current, 2);
assert.equal(run(62, {...chart, event:'pointer', distance:2, width:476}).index, 1); // Half-sample rounds toward older sample.
assert.equal(run(62, {...chart, event:'pointer', distance:500, width:476}).index, 2);
assert.equal(run(62, {...chart, event:'pointer', distance:-1, width:476}).index, 0);
assert.equal(run(62, {...chart, length:0, index:2}).sample, null);

const inspectRows = ['🌊 [A] [A] WARNING', 'FAILED_RETRY ERROR2 WARNER', 'WARN, FATAL', 'éERROR🌊', 'QUIET']
  .map((text, i) => ({text, stream:i === 4 ? 'err' : 'out'}));
const inspect = {rows:inspectRows, query:'', needle:'', channel:''};
assert.deepEqual(run(64, inspect).rows.map(row => [row.stream, row.severity]), [
  ['stdout','warn'], ['stdout',''], ['stdout','hot'], ['stdout','hot'], ['stderr','hot']
]);
const filtered = run(64, {...inspect, query:'[A]', needle:'🌊', channel:'out'});
assert.equal(filtered.count, 2);
assert.equal(filtered.count_suffix, ' matches');
assert.deepEqual(filtered.rows, [{index:0, spans:[0,2], stream:'stdout', severity:'warn'}]);
assert.equal(run(64, {...inspect, query:'NOT HERE'}).empty, 'No matches.');
assert.equal(run(65, {count:4, index:0, delta:-1}).index, 3);
assert.equal(run(65, {count:4, index:3, delta:1}).index, 0);
assert.equal(run(65, {count:4, index:3, retained:1}).index, 1);
assert.equal(run(65, {count:4, index:3, retained:1, reset:true}).index, 0);
assert.equal(run(65, {count:0, index:3, finding:true}).empty, 'No matches');
assert.equal(run(66, {event:'scroll', checked:true, shown:true, remaining:6}).pause, false);
assert.equal(run(66, {event:'scroll', checked:true, shown:true, remaining:7}).pause, true);
assert.equal(run(66, {event:'scroll', checked:true, shown:false, remaining:7}).pause, null);
assert.equal(run(66, {event:'draw', checked:true, paused:true}).end, false);
assert.equal(run(66, {event:'jump'}).fetch, true);
const reveal = run(66, {event:'reveal', height:180, client_height:180, width:300, top:120, bottom:150, left:310, right:330});
assert.deepEqual([reveal.dx, reveal.dy], [298,60]);
assert.deepEqual(run(67, {name:'demo', rows:[{at:'ts', text:'  🌊 <tag>\ncontinuation', stream:'err'}, {text:'original case', stream:'out'}]}),
  {filename:'demo.txt', text:'ts stderr   🌊 <tag>\ncontinuation\n stdout original case'});
assert.deepEqual(run(67, {name:'demo', rows:[]}), {filename:'demo.txt', text:''});
const shortcut = {key:'F', shown:true, blocked:false, composing:false, prevented:false, control:false, meta:true,
  shift:false, alt:false, finding:false, input:false};
assert.equal(run(68, shortcut), 'open');
assert.equal(run(68, {...shortcut, composing:true}), '');
assert.equal(run(68, {...shortcut, key:'Escape', finding:true}), 'close');
assert.equal(run(68, {...shortcut, key:'Enter', input:true, shift:true}), 'previous');
// A review is tied to the selected view, session and ordered member identities.
const review = {kind:'stack', name:'fixture', state:'partial', allowed:true, ready:true,
  action:'deploy', selected:'fixture', session:3, targets:[{name:'a',identity:'old'},{name:'b',identity:'b'}]};
const plan = run(172,review);
assert.deepEqual(plan.choices.map(c=>c.action),['start','stop','restart','deploy']);
assert.equal(plan.effect,'confirm');
assert.deepEqual(plan.names,['a','b']);
for(const change of [
  {selected:'other'}, {session:4}, {blocked:'Configuration changed'}, {allowed:false}, {ready:false},
  {targets:[...review.targets].reverse()}, {targets:[{name:'a',identity:'replacement'},review.targets[1]]}
]) assert.equal(run(172,{...review,reviewed:plan.ticket,...change}).effect,'none');
assert.equal(run(172,{...review,reviewed:plan.ticket}).effect,'send');
assert.equal(run(172,{...review,action:'start'}).effect,'send');
const runningJob={id:7,kind:'stack',target:'fixture',action:'deploy',state:'running'};
const jobFacts={session:3,captured:3,revision:11,captured_revision:11,id:7,job:runningJob};
assert.equal(run(173,{...jobFacts,event:'submit',signed:true}).effect,'none');
assert.equal(run(173,{event:'submit',signed:true,revision:11}).revision,12);
assert.equal(run(173,{...jobFacts,event:'dismiss'}).effect,'none');
assert.equal(run(173,{...jobFacts,event:'reply',incoming:{...runningJob,id:8,state:'ok'}}).effect,'unknown');
assert.equal(run(173,{...jobFacts,event:'reply',captured_revision:10,incoming:{...runningJob,state:'ok'}}).effect,'none');
const completed=run(173,{...jobFacts,event:'reply',incoming:{...runningJob,state:'ok'}});
assert.equal(completed.revision,12);
assert.equal(completed.poll,true);
assert.equal(run(173,{...jobFacts,event:'show',dismissed:7,incoming:{...runningJob,state:'ok'}}).effect,'none');
assert.equal(run(173,{...jobFacts,event:'show',dismissed:7,incoming:runningJob}).dismissed,null);
assert.deepEqual(run(176,[{words:['dock','now','🌊 warning, failed'],message:'🌊 WARNING, failed'},
  {words:['dock','now','warning_error'],message:'WARNING_ERROR'}]),[
  {canonical:'dock now 🌊 warning, failed',tone:'error'}, {canonical:'dock now warning_error',tone:''}]);
assert.equal(run(177,{paused:true}),0);
assert.equal(run(177,{pending:true}),0);
assert.equal(run(177,{}),100);
assert.equal(run(174,{scope:'containers',query:'fixture'}),180);
assert.equal(run(174,{scope:'networks',query:'fixture'}),0);
assert.equal(run(175,90061),'1d ago');
const dashKey={key:'/',signed:true,confirming:false,modified:false,dismissible:true,input:false,select:false,inspecting:true};
assert.equal(run(178,dashKey),'inspect-search');
assert.equal(run(178,{...dashKey,confirming:true}),'none');
assert.equal(run(178,{...dashKey,key:'Escape'}),'dismiss');
assert.deepEqual(run(179,{state:'running',health:'healthy'}), {state:'healthy',label:'Healthy',tone:'ok'});
assert.deepEqual(run(179,{state:'running',health:null}), {state:'running',label:'Running',tone:'ok'});
assert.deepEqual(run(179,{state:'partial',label:'1/2'}), {state:'partial',label:'1/2',tone:'warn'});
assert.equal(run(179,{state:'unhealthy'}).tone, 'hot');
assert.equal(run(179,{state:'exited'}).tone, 'dim');
assert.deepEqual(run(180,{kind:'size',value:null}), {missing:true,value:0,suffix:'',min_digits:0,max_digits:1});
assert.deepEqual(run(180,{kind:'size',value:1500}), {missing:false,value:1.5,suffix:'\u00a0KB',min_digits:0,max_digits:1});
assert.deepEqual(run(180,{kind:'size',value:1000000}), {missing:false,value:1,suffix:'\u00a0MB',min_digits:1,max_digits:1});
assert.deepEqual(run(180,{kind:'cpu',value:155}), {missing:false,value:15.5,suffix:'%',min_digits:1,max_digits:1});
assert.deepEqual(run(180,{kind:'memory',value:200}), {missing:false,value:200,suffix:'\u00a0KB',min_digits:0,max_digits:1});
assert.deepEqual(run(181,{online:true,attention:[1,2],engine_attention:[3]}), [1,2]);
assert.deepEqual(run(181,{online:false,attention:[1,2],engine_attention:[3]}), [3]);
assert.equal(run(182,{state:'running',status:'Up 2 hours (healthy)'}), '2 hours');
assert.equal(run(182,{state:'running',status:'Up (healthy)'}), '(healthy)');
assert.equal(run(182,{state:'exited',status:'Up 2 hours (healthy)'}), '—');
assert.deepEqual(run(183,[{size:10},{size:50},{size:10},{size:30}]), [1,3,0,2]);
assert.deepEqual(run(183,[]), []);
console.log('Telemetry UI fixtures passed');
