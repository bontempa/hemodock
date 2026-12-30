"""Real Compose interpolation and private jobs on one disposable project."""
import concurrent.futures, json, os, secrets, signal, subprocess, time, threading
from pathlib import Path
import common as c
from common import check, require
password=secrets.token_hex(20)

def ask(path, status=200, auth=None, body=None):
    return c.request(path,status,'POST' if body is not None else 'GET',auth is None,
                     json.dumps(body).encode() if body is not None else b'',extra=auth or ())

def login(user):
    start=json.loads(ask('/login',202,[],dict(name=user,password=password,code=''))[1])
    for _ in range(200):
        time.sleep(.1)
        headers,data=ask('/login',(202,204),[],start)
        if not data:return ['Cookie: '+headers['set-cookie'].split(';')[0]]
    raise AssertionError('sign-in timeout')


name = 'hemodock-e2e-variables-' + secrets.token_hex(5)
key = 'HD_TEST_VALUE'
manifest = f'''services:
  app:
    image: alpine:latest
    pull_policy: never
    container_name: {name}
    network_mode: none
    command: [sleep, '300']
    environment:
      PAYLOAD: ${{{key}}}
      DEFAULT: ${{NO_SUCH_VAR:-}}
'''.encode()


def run(*args, data=b'', ok=True):
    proc = subprocess.Popen(c.command(*args), cwd=c.root, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    cmd = subprocess.run(['ps','-o','args=','-p',str(proc.pid)], capture_output=True)
    c.safe(cmd.stdout)
    # Follow only our own worker's descendants. Never dump process arguments.
    stop=threading.Event(); sampled=[]
    def monitor():
        while not stop.wait(.025):
            children=[proc.pid]
            for pid in children:
                try:
                    kids=Path(f'/proc/{pid}/task/{pid}/children').read_text().split()
                    children.extend(kids)
                    if pid!=proc.pid:
                        line=Path(f'/proc/{pid}/cmdline').read_bytes()
                        sampled.append((b'docker' in line,c.marker.encode() in line))
                except OSError:pass
    thread=threading.Thread(target=monitor);thread.start()
    try:out, err = proc.communicate(data, timeout=60)
    finally:stop.set();thread.join()
    require(not any(leak for _,leak in sampled),'marker in child arguments')
    if args[:2]==('file','create-deploy'):require(any(d for d,_ in sampled),'Docker child was not observed')
    c.safe(out+err)
    require((proc.returncode == 0) == ok, ' '.join(args[:2]) + ': '+err.decode()[:160])
    return out+err


def set_value(value, **opts):
    return run('variable','set',key,'--stack',name,'--secret',data=value,**opts)


def job(op, data, status=202):
    j=c.api('variables/'+op,status,'POST',body=json.dumps(data).encode())
    if status!=202:return
    for _ in range(100):
        result=next(x for x in c.api('jobs') if x['id']==j['id'])
        if result['state']!='running':
            require(result['state']=='ok','job failed: '+result['output'][:100]);return
        time.sleep(.1)
    raise AssertionError('variable job did not finish')


def follow():
    old,new,copy=name+'-old',name+'-new',name+'-copy'
    secret=c.marker+' $ moved'
    busy=name+'-busy'
    store=c.state/'conf/variables.json'
    def snapshot():return store.stat().st_ino,store.stat().st_mtime_ns,store.read_bytes()
    def row(k):return next(v for v in json.loads(store.read_bytes())['items'] if v['name']==k)
    def stacks():return next(v['stacks'] for v in json.loads(run('variable','list'))['items'] if v['name']=='FOLLOW')
    def value(project):
        ids=subprocess.run(['docker','ps','-q','--filter','label=com.docker.compose.project='+project],capture_output=True,text=True).stdout.split()
        return subprocess.run(['docker','exec',*ids,'printenv','PAYLOAD'],capture_output=True,text=True).stdout.strip() if len(ids)==1 else None
    # Under one other name the program exits after start, as a wrong setting would make it.
    text=lambda bad:f'''services:
  app:
    image: alpine:latest
    pull_policy: never
    network_mode: none
    init: true
    stop_grace_period: 1s
    command: [sh,-c,'[ "$$NAME" != {bad} ] || {{{{ sleep 3; exit 1; }}}}; sleep 300']
    environment: {{{{NAME: '${{COMPOSE_PROJECT_NAME}}', PAYLOAD: '${{FOLLOW:?needed}}'}}}}
'''.replace('{{','{').replace('}}','}').encode()
    try:
        run('variable','set','FOLLOW','--secret','--stack',old,data=secret.encode())
        run('file','create-deploy',old,data=text(new+'-bad'))
        require(value(old)==secret,'secret missing before rename')
        require(b'FOLLOW' in run('file','duplicate',old,copy,ok=False) and not (c.state/'stacks'/copy).exists(),'copy made without its variables')
        run('variable','set','OWN','--stack',busy,data=b'original')
        run('variable','set','REMOVED','--stack',busy,data=b'withdrawn')
        run('variable','take','REMOVED',busy)
        run('file','create-deploy',busy,data=text(new).replace(b'FOLLOW',b'OWN'))
        before=snapshot()
        run('file','rename',old,busy,ok=False)
        require(snapshot()==before and value(busy)=='original','existing target received a temporary grant or lost metadata')
        with c.server('--allow-actions','--allow-manage'):
            fid=c.api('files/'+old)['files'][0]['id']
            sha=c.api('files/'+old+'/show?id='+fid)['sha']
            ask('/api/files/'+old+'/rename',403,login('manager'),dict(target=new,sha=sha,admin=True,input='admin'))
        require(snapshot()==before,'manager changed assignments')
        run('file','rename',old,new+'-bad',ok=False)
        require(value(old)==secret and value(new+'-bad') is None and stacks()==[old],'failed rename lost or spread the secret')
        run('variable','set','EXTRA','--stack',old,data=b'initial')
        run('variable','set','EDIT','--stack',old,data=b'initial')
        proc=subprocess.Popen(c.command('file','rename',old,new),cwd=c.root,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,start_new_session=True)
        for line in proc.stdout:
            if b'Rename: start' in line:break
        try:
            require(b'busy' in run('variable','take','FOLLOW',old,ok=False),'live rename did not exclude an edit')
            time.sleep(1.5)
        finally:
            os.killpg(proc.pid,signal.SIGKILL);proc.wait();proc.stdout.close()
        require(sorted(stacks())==[new,old],'both names need the value while the rename is open')
        run('variable','take','EXTRA',old)
        run('variable','take','EDIT',new)
        run('variable','give','EDIT',new)
        edited=row('EDIT')
        with c.server('--allow-actions','--allow-manage'):
            ask('/api/files/'+old+'/recover',403,login('manager'),dict(confirm=old,admin=True))
        run('file','recover',old)
        require(not row('EXTRA')['stacks'] and row('EDIT')==edited,'recovery resurrected or overwrote an edit')
        require(value(old)==secret and stacks()==[old],'recovery lost or spread the secret')
        # Recovery restored our original. Reconcile only this interrupted fixture.
        pending=run('history-pending').splitlines()
        require(bool(pending),'interrupted rename left no audit ticket')
        for line in pending:
            fields=line.decode().split()
            require(tuple(fields[-3:]) in {('rename','stack',old),('rename-start','stack',new)},'unexpected pending ticket')
            run('history-resolve',line.split()[0].decode(),'failed')
        require(not run('history-pending').strip(),'fixture recovery still pending')
        import passkey as pk
        sock=c.sock
        try:pk.fixture()
        finally:c.sock=sock
        with pk.server():
            cookie=pk.finish(pk.Key().proof('setup',pk.begin('setup',pk.ticket())))
            base='/api/files/'+old
            fid=pk.ask(base,cookie=cookie)['files'][0]['id']
            data=dict(target=new+'-2',sha=pk.ask(base+'/show?id='+fid,cookie=cookie)['sha'])
            pk.ask(base+'/rename',data,403,local=True,cookie=cookie)
            j=pk.ask(base+'/rename',data,202,cookie=cookie)
            for _ in range(400):
                status=next(x for x in pk.ask('/api/jobs',cookie=cookie) if x['id']==j['id'])
                c.safe(json.dumps(status).encode())
                if status['state']!='running':break
                time.sleep(.1)
            require(status['state']=='ok','passkey rename: '+status['output'][:150])
        require(value(new+'-2')==secret and value(old) is None and stacks()==[new+'-2'],'secret did not follow')
        require(not {old,new+'-2'}&set(json.loads(run('variable','list'))['stale']),'false old-value notice')
        require(b'FOLLOW' in run('file','check',old,ok=False),'old name still has the secret')
        run('variable','give','EDIT',copy)
        run('variable','set','FOLLOW','--secret','--stack',copy,data=b'independent')
        before=snapshot()
        require(b'two values' in run('file','rename',new+'-2',copy,ok=False),'rename accepted name conflict')
        require(snapshot()==before,'conflict changed assignments')
        run('file','duplicate',new+'-2',copy)
        require(snapshot()==before,'duplicate granted a variable')
        run('file','deploy',copy,'compose.yaml',data=text(new))
        require(value(copy)=='independent','duplicate used the original secret')
    finally:
        for project in (old,new,new+'-bad',new+'-2',copy,busy):
            ids=subprocess.run(['docker','ps','-aq','--filter','label=com.docker.compose.project='+project],capture_output=True,text=True).stdout.split()
            if ids:subprocess.run(['docker','rm','-f',*ids],capture_output=True)


def test():
    value=(c.marker+'  $ $$ " \' = #\n🦆\n').encode().ljust(32768,b'z')
    store=c.state/'conf/variables.json'
    def docker(*args):return subprocess.run(['docker',*args],capture_output=True,timeout=30)
    require(docker('inspect',name).returncode,'name collision')
    with check('unset, required, empty default, reserved and too short'):
        require(key.encode() in run('file','check-new',name,data=manifest,ok=False),'missing name')
        require(key.encode() in run('file','check-new',name,data=manifest.replace(b'VALUE}',b'VALUE:?required}'),ok=False),'missing required name')
        run('file','check-new',name,data=manifest.replace(b'VALUE}',b'VALUE:-}'))
        for k in ['HOME','SSH_AUTH_SOCK','GIT_EDITOR','COMPOSE_PROJECT_NAME','LD_PRELOAD','BASH_ENV','HTTPS_PROXY']:
            run('variable','set',k,'--secret','--stack',name,data=b'abcd',ok=False)
        require(b'4 characters' in set_value('🦆🦆🦆'.encode(),ok=False),'short secret accepted')
    set_value(value)
    with check('same name on a different server, no overlapping assignment'):
        run('variable','set',key,'--stack','other/'+name,data=b'other')
        run('variable','set',key,'--stack',name,'--stack',name+'-more',data=b'conflict',ok=False)
        run('variable','set',key,data=b'global',ok=False)
        require(store.stat().st_mode&0o777==0o600,'settings permissions')
        run('variable','list')
        run('variable','set','SHARED','--secret',data=b'unassigned')
        run('variable','give','SHARED',name)
        run('variable','take','SHARED',name)
        run('variable','remove','SHARED')
    with check('Compose prints the invalid host port, Hemodock does not'):
        bad=manifest.replace(b'    environment:',b'    ports: ["${HD_TEST_VALUE}:1234"]\n    environment:')
        set_value(c.marker.encode())
        direct=subprocess.run(['docker','compose','-p',name,'-f','-','config','--quiet'],input=bad,cwd=c.root,
                              env=dict(os.environ,HD_TEST_VALUE=c.marker),capture_output=True)
        require(c.marker.encode() in direct.stderr,'fixture no longer prints invalid hostPort')
        run('file','check-new',name,data=bad,ok=False)
        set_value(value)
    with check('MANAGE vs ADMIN, limited account, stale revision, stdin jobs'):
        run('user','add','manager','manager',data=password.encode())
        run('user','add','limited','manager',name,data=password.encode())
        with c.server('--allow-actions','--allow-manage'):
            limited=login('limited');ask('/api/variables',404,limited)
            manager=login('manager');ask('/api/variables',200,manager)
            row=next(v for v in c.api('variables')['items'] if v['secret'])
            require(not row.get('value'),'secret returned')
            ask('/api/variables/remove',403,manager,dict(row,secret=False))
            ask('/api/variables/set',403,manager,dict(row,value=c.marker))
            job('set',dict(row,value=c.marker,note='database'))
            job('set',dict(row,note='obsolete'),409)
            standalone=name+'-editor'
            proc=subprocess.run(['docker','create','--pull=never','--network','none','--name',standalone,
                                  '--env',key,'alpine:latest','true'],env=dict(os.environ,HD_TEST_VALUE=c.marker),capture_output=True)
            require(not proc.returncode,'standalone editor fixture')
            try:
                ask('/api/containers/'+standalone,200,manager)
                ask('/api/control/config/'+standalone,403,manager)
                ask('/api/search',200,manager,dict(scope='containers',query=standalone))
                ask('/api/history',200,manager)
            finally:docker('rm','-f',standalone)
            new=next(v for v in c.api('variables')['items'] if v['secret'])
            job('set',dict(new,value=value.decode()))
            c.api('history');c.api('jobs')
    set_value(value)
    try:
        run('file','create-deploy',name,data=manifest)
        with check('32 KiB and special characters arrive intact; old-value notice and redeploy'):
            require(docker('exec',name,'sh','-c','printf %s "$PAYLOAD"').stdout==value,'different container value')
            set_value(c.marker.encode())
            require(name in json.loads(run('variable','list'))['stale'],'missing old-value notice')
            run('file','deploy',name,'compose.yaml',data=manifest+b'# changed\n')
            require(name not in json.loads(run('variable','list'))['stale'],'notice still present')
            require(docker('exec',name,'printenv','PAYLOAD').stdout==c.marker.encode()+b'\n','redeploy did not apply')
        with check('precedence and withdrawn assignment on an existing stack'):
            dot=c.state/'stacks'/name/'.env';dot.write_text(key+'=lower\n')
            os.environ[key]='service'
            try:
                warnings=run('file','check',name)
                require(b'environment file' in warnings and b'service environment' in warnings,'no job warnings')
                require(len(json.loads(run('variable','list'))['warnings'])>=2,'no page warnings')
            finally:del os.environ[key];dot.unlink()
            cfg=dot.parent/'compose.yaml'
            cfg.write_bytes(manifest.replace(b'${HD_TEST_VALUE}',b'${LEGACY_UNSET}'))
            require(b'Warning: Missing Compose variables: LEGACY_UNSET' in run('file','check',name),'no legacy warning')
            cfg.write_bytes(manifest)
            run('variable','take',key,name)
            require(key.encode() in run('file','check',name,ok=False),'withdrawal not enforced')
            run('file','check',name+'-unknown',ok=False)
        with check('damaged settings refuse deploy, allow stop and restart'):
            original=store.read_bytes();store.write_bytes(b'{')
            try:
                run('file','check',name,ok=False);run('stack','stop',name);run('stack','restart',name)
                run('variable','remove',key,ok=False)
                run('file','down',name)
                require(store.read_bytes()==b'{','overwrote damage')
            finally:store.write_bytes(original)
    finally:
        docker('rm','-f',name)
    with check('variables follow a rename, return after a failure or kill, and never spread to a copy'):follow()
    with check('concurrent accepted changes survive and interrupted writes remain readable'):
        def change(i):return subprocess.run(c.command('variable','set','V'+str(i)),input=b'test',capture_output=True).returncode
        with concurrent.futures.ThreadPoolExecutor(2) as pool:codes=list(pool.map(change,range(2)))
        keys=[v['name'] for v in json.loads(run('variable','list'))['items']]
        require(0 in codes and all(code or 'V'+str(i) in keys for i,code in enumerate(codes)),'lost successful edit')
        for _ in range(5):
            proc=subprocess.Popen(c.command('variable','set','KILLED'),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            proc.stdin.write(b'x'*32768);proc.stdin.close();time.sleep(.002);proc.kill();proc.wait()
            json.loads(store.read_bytes())
    with check('no marker in other state, CLI or history'):
        for line in run('history-pending').splitlines():
            fields=line.decode().split()
            require(fields[-3:]==['set','variable','KILLED'],'unexpected pending ticket after interrupted writes')
            run('history-resolve',fields[0],'failed')
        run('history-export')
        for f in c.state.rglob('*'):
            if f.is_file() and f!=store:c.safe(f.read_bytes())

if __name__=='__main__':c.main(test)
