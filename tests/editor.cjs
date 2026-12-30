// Exercise the shipped WASM, allocator, adapter and drawer with fictional replies only.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {test} = require('node:test');
const embedded = path => fs.readFileSync(path,'utf8').split('<script>')[1].split('</script>')[0];
const module_ = new WebAssembly.Module(fs.readFileSync(process.argv[2] || 'out/client-v1.wasm'));
assert.deepEqual(WebAssembly.Module.imports(module_), []);
const adapter = embedded('client_host.blood');
const drawer = embedded('ui_files.blood');
function attached(host={}) {
  const context = vm.createContext({...host,WebAssembly, TextEncoder, TextDecoder, wasm: new WebAssembly.Instance(module_)});
  vm.runInContext(adapter+'\nDockClient.attach(wasm);globalThis.run=DockClient.run;',context);
  return context;
}
const {run} = attached();
const draft = 'services:\n  démo: 🐙 e\u0301/é 中\n  # 👩🏾‍💻\nFOO=𝄞\n';

test('conversion preserves exact Unicode, quoting, field order and external names',()=>{
  const input='docker\u00a0run -dit --name démo -p8080:80 --env=TOKEN=$$ -e "X=🐙 e\u0301" --network net -v data:/x -v data:/y -v ./bind:/w --restart=no --restart always --unknown=something --tty=false --entrypoint "x y" demo:tag \'\' "say \\"world\\"" \\𐐷';
  const expected='services:\n  app:\n    image: "demo:tag"\n    stdin_open: true\n    tty: false\n    container_name: "démo"\n    ports: ["8080:80"]\n    environment: ["TOKEN=$$$$","X=🐙 e\u0301"]\n    networks: ["net"]\n    volumes: ["data:/x","data:/y","./bind:/w"]\n    restart: "always"\n    entrypoint: ["x y"]\n    command: ["","say \\"world\\"","𐐷"]\nnetworks:\n  "net": {external: true}\nvolumes:\n  "data": {external: true}\n';
  const result=run(20,input);
  assert.equal(result.text,expected);
  assert.equal(Array.from(result.unknown).join(','),'--unknown');
  assert.equal(result.error,'');
  assert.match(run(20,'docker run \\\n --network=host alpine').text,/network_mode: "host"/);
});

test('invalid commands return local mistakes, not a replacement',()=>{
  for (const [input,error] of [['docker ps','Start with docker run.'],['docker run "','Close the quotation marks first.'],['docker run a\\','Complete the command first.'],['docker run -v','Missing a value for -v'],['docker run -dit','Include an image name.']]) {
    const result=run(20,input);
    assert.equal(result.error,error);
    assert.equal(result.text,'');
  }
});

test('paint round-trips appearance and compares exact string identity',()=>{
  const out=run(22,{text:draft,baseline:draft.replace('e\u0301','é')});
  assert.equal(out.dirty,true);
  assert.equal(out.status,'Unsaved changes');
  assert.equal(out.numbers,'1\n2\n3\n4\n5\n\n');
  assert.equal(out.ink.map(x=>x.text).join(''),draft+'\n\n');
  assert.equal(out.ink.filter(x=>x.tone).map(x=>x.text).join('|'),'services:|  # 👩🏾‍💻|FOO=');
  assert.equal(run(22,{text:draft,baseline:draft}).dirty,false);
  const huge='界\n'.repeat(6001);
  const large=run(22,{text:huge,baseline:''});
  assert.equal(large.ink.length,1);
  assert.equal(large.ink[0].text,huge+'\n\n\n');
  assert.match(large.numbers,/6002\n\n$/);
});

test('diff preserves exact Unicode, empty lines, context and large edge replacement',()=>{
  const diff=(current,selected) => run(21,{current,selected});
  const text=rows=>rows.map(row=>row.text).join('');
  assert.equal(text(diff(draft,draft)),'No differences.');
  const changed=diff('line\ne\u0301\n🐙\n','line\né\n🦊\n');
  assert.equal(text(changed),'--- Current\n+++ Selected version\n@@ -1,4 +1,4 @@\n line\n-e\u0301\n-🐙\n+é\n+🦊\n \n');
  assert.equal(changed.filter(row=>row.tone).map(row=>row.tone).join(','),'removed,removed,added,added');
  const head='head\n'.repeat(1800), tail='\ntail\n'.repeat(1700);
  assert.equal(text(diff(head+'旧',head+'新')),'--- Current\n+++ Selected version\n@@ -1801,1 +1801,1 @@\n-旧\n+新\n');
  assert.equal(text(diff(head+'旧'+tail,head+'新'+tail)),'--- Current\n+++ Selected version\n@@ -1801,1 +1801,1 @@\n-旧\n+新\n');
  assert.match(text(diff('', '🐙')),/-\n\+🐙\n$/);
});

test('guards, shortcuts and pure action transitions',()=>{
  const begin=data=>run(24,{op:'save',fresh:false,stack:'fixture',name:'',id:'0',version:'',...data});
  const step=data=>run(25,{event:'job-result',op:'save',target:'fixture',live:true,id:10,...data});
  assert.equal(run(23,{kind:'leave',dirty:true}),'Discard unsaved changes?');
  assert.match(run(23,{kind:'leave',dirty:false,writing:true}),/still in progress/);
  assert.match(run(23,{kind:'versions',dirty:true}),/before restoring/);
  assert.equal(run(23,{kind:'leave',dirty:false}),'');
  assert.equal(run(26,{key:'Tab',shift:false,command:false,busy:false}),'  ');
  assert.equal(run(26,{key:'s',shift:false,command:true,busy:true}),'');
  assert.equal(begin({}).path,'/api/files/fixture/save?id=0');
  assert.equal(begin({op:'restore',id:'17',version:'123'}).path,'/api/files/fixture/restore?id=17&version=123');
  assert.equal(begin({op:'check',fresh:true,name:'\u00a0test-new \u3000'}).path,'/api/files/test-new/check-new');
  assert.equal(begin({fresh:true,name:'../../bad'}).next,'error');
  assert.equal(step({event:'job-sent'}).path,'/api/jobs');
  assert.equal(step({state:'running'}).next,'poll-job');
  assert.equal(step({state:'failed',output:'optimistic conflict'}).message,'optimistic conflict');
  assert.equal(step({state:'ok',live:false}).next,'stop');
  assert.equal(step({state:'ok'}).next,'refresh');
  assert.equal(step({state:'ok',op:'create'}).target,'fixture');
  assert.equal(step({state:'ok',op:'rename',copy:'elsewhere'}).target,'elsewhere');
  assert.equal(step({state:'failed',op:'deploy',output:'Saved.\nhemodock: 🦊 failed\n'}).warning,'Saved, but the deployment failed. 🦊 failed');
  assert.match(step({event:'job-lost'}).message,/unknown/);
  assert.equal(step({event:'check-sent',key:'key1'}).path,'/api/files/fixture/result?key=key1');
  assert.equal(step({event:'check-result',ok:true}).next,'done');
  assert.throws(()=>run(20,{}),/Invalid HemoDock client reply/);
  assert.throws(()=>run(29,{}),/Invalid HemoDock client reply/);
});

class Node {
  children=[]; value=''; textContent=''; disabled=false;
  classList={toggle(){}};
  constructor(tag,text='',cls='',click) { Object.assign(this,{tag,textContent:text,className:cls,click}); }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children=nodes; }
  setAttribute() {}
  setRangeText(text,start,end) { this.value=this.value.slice(0,start)+text+this.value.slice(end); }
  all(tag) { return this.children.flatMap(node=>node instanceof Node?[...(node.tag===tag?[node]:[]),...node.all(tag)]:[]); }
  querySelectorAll(tag) { return this.all(tag); }
}
function withDrawer({rejectSubmit=false,failPoll=false,deferred=false}={}) {
  const requests=[], confirms=[], restored=[], navigated=[], modals=[];
  let accepted=false, view, onJob, stored='loaded\n', stamp='old-sha';
  const root=new Node('root'), window={onhashchange(){navigated.push('hash');}};
  const HD={
    el:(...args)=>new Node(...args), button:(name,click,cls)=>new Node('button',name,cls,click),
    head(){}, label(){}, can:()=>true, server:'', signed:true, data:{stacks:[],manage_allowed:true},
    hooks:{stackAction:[]}, $:()=>new Node('app'), addView:x=>{view=x;},
    go:x=>{navigated.push(x);}, dialog: opts=>{modals.push(opts);return {dialog:{open:true}};},
    async api(path,body){
      requests.push({path,body});
      if(path==='/api/files/fixture') return {files:[{id:'9',name:'compose.yaml'}]};
      if(path==='/api/files/fixture/show?id=9') return {sha:stamp,text:stored};
      if(path==='/api/jobs') {
        if (failPoll) throw Error('connection lost while polling');
        return [{id:811,state:'failed',output:'unrelated'},{id:812,state:'ok'}];
      }
      throw Error('Unexpected read: '+path);
    },
    async job(path,body){
      requests.push({path,body});
      assert.equal(body.sha,stamp);
      stored=body.text;stamp='new-sha';
      if(rejectSubmit) throw Error('write acknowledgment lost');
      if(deferred) return new Promise(resolve=>{onJob=resolve;});
      return {id:812};
    },
  };
  const context=attached({HD,window,history:{replaceState:(...args)=>restored.push(args)},
    confirm:question=>{confirms.push(question);return accepted;},
    document:{createDocumentFragment:()=>new Node('frag')},addEventListener(){},
    MutationObserver:class {observe(){}},setTimeout:r=>queueMicrotask(r)
  });
  vm.runInContext(drawer,context);
  const forButton=name=>root.all('button').find(n=>n.textContent===name);
  return {root,requests,confirms,restored,navigated,modals,window,HD,forButton,
    accept:()=>{accepted=true;}, ack:()=>onJob({id:812}), stored:()=>stored, view};
}
async function open(f,route=['fixture']) {
  f.view.render(f.root,route);
  for(let i=0;i<50&&!f.root.all('textarea').length;i++) await Promise.resolve();
  const area=f.root.all('textarea')[0];
  assert.ok(area,'drawer mounted');
  return area;
}
function set(area,text) { area.value=text;area.oninput(); }

test('embedded drawer keeps edits and conversion offline; cancelled navigation preserves draft',async()=>{
  const f=withDrawer(), area=await open(f);
  const n=f.requests.length;
  set(area,draft);
  f.forButton('Convert docker run').click();
  await f.modals.at(-1).run({line:'docker run -e "LANG=日本語 e\u0301" demo'});
  assert.match(area.value,/LANG=日本語 e\u0301/);
  const converted=area.value;
  f.window.onhashchange({oldURL:'old-url'});
  assert.deepEqual(f.confirms,['Discard unsaved changes?']);
  assert.equal(f.restored[0][2],'old-url');
  assert.equal(area.value,converted);
  assert.equal(f.requests.length,n);
  f.accept(); f.window.onhashchange({oldURL:'old-url'});
  assert.deepEqual(f.navigated,['hash']);
});

test('lost write reply preserves exact draft and does not resubmit or claim success',async()=>{
  const f=withDrawer({rejectSubmit:true}), area=await open(f);
  set(area,draft);
  await f.forButton('Save').click();
  const writes=f.requests.filter(r=>r.body);
  assert.equal(writes.length,1);
  assert.equal(writes[0].path,'/api/files/fixture/save?id=9');
  assert.equal(writes[0].body.text,draft);
  assert.equal(writes[0].body.sha,'old-sha');
  assert.equal(f.stored(),draft,'the synthetic server committed before losing its reply');
  assert.equal(area.value,draft);
  assert.equal(area.readOnly,false);
  assert.match(f.root.all('p').at(-1).textContent,/unknown/);
  assert.equal(f.requests.some(r=>r.path==='/api/jobs'),false);
  f.window.onhashchange({oldURL:'old-url'});
  assert.equal(f.confirms[0],'Discard unsaved changes?');
});

test('interrupted polling never refreshes or resubmits',async()=>{
  const f=withDrawer({failPoll:true}), area=await open(f);
  set(area,draft);
  await f.forButton('Save').click();
  assert.equal(f.requests.filter(r=>r.body).length,1);
  assert.equal(f.requests.filter(r=>r.path==='/api/jobs').length,1);
  assert.equal(f.root.all('textarea')[0],area);
  assert.equal(area.value,draft);
  assert.match(f.root.all('p').at(-1).textContent,/unknown/);
});

test('late acknowledgment cannot poll or refresh after confirmed navigation',async()=>{
  const f=withDrawer({deferred:true}), area=await open(f);
  set(area,draft);
  const pending=f.forButton('Save').click();
  f.window.onhashchange({oldURL:'old-url'});
  assert.match(f.confirms[0],/still in progress/);
  f.accept(); f.window.onhashchange({oldURL:'old-url'});
  f.ack(); await pending;
  assert.equal(f.requests.filter(r=>r.body).length,1);
  assert.equal(f.requests.some(r=>r.path==='/api/jobs'),false);
  assert.deepEqual(f.navigated,['hash']);
});

test('completed write refreshes only after the acknowledged job result',async()=>{
  const f=withDrawer(), area=await open(f);
  set(area,draft);
  await f.forButton('Save').click();
  assert.deepEqual(f.requests.map(r=>r.path),[
    '/api/files/fixture','/api/files/fixture/show?id=9','/api/files/fixture/save?id=9',
    '/api/jobs','/api/files/fixture','/api/files/fixture/show?id=9'
  ]);
  assert.notEqual(f.root.all('textarea')[0],area);
  assert.equal(f.root.all('textarea')[0].value,draft);
});