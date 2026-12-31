// Independent terminal wire fixtures. No DOM, daemon or implementation oracle.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

function exercise(wasm) {
  const module = new WebAssembly.Module(fs.readFileSync(wasm));
  assert.deepEqual(WebAssembly.Module.imports(module), []);
  const ex = new WebAssembly.Instance(module).exports;
  ex.__wasm_call_ctors?.();
  let calls = 0, shorts = 0;
  const run = (op, payload, short = false) => {
    calls++;
    const bytes = Buffer.from(JSON.stringify(payload));
    const p = ex.blood_alloc(bytes.length, 16), cap = short ? 1 : 16384;
    let q = ex.blood_alloc(cap, 16), allocated = cap;
    const view = (ptr, n) => new Uint8Array(ex.memory.buffer, ptr, n);
    try {
      view(p, bytes.length).set(bytes);
      view(q, cap).fill(0xa5);
      const dispatch = () => Number(ex.hd_client_v1(op, p, bytes.length, q, allocated));
      let n = dispatch();
      if (n > cap) {
        shorts++;
        assert.ok(view(q, cap).every(b => b === 0xa5), `opcode ${op} wrote a short reply`);
        assert.equal(dispatch(), n, `opcode ${op} changed its required size`);
        ex.blood_free(q, allocated);
        allocated = n;
        q = ex.blood_alloc(allocated, 16);
        assert.equal(dispatch(), n);
      }
      if (!n) return null;
      return JSON.parse(Buffer.from(view(q, n)));
    } finally { ex.blood_free(q, allocated); ex.blood_free(p, bytes.length); }
  };
  let state = run(10, {cols:10,rows:4});
  let back = [], replies = [];
  function put(bytes, short = false) {
    const r = run(11, {state,bytes:[...Buffer.from(bytes)]}, short);
    state = r.state;
    if (r.effects.clear) back = [];
    back = back.concat(r.effects.append).slice(r.effects.drop);
    replies.push(...r.effects.replies);
  }
  const line = i => state.screen.lines[i].map(v => v.c).join('').trimEnd();
  const input = args => run(13, {app:state.app,paste:state.paste,...args}).text;
  for (const b of Buffer.from('A界é')) put([b]);
  assert.equal(state.screen.pos.x, 4);
  assert.equal(state.screen.lines[0][2].c, '');
  put('\x1b[2;1Habc\x1b[2D\x1b[@x'); assert.equal(line(1), 'axbc');
  put('\x1b[P'); assert.equal(line(1), 'axc');
  put('\x1b[K'); assert.equal(line(1), 'ax');
  put('\x1b[38;5;196;48;2;1;2;3mX'); assert.match(state.screen.lines[1][2].style, /255,0,0.*1,2,3/);
  put('\x1b[0m\x1b[?1049h\x1b[?25l\x1b[?1h\x1b[?2004h');
  assert.equal(state.visible, false);
  assert.equal(input({kind:'key',arrow:'A'}), '\x1bOA');
  assert.equal(input({kind:'paste',text:'ok\x1b'}), '\x1b[200~ok\x1b[201~');
  put('1\r\n2\r\n3\r\n4\x1b[2;3r\x1b[3;1H\n'); assert.deepEqual([0,1,2,3].map(line), ['1','3','','4']);
  put('\x1b[?1049l\x1b[?25h'); assert.equal(line(1), 'axX'); assert.equal(state.visible, true);
  put('\x1b]52;c;aGVsbG8=\x07\x1b]0;evil\x1b\\\x1b[c\x1bP\x1b[5n\x1b\\\x1b[5n\x1b[6n', true);
  assert.deepEqual(replies, ['\x1b[0n','\x1b[2;4R']);
  put('\r\nx'.repeat(2200)); assert.equal(back.length, 2000); assert.equal(state.history, 2000);
  put('\x1b[3J', true); assert.equal(back.length, 0);
  put('\x1bc'); assert.equal(state.paste, false);
  assert.equal(input({kind:'paste',text:'a\r\nb\nc\rd'}), 'a\rb\rc\rd');
  assert.equal(input({kind:'key',text:'?',plain:true,control:63}), '\x7f');
  assert.equal(input({kind:'key',text:'c',plain:true,control:67,alt:true}), '\x1b\x03');
  put([0xe2,0x82]); put([0x41,0xc0,0xaf]); assert.equal(line(0), '�A��');
  put('e\u0301😀'); assert.equal(line(0), '�A��é😀');
  put('\x1b[?1049hbye'); state = run(12, {state,size:{cols:8,rows:3}}, true);
  put('\x1b[?1049l'); assert.equal(line(0), '�A��é😀');
  assert.equal(state.screen.lines.length, 3);
  assert.equal(state.screen.lines[0].length, 8);

  // Base64 payloads include chunked Unicode identically to the legacy decimal arrays.
  let encoded = run(10, {cols:10,rows:4}), legacy = run(10, {cols:10,rows:4});
  const unicode = Buffer.from('A界é😀e\u0301');
  for (const b of unicode) {
    const chunk = Buffer.from([b]).toString('base64');
    const r = run(11, {state:encoded,data:chunk}, true);
    encoded = r.state;
    legacy = run(11, {state:legacy,bytes:[b]}).state;
  }
  assert.deepEqual(encoded, legacy);
  assert.equal(encoded.screen.lines[0].map(v => v.c).join('').trimEnd(), 'A界é😀e\u0301');
  assert.equal(encoded.screen.lines[0][2].c, '');
  const feedBoth = (bytes, short=false) => {
    const data = Buffer.from(bytes).toString('base64');
    const a = run(11, {state:encoded,data}, short), b = run(11, {state:legacy,bytes:[...Buffer.from(bytes)]});
    assert.deepEqual(a.effects, b.effects);
    encoded = a.state; legacy = b.state;
  };
  feedBoth('\x1b[2;1Habc\x1b[2D\x1b[@x');
  feedBoth('\x1b[38;5;196;48;2;1;2;3mX', true);
  feedBoth('\x1b[?1049h\x1b[?25l\x1b[?1h\x1b[?2004h\x1b[6n\x1b[5n');
  feedBoth('\x1b[?1049l\x1b[?25h');
  feedBoth([0xe2,0x82]); feedBoth([0x41,0xc0,0xaf]);
  assert.deepEqual(encoded, legacy);
  const empty = run(11, {state:legacy,data:''});
  assert.deepEqual(empty.state, legacy);
  assert.deepEqual(empty.effects, {append:[],drop:0,clear:false,replies:[]});
  assert.equal(run(11, {state:legacy,data:'not base64!'}), null);
  assert.equal(run(11, {state:legacy,data:'YQ'}), null);
  assert.equal(run(16, {state:{},data:'***'}), null);
  const fixtureBytes = Buffer.from(Array.from({length:4096}, (_,i) => i % 251));
  const decimal = JSON.stringify({state:legacy,bytes:[...fixtureBytes]}), compact = JSON.stringify({state:legacy,data:fixtureBytes.toString('base64')});
  assert.ok(compact.length * 2 < decimal.length, `base64 JSON ${compact.length} vs decimal ${decimal.length}`);

  let queue = {};
  const add = (e, short=false) => { queue = run(14,{queue,...e},short); };
  const next = (ack, short=false) => { const r=run(15,{queue,ack},short); queue=r.queue; return r.item; };
  add({text:'reply',isolated:true});
  assert.equal(Buffer.from(next(false,true).data).toString(), 'reply'); assert.equal(queue.seq,1);
  add({text:'x'}); add({text:'界'}); add({text:'\x1b',isolated:true});
  add({size:{rows:5,cols:12}}); add({text:'q'});
  assert.equal(next(false), null);
  assert.equal(Buffer.from(next(true).data).toString(), 'x界'); assert.equal(queue.seq,2);
  assert.equal(Buffer.from(next(true).data).toString(), '\x1b'); assert.equal(queue.seq,3);
  assert.deepEqual(next(true).size, {cols:12,rows:5}); assert.equal(queue.seq,3);
  assert.equal(Buffer.from(next(true).data).toString(), 'q'); assert.equal(queue.seq,4);
  assert.equal(next(true),null);
  const big = '界'.repeat(22000);
  add({text:big},true);
  const a = Buffer.from(next(false,true).data), b = Buffer.from(next(true,true).data);
  assert.equal(a.length,65536); assert.deepEqual(Buffer.concat([a,b]),Buffer.from(big));
  assert.equal(queue.seq,6); assert.equal(next(true),null);

  let stream = {};
  const frame = bytes => { const r=run(16,{state:stream,bytes:[...Buffer.from(bytes)]},true);stream=r.state;return r.records; };
  assert.deepEqual(frame([0xef,0xbb]), []);
  assert.deepEqual(frame(Buffer.concat([Buffer.from([0xbf]),Buffer.from('["界').subarray(0,3)])),[]);
  assert.deepEqual(frame(Buffer.concat([Buffer.from('["界').subarray(3),Buffer.from('"]\nBAD\n{"x":')])),['["界"]','BAD']);
  assert.deepEqual(frame('1}\n'),['{"x":1}']);
  let stream64 = {};
  const frame64 = (chunk, short=false) => {
    const r = run(16, {state:stream64,data:Buffer.from(chunk).toString('base64')}, short);
    stream64 = r.state;
    return r.records;
  };
  assert.deepEqual(frame64([0xef,0xbb]), []);
  assert.deepEqual(frame64(Buffer.concat([Buffer.from([0xbf]),Buffer.from('["界').subarray(0,3)])),[]);
  assert.deepEqual(frame64(Buffer.concat([Buffer.from('["界').subarray(3),Buffer.from('"]\nBAD\n{"x":')]), true),['["界"]','BAD']);
  assert.deepEqual(frame64('1}\n'),['{"x":1}']);
  assert.deepEqual(stream64, stream);
  assert.deepEqual(run(16, {state:{},data:''}).records, []);
  assert.equal(run(17,{existing:4999,added:10}),9);
  assert.deepEqual(run(18,{current:['demo warn','demo ready'],query:'warn',toggle:true},true),
    {snapshot:'current',change:true,paused:true,count:2,indexes:[0]});
  const frozen = ['demo warn','demo ready'], current = [...frozen,'demo warn next'];
  assert.deepEqual(run(18,{current,frozen,query:'warn'}).indexes,[0]);
  assert.deepEqual(run(18,{current,frozen,query:'warn',toggle:true}).indexes,[0,2]);
  const sample = {time:1000,incoming:100,outgoing:50,read:40,written:10};
  assert.deepEqual(run(19,{current:sample}),{measured:false,rates:[]});
  assert.deepEqual(run(19,{previous:sample,current:{...sample,time:3000,incoming:200,outgoing:30,written:21}}),
    {measured:true,rates:[50,null,0,5.5]});
  assert.equal(run(255,{}),null);
  assert.ok(shorts >= 10);
  console.log(`PASS terminal byte fixtures (${calls} dispatch cases; ${shorts} short-buffer retries)`);
}
module.exports = exercise;
if (require.main === module) exercise(process.argv[2] || path.resolve(__dirname,'../out/client-v1.wasm'));
