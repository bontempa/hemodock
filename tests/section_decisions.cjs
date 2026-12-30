// Independent checks of the compiled section ABI; no browser, host or network.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const moduleBytes = fs.readFileSync(process.argv[2]);
const compiled = new WebAssembly.Module(moduleBytes);
assert.deepEqual(WebAssembly.Module.imports(compiled), []);
const client = new WebAssembly.Instance(compiled);
const adapter = fs.readFileSync(path.join(__dirname, '../client_host.blood'), 'utf8').split('<script>')[1].split('</script>')[0];
const {run} = vm.runInNewContext(`${adapter}\nDockClient.attach(client); DockClient;`, {client, WebAssembly, TextEncoder, TextDecoder});
const call = (op, input) => JSON.parse(JSON.stringify(run(op, input)));
const field = (form, name) => form.fields.find(f => f.name === name);
const clock = {hours:0, timeout:180};
const plan = {name:'fixture', enabled:false, cron:'4 5 * * *', steps:[{action:'restart', stack:true, target:'front'}, {action:'exec', args:['echo', 'two words']}]};
const server = {name:'lab', host:'lab.invalid', user:'fixture', port:2222, key:'', socket:'/test.sock', enabled:false};

assert.equal(Number(field(call(80, {clock}), 'hours').value), 0);
assert.deepEqual(field(call(80, {policy:{name:'demo'}, stack:true}), 'mode').options.map(o => o[0]), ['off', 'notify', 'auto']);
assert.deepEqual(call(81, {...clock, unauthorized:true}), clock);
const source = {protocol:'https:', username:'', password:'', search:'', hash:''};
const row = {version:'v1', next_version:'v2', revision:'commit', old:'sha256:1234567890abcdef', digest:'sha256:abcdef1234567890'};
assert.deepEqual(call(82, {row, source}), {text:'v1 → v2 · commit', summary:'1234567890ab → abcdef123456', digests:`${row.old} → ${row.digest}`, link:true});
for (const extra of [{protocol:'http:'}, {username:'u'}, {password:'p'}, {search:'?q=x'}, {hash:'#fragment'}]) {
  assert.equal(call(82, {row, source:{...source, ...extra}}).link, false);
}
assert.equal(call(82, {row, after:{version:'v2'}}).text, 'v1 · 1234567890ab → v2');
const badges={signed:true, state:'running', names:['web','offline','web'], available:['web']};
assert.deepEqual(call(83, badges), {running:true, fetch:true, visible:[true,false,true]});
assert.deepEqual(call(83, {...badges, remote:true}), {running:true, fetch:false, visible:[false,false,false]});
assert.equal(call(83, {state:'exited'}).running, false);

const draft = call(84, plan);
assert.equal(draft.form.read_only, true);
assert.equal(field(draft.form, 'enabled').checked, false);
assert.equal(field(draft.form, 'when').value, 'cron');
assert.deepEqual(draft.steps.map(s => [s.action,s.target,s.args]), [['stack-restart','front',''],['exec','','echo\ntwo words']]);
assert.deepEqual(call(84, {}).steps, [{action:'wait',target:'',seconds:5,args:''}]);
assert.equal(call(85, {event:'up'}).state, 'stay');
assert.equal(call(85, {event:'up', index:2}).before, 1);
const poll = {event:'job', id:7, jobs:[{id:8,state:'ok'}, {id:7,state:'running'}]};
assert.equal(call(85, {...poll, attempt:49}).delay, 150);
assert.equal(call(85, {...poll, attempt:50}).state, 'timeout');
assert.equal(call(85, {...poll,jobs:[...poll.jobs.slice(0,1),{id:7,state:'failed',output:'Fixture rejected'}]}).message,'Fixture rejected');
assert.equal(call(85, {...poll,jobs:[{id:7,state:'ok'}]}).state,'refresh');
const card=call(86,{name:'fixture', enabled:true, retry:'later', times:['tomorrow'], label:'Daily', steps_label:'Wait',runs:[{result:'Failed',at:'first'},{result:'Done',at:'second'}]});
assert.equal(card.subtitle,'Waiting for a place until later');
assert.equal(card.run_action,'/api/schedules/run/fixture');
assert.equal(card.remove_action,'remove/fixture');
assert.deepEqual(card.history,['second · Done','first · Failed']);
// Exceed the host's initial output buffer; repeat the pure projection on the same instance.
const runs=Array.from({length:220},(_,i)=>({result:`run ${i} ${'x'.repeat(80)}`,at:`date ${i}`}));
const large={name:'fixture',enabled:true,retry:'',times:['tomorrow'],label:'Daily',steps_label:'Wait',runs};
const history=call(86,large).history;
assert.deepEqual(history,runs.map(r=>`${r.at} · ${r.result}`).reverse());
assert.deepEqual(call(86,large).history,history);

assert.equal(Number(field(call(87, {}), 'port').value), 22);
assert.equal(field(call(87, {config:server}), 'enabled').checked, false);
assert.deepEqual(call(87, {scan:{...server, fingerprint:'unreviewed', pin:'private'}}), server);
assert.deepEqual(call(88, {name:'lab', docker:'27'}), {title:'Remove lab?',note:'This deletes the saved connection and trusted host key. Containers on the server keep running.', test_path:'/api/servers/test',result:'lab answered · Docker 27',request:{name:'lab'}});
assert.equal(call(89, {signed:true}).path, '/api/servers');
assert.equal(call(89, {signed:true, hidden:true, active:true}).path, '');
assert.deepEqual(call(89, {signed:true,active:true,cached:true,remote:true}), {path:'/api/servers?watch=1',read_local:true,event_delay:0});
assert.equal(call(89, {event:'job', kind:'other', state:'ok'}).event_delay, 0);
assert.equal(call(89, {event:'job', kind:'server', state:'ok'}).event_delay, 1100);
console.log('PASS compiled Dock section decisions (opcodes 80–89)');
