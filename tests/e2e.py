"""python3 tests/e2e.py PATH_TO_BINARY — needs local Docker, Compose and registry access."""
import json, os, re, secrets, socket, stat, subprocess, time
import common as c
from common import api, check, cli, listing, require

project = 'hemodock-e2e-'+secrets.token_hex(6)
a,b = project+'-alpha', project+'-beta'
label = 'com.docker.compose.project'
stack_path = 'stacks/'+project+'/'
lines = [('out','first-line'), ('err','second-line'), ('out','third-line')]


def docker(*args):
    p = subprocess.run(['docker','--host','unix://'+str(c.sock),*args],cwd=c.root,
                       capture_output=True,timeout=120)
    require(not p.returncode, f'docker {args[0]} exited {p.returncode}')
    return p.stdout.decode().strip()


def compose(*args):
    return docker('compose','-p',project,'-f',str(file),*args)


def inspect(*names):
    return json.loads(docker('container','inspect',*names)) if names else []


def all_containers():
    for _ in range(10):
        try:
            return inspect(*docker('ps','-aq','--no-trunc').split())
        except AssertionError:  # one was removed between the two commands
            pass
    raise AssertionError('container list kept changing')


def snapshot(rows):
    return {x['Id']:(x['State']['Status'],x['State']['StartedAt']) for x in rows}


def configure(revision='old',image='alpine:latest'):
    # Stagger writes across Docker's two pipes. Beta slows down restart for job tests.
    spec = {'image':image,'init':True}
    alpha = dict(spec,container_name=a,environment={'PRIVATE_MARKER':c.marker,'REVISION':revision},
                 ports=[f'127.0.0.1:{published}:8080'],
                 command=['sh','-c','echo first-line; sleep .2; echo second-line >&2; sleep .2; echo third-line; exec sleep 600'])
    beta = dict(spec,container_name=b,command=['sh','-c',"trap 'sleep 3; exit 0' TERM; sleep 600 & wait"])
    file.write_text(json.dumps({'services':{'alpha':alpha,'beta':beta}}))


def tokens():
    f = c.root/'new'
    with check('new-token random hex, private, not printed'):
        p = cli('new-token',f)
        value = f.read_bytes().strip()
        require(re.fullmatch(b'[a-fA-F0-9]{64}',value) and value not in p.stdout+p.stderr,'wrong token or printed')
        require(stat.S_IMODE(f.stat().st_mode)==0o600,'expected 0600')
        other = c.root/'other'
        p = cli('new-token',other)
        second = other.read_bytes().strip()
        require(second != value and second not in p.stdout+p.stderr,'reused or printed token')
    with check('new-token refuses overwrite'):
        old = f.read_bytes()
        p = cli('new-token',f,code=1)
        require(f.read_bytes()==old and old.strip() not in p.stdout+p.stderr,'token changed or printed')
    for bad,mode in [('short',0o600),('group-readable',0o640),('directory',0o700)]:
        with check('serve rejects '+bad+' token'):
            path = c.root/bad
            if bad=='directory':
                path.mkdir()
            else:
                path.write_text(' '+c.token[:31]+' \n' if bad=='short' else c.token)
                path.chmod(mode)
            cli('serve','--token-file',path,'--port',str(c.free_port()),code=1,timeout=2)


def inputs():
    cid = inspect(a)[0]['Id']
    for args in [('bogus',),('logs',),('logs','../bad'),('logs',a,'--tail','0'),('logs',a,'--tail','5001'),
                 ('stack','start',project+'.bad')]:
        with check('usage '+' '.join(args)):
            cli(*args,code=2)
    for desc,target in [('unknown',a+'-missing'),('prefix',a[:-2]),('hex prefix',cid[:12]),('hex id',cid)]:
        with check('logs rejects '+desc):
            cli('logs',target,code=1)
    with check('HTTP unknown container and stack'):
        api('containers/'+a+'-missing',404)
        api('stacks/'+project+'-missing/start',404,'POST')


def expected(kind):
    """What Docker's own command line says, in the shape hemodock should report."""
    rows = all_containers()
    if kind in ('ps','stacks'):
        names, groups = {},{}
        for x in rows:
            labels = x['Config']['Labels'] or {}
            group = labels.get(label)
            names[x['Name'][1:]] = (x['State']['Status'],group)
            if group and labels.get('com.docker.compose.oneoff','').lower()!='true':
                groups.setdefault(group,[]).append(x['State']['Status']=='running')
        if kind=='ps':
            return names
        return {k:('running' if all(v) else 'partial' if any(v) else 'stopped',sum(v),len(v)) for k,v in groups.items()}
    if kind=='images':
        used = {x['Image'] for x in rows}
        # Newer Docker CLIs leave untagged images out of the plain list.
        found = [i for extra in ([],['--filter','dangling=true'])
                 for i in docker('image','ls','--no-trunc','-q',*extra).splitlines()]
    elif kind=='volumes':
        used = {m['Name'] for x in rows for m in x['Mounts'] if 'Name' in m}
        found = docker('volume','ls','-q').splitlines()
    else:
        used = {n for x in rows for n in x['NetworkSettings']['Networks']}
        found = docker('network','ls','--format','{{.Name}}').splitlines()
    return {key:key in used for key in found}


def reported(kind,source):
    if source=='CLI':
        return listing(kind)
    return api('overview')['containers' if kind=='ps' else kind] if kind in ('ps','stacks') else api(kind)


def inventory():
    for kind in ('ps','stacks','images','volumes','networks'):
        with check(kind+' text table'):
            text = cli(kind).stdout
            require(text.strip() and (kind not in ('ps','stacks') or project.encode() in text),'missing table or project')
        for source in ('CLI','HTTP'):
            with check(source+' '+kind+' identity, state/counts or used flags vs docker'):
                # Other work on the machine changes these lists; compare only when Docker's stood still.
                for _ in range(10):
                    want = expected(kind)
                    items = reported(kind,source)
                    if expected(kind)==want:
                        break
                else:
                    raise AssertionError('Docker lists kept changing')
                key = 'id' if kind=='images' else 'name'
                if kind in ('ps','stacks'):
                    require([x[key] for x in items]==sorted(want),'wrong names or order')
                if kind=='ps':
                    got = {x[key]:(x['state'],x['stack']) for x in items}
                elif kind=='stacks':
                    got = {x[key]:(x['state'],x['running'],x['total']) for x in items}
                else:
                    got = {x[key]:x['used'] for x in items}
                    require(all(type(x['used']) is bool for x in items),'used not boolean')
                diff = sum(got.get(k)!=want.get(k) for k in got.keys()|want.keys())
                require(not diff and len(items)==len(want),f'{diff} mismatches; expected {len(want)}, got {len(items)}')
    with check('overview project fields, port and deploy eligibility'):
        overview = api('overview')
        item, = [x for x in overview['containers'] if x['name']==a]
        require(item['ports']==[f'127.0.0.1:{published}->8080/tcp'] and item['service']=='alpha','wrong port or service')
        s = stack()
        require(s['files']==[str(file)] and s['directory']==str(c.root) and s['deploy_blocked'] is None,'wrong stack metadata')
    with check('container details vs inspect, environment names only'):
        d = api('containers/'+a)
        x, = inspect(a)
        cfg,st = x['Config'],x['State']
        for k,v in dict(name=a,id=x['Id'],image=cfg['Image'],image_id=x['Image'],state=st['Status'],
                        started=st['StartedAt'],finished=st['FinishedAt'],exit_code=st['ExitCode'],
                        restarts=x['RestartCount'],restart_policy=x['HostConfig']['RestartPolicy']['Name'],
                        mounts=[],command=cfg['Cmd'],networks=list(x['NetworkSettings']['Networks'])).items():
            require(d[k]==v,'inspect mismatch: '+k)
        require(sorted(d['environment'])==sorted(e.partition('=')[0] for e in cfg['Env']),'environment names mismatch')
    for n in (3,2):
        with check('HTTP logs order, timestamps, streams tail='+str(n)):
            result = api('containers/'+a+'/logs?tail='+str(n))
            require(result['name']==a and [(x['stream'],x['text']) for x in result['lines']]==lines[-n:]
                    and all(x['at'] for x in result['lines']),'wrong log records')
        with check('CLI logs --tail '+str(n)):
            p = cli('logs',a,'--tail',str(n))
            text = p.stdout+p.stderr
            require([t for _,t in lines if t.encode() in text]==[t for _,t in lines[-n:]],'wrong log suffix')
            if not p.stderr:
                require([x.decode() for x in re.findall(b'(?:first|second|third)-line',text)]==[t for _,t in lines[-n:]],'wrong order')


def stack():
    return next(s for s in api('overview')['stacks'] if s['name']==project)


def history():
    raw = cli('history-export').stdout
    c.safe(raw)
    return [json.loads(line) for line in raw.splitlines()]


def record(action,kind,target,source,ok=True):
    row = history()[-1]
    require([row[k] for k in ('action','kind','target','source','ok')]==[action,kind,target,source,ok], 'wrong history entry')
    require(type(row['at']) is int and abs(time.time()-row['at'])<180 and isinstance(row['seconds'],(int,float)) and row['seconds']>=0,'invalid history timing')


def web(kind,target,action,ok=True):
    j = api(kind+'s/'+target+'/'+action,202,'POST')
    if action=='restart' and kind=='stack':
        with check('POST while stack restart running'):
            api(stack_path+'stop',409,'POST',timeout=2)
    require(j['state']=='running' and type(j['id']) is int,'expected running job')
    end = time.monotonic()+120
    while time.monotonic()<end:
        last = api('job')
        if last['state']!='running':
            break
        time.sleep(.15)
    want = 'ok' if ok else 'failed'
    require(last['id']==j['id'] and last['state']==want and (last['action'],last['kind'],last['target'])==(action,kind,target),'wrong job identity or state; expected '+want)
    output = last['output']
    c.safe(output.encode())
    require(len(output.encode())<=65536 and all(ch in '\n\t' or ord(ch)>=32 and ord(ch)!=127 for ch in output),'unsafe job output')
    if kind=='stack':
        require(output.strip(),'empty Compose job output')


def actions():
    for source in ('terminal','web'):
        for kind,target in [('container',a),('stack',project)]:
            previous = None
            for action in (('stop','stop','start','start','restart') if kind=='container' else ('stop','start','restart')):
                suffix = ' (304)' if previous==action else ''
                previous = action
                with check(f'{source} {kind} {action}{suffix}: inspect and history'):
                    before = inspect(a,b)
                    count = len(history()) if (c.state/'actions.db').exists() else 0
                    if source=='terminal':
                        cli(*(['stack'] if kind=='stack' else []),action,target)
                    else:
                        web(kind,target,action)
                    after = inspect(a,b)
                    if kind=='container':
                        require(snapshot(before[1:])==snapshot(after[1:]),'sibling changed')
                        if action=='stop':
                            require(stack()['state']=='partial' and stack()['running']==1,'expected partial')
                    for x,y in zip(before,after):
                        if kind=='container' and y['Name']!='/'+a:
                            continue
                        require(x['Id']==y['Id'] and y['State']['Status']==('exited' if action=='stop' else 'running'),'wrong state or replaced')
                        changed = x['State']['StartedAt']!=y['State']['StartedAt']
                        require(changed==(action=='restart' or action=='start' and not x['State']['Running']),'unexpected StartedAt behavior')
                    require(len(history())==count+1,'expected one new history line')
                    record(action,kind,target,source)


def blocked(reason):
    before = snapshot(inspect(a,b))
    msg = None
    with check('overview deploy_blocked: '+reason):
        msg = stack()['deploy_blocked']
        require(msg and (reason in msg.lower() or reason=='file' and file.name in msg),'missing reason: '+reason)
    with check('CLI deploy blocked: '+reason):
        p = cli('stack','deploy',project,code=1)
        require(msg and msg.encode() in p.stderr,'CLI reason differs')
    with check('POST deploy blocked: '+reason):
        require(api(stack_path+'deploy',409,'POST')['error']==msg,'HTTP reason differs')
    with check(reason+' refusal leaves project untouched'):
        require(before==snapshot(inspect(a,b)),'containers changed')


def deploy():
    old = inspect(a)[0]['Id']
    configure('new')
    with check('stack deploy replaces edited service and applies revision'):
        cli('stack','deploy',project,timeout=120)
        x, = inspect(a)
        require(x['Id']!=old and x['State']['Running'] and 'REVISION=new' in x['Config']['Env'],'not replaced with live revision')
        record('deploy','stack',project,'terminal')
    file.unlink()
    try:
        blocked('file')
    finally:
        configure('new')
    before = snapshot(inspect(a,b))
    with socket.socket() as dead:
        port = c.free_port()
        dead.bind(('127.0.0.1',port))  # bound, not listening
        configure('broken',f'127.0.0.1:{port}/invalid:latest')
        with check('POST deploy: failing pull, failed job and history'):
            web('stack',project,'deploy',False)
            require(str(port) in api('job')['output'],'pull failure lacks registry endpoint')
            record('deploy','stack',project,'web',False)
    configure('new')
    with check('failed pull leaves project untouched'):
        require(before==snapshot(inspect(a,b)),'containers changed')
    dot = c.root/'.env'
    dot.touch(mode=0)
    try:
        blocked('.env')
    finally:
        dot.unlink()
    env = c.root/'alternate.env'
    env.touch()
    compose('--env-file',str(env),'up','-d','--force-recreate','--no-deps','alpha')
    with check('env file disagreement fixture'):
        require(len({x['Config']['Labels'].get(label+'.environment_file') for x in inspect(a,b)})==2,'Compose did not record env difference')
    blocked('env')


def usage():
    name = project+'-busy'
    cid = docker('run','-d','--init','--memory','64m','--name',name,'alpine:latest',
                 'sh','-c','dd if=/dev/zero of=/dev/shm/sample bs=1M count=16; while :; do :; done')
    try:
        with check('usage busy loop and bounded histories'):
            for _ in range(25):
                data = api('overview')
                rows = data['usage']
                sample = next((x for x in rows if x['name']==name),None)
                if sample and sample['cpu']:
                    break
                time.sleep(.5)
            require(sample and sample['cpu'] and sample['cpu'][-1]>200,'no clear CPU reading')
            require(cid not in json.dumps(data) and [x['name'] for x in rows]==sorted(x['name'] for x in rows),'ID leak or wrong order')
            running = {x['name'] for x in data['containers'] if x['state']=='running'}
            for x in rows:
                require(set(x)=={'name','cpu','memory','limit'} and x['name'] in running,'wrong usage row')
                require(x['limit'] is None or type(x['limit']) is int,'invalid limit')
                require(x['memory'] and all(type(x[k]) is list and len(x[k])<=120 and
                        all(type(v) is int and v>=0 for v in x[k]) for k in ('memory','cpu')),'invalid samples')
        with check('usage memory vs docker stats and configured limit'):
            value = docker('stats','--no-stream','--format','{{.MemUsage}}',name).split('/')[0].strip()
            match = re.fullmatch(r'([0-9.]+)([KkMG]?i?B)',value)
            require(match,'unexpected stats units')
            used = float(match[1])*{'B':1,'KIB':1024,'MIB':1024**2,'GIB':1024**3}[match[2].upper()]
            sample = next(x for x in api('overview')['usage'] if x['name']==name)
            require(sample['limit']==64*1024**2 and abs(sample['memory'][-1]*1000-used)<used*.15,'memory or limit mismatch')
        docker('stop','-t','1',name)
        with check('usage excludes stopped container'):
            data = api('overview')
            require(any(x['name']==name and x['state']=='exited' for x in data['containers']) and
                    all(x['name']!=name for x in data['usage']),'stale usage')
    finally:
        docker('rm','-f',name)


def shutdown(p):
    old = inspect(b)[0]['State']['StartedAt']
    n = len(history()) if (c.state/'actions.db').exists() else 0
    with check('SIGTERM during POST restart: prompt exit 0'):
        job = api('containers/'+b+'/restart',202,'POST')
        time.sleep(.35)
        require(job['state']=='running' and api('job')['state']=='running','job not in progress')
        p.terminate()
        require(p.wait(2)==0,'expected exit 0')
    with check('restart survives SIGTERM and writes web history'):
        for _ in range(100):
            if not cli('history-pending').stdout and len(history())>n:
                break
            time.sleep(.2)
        st = inspect(b)[0]['State']
        require(st['Running'] and old!=st['StartedAt'] and len(history())==n+1,'restart or history missing')
        record('restart','container',b,'web')


def test():
    global file,published
    tokens()
    file,published = c.root/'compose.yaml',c.free_port()
    configure()
    others = all_containers()
    require(not any((x['Config']['Labels'] or {}).get(label)==project or x['Name'].startswith('/'+project) for x in others),'fixture name collision')
    initial = snapshot(others)
    try:
        compose('up','-d')
        time.sleep(.8)
        inputs_cli = inspect(a,b)
        require(all(x['Config']['Labels'][label]==project for x in inputs_cli),'wrong project')
        with c.server('--allow-actions') as p:
            inputs()
            inventory()
            usage()
            actions()
            deploy()
            with check('history DB permissions, source and newest first'):
                h = history()
                require({x['source'] for x in h}=={'terminal','web'},'missing source')
                require([stat.S_IMODE(x.stat().st_mode) for x in (c.state,c.state/'actions.db')]==[0o700,0o600],'expected 0700/0600')
                require(api('history')==listing('history')==h[::-1][:200],'history mismatch')
                require(project.encode() in cli('history').stdout,'empty table')
            shutdown(p)
    finally:
        with check('compose down and verify removal'):
            configure()
            compose('down')
            require(not docker('ps','-aq','--filter','label='+label+'='+project),'project containers remain')
        after = snapshot(all_containers())
        changed = sum(initial[k]!=after[k] for k in initial.keys()&after.keys())
        if changed:
            print('WARNING other containers changed:',changed)


if __name__=='__main__':
    c.main(test)
