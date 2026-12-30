// Independent expectations for the release dashboard decision ABI.
const assert = require('node:assert/strict');
const fs = require('node:fs');

(async () => {
  const {instance:{exports:e}} = await WebAssembly.instantiate(fs.readFileSync(process.argv[2]));
  e.__wasm_call_ctors?.();
  const run = (op, input) => {
    const json = Buffer.from(JSON.stringify(input));
    const ptr = e.blood_alloc(json.length, 16) >>> 0;
    new Uint8Array(e.memory.buffer, ptr, json.length).set(json);
    const len = Number(e.hd_client_v1(op, ptr, json.length, 0, 0));
    assert.ok(len > 0, `opcode ${op} refused ${JSON.stringify(input)}`);
    const out = e.blood_alloc(len, 16) >>> 0;
    assert.equal(Number(e.hd_client_v1(op, ptr, json.length, out, len)), len);
    const value = JSON.parse(Buffer.from(e.memory.buffer, out, len).toString());
    e.blood_free(out, len);
    e.blood_free(ptr, json.length);
    return value;
  };
  const history = {action:'rm', action_case:'Rm', source:'docker', source_case:'Docker', target:'test-1'};
  assert.deepEqual(run(70, {...history, kind:'remote-stack-skipped', result:'observed', result_case:'Observed', seconds:'0', ok:true}),
    {title:'Remove remote stack “test-1”', source:'Docker', duration:'0 s', status:'skipped', label:'Skipped'});
  const badge = (x) => {const {status, label} = run(70, {...history, ...x}); return [status,label];};
  assert.deepEqual(badge({result:'observed', result_case:'Observed'}), ['observed','Observed']);
  assert.deepEqual(badge({ok:true}), ['ok','Done']);
  assert.deepEqual(badge({ok:false}), ['failed','Failed']);
  assert.equal(run(70, history).duration, '—');

  const ports = ['127.0.0.2:8000->80/tcp', '[::]:4443->81/tcp', '0.0.0.0:4443->443/TCP',
    '0.0.0.0:5432->05432/tcp', '0.0.0.0:53->53/udp', '->25/tcp', '[::1]:123->80/tcp'];
  const p = (mode, hostname='dock.fixture', bindings=ports) => run(74, {hostname, ports:bindings, mode});
  assert.deepEqual(p('panel').items.map(({href, outer}) => [outer,href]),
    [['8000',''], ['4443','https://dock.fixture:4443'], ['123',''], ['5432','']]);
  assert.equal(p('panel').items[1].binding, ports[2]);
  assert.deepEqual(p('row').items.map(x => x.outer), ['4443']);
  assert.equal(p('row').icon_only, true);
  assert.equal(p('table').extra, 3);
  assert.equal(p('table').items[0].href, '');
  assert.equal(p('row','localhost').items[0].href, 'http://127.0.0.2:8000');
  assert.equal(p('table','dock.fixture',['53/udp']).fallback, '53/udp');
  assert.equal(p('table','dock.fixture',[]).fallback, '—');
  // IPv4/IPv6 wildcard and the resolved explicit host share a slot even when
  // the replacement suppresses its link; a different explicit host does not.
  const collision=['0.0.0.0:8080->80/tcp','192.0.2.9:8080->80/tcp','[::]:8080->81/tcp',
    '192.0.2.8:8080->5432/tcp','0.0.0.0:8081->5432/tcp','192.0.2.7:8080->443/tcp'];
  assert.deepEqual(p('panel','192.0.2.8',collision).items.map(x=>[x.binding,x.href]),[
    [collision[1],'http://192.0.2.9:8080'],[collision[5],'https://192.0.2.7:8080'],[collision[3],''],[collision[4],'']
  ]);
  const v6=['[2001:db8::1]:8443->443/tcp','[2001:db8::2]:8443->443/tcp','[::]:8443->443/tcp'];
  assert.deepEqual(p('panel','[2001:db8::1]',v6).items.map(x=>x.binding),[v6[2],v6[1]]);

  const rows = [
    {name:'p10', stack:'s', state:'running', health:'unhealthy', status:'Up About 2 weeks', ports},
    {name:'p2', stack:null, state:'exited', health:'unhealthy', status:'Exited', ports:[], cpu:0.5},
    {name:'P02', state:'running', status:'Up Less than a second', ports:['53/udp'], cpu:0.5},
    {name:'p7', state:'running', status:'UP AN HOUR', ports:[], cpu:-0.125},
  ];
  const keys = col => run(71, {column:col, hostname:'dock.fixture', rows});
  assert.deepEqual(keys(0).map(k => k.text), ['p10','p2','P02','p7']);
  assert.deepEqual(keys(1).map(k => k.text), ['s','','','']);
  assert.deepEqual(keys(2).map(k => k.text), ['unhealthy','exited','running','running']);
  assert.deepEqual(keys(5).map(k => k.text), ['8000',null,'53/udp',null]);
  assert.deepEqual(keys(6).map(k => k.number), [1209600,null,1,3600]);
  const order = (col, direction) => run(72, {direction, values:keys(col).map(k => k.number)});
  assert.deepEqual(order(3,1), [3,1,2,0]);
  assert.deepEqual(order(3,-1), [1,2,3,0]);
  assert.deepEqual(order(6,-1), [0,3,2,1]);
  assert.deepEqual(run(76,{column:6,direction:-1,clicked:6}), {column:6,direction:1});
  assert.deepEqual(run(76,{column:6,direction:-1,clicked:5}), {column:5,direction:1});

  const layout = (phone, rows) => run(73, {phone, rows});
  assert.deepEqual(layout(false,[{weight:4},{weight:3},{weight:2}]), [[0],[1,2]]);
  assert.deepEqual(layout(false,[{weight:4,column:1},{weight:3},{weight:2,column:0}]), [[1,2],[0]]);
  assert.deepEqual(layout(true,[{weight:4},{weight:3},{weight:2}]), [[0,1,2],[]]);

  const feed = {state:'fresh',checked:'local date',apps:[{name:'plex',ok:false,failure_seconds:121,last_ok:'local last'}]};
  const health = (name, online=true, data=feed) => run(75,{name,online,feed:data});
  assert.deepEqual(health('plex'), {text:'App: failed for 2 min · Checked local date · Last success local last',hot:true});
  assert.deepEqual(health('plex',false), {text:'App: offline · Checked local date',hot:false});
  assert.deepEqual(health('plex',true,{...feed,state:'stale'}), {text:'App: stale · Checked local date',hot:false});
  assert.deepEqual(health('plex',true,{...feed,state:'disabled'}), {text:'',hot:false});
  assert.deepEqual(health('jellyfin'), {text:'App: missing · Checked local date',hot:false});
  assert.deepEqual(health('database'), {text:'',hot:false});
  assert.deepEqual(health('plex',true,{state:'fresh',apps:[{name:'plex',ok:false,failure_seconds:59}]}),
    {text:'App: failed for 59 s · Last success unknown',hot:true});
  console.log('PASS dashboard decisions: history badges, stable sorting, weighted placement, port inference and app health');
})().catch(e => {console.error(e);process.exitCode=1;});
