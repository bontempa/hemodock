"""Compose files: isolated state, real validation and a single disposable stack."""
import concurrent.futures, threading
from pathlib import Path
import hashlib, json, os, secrets, subprocess, time
import common as c
from common import api, check, cli, require

name = 'hemodock-e2e-files-' + secrets.token_hex(5)
base = 'files/' + name
sample = f'''services:
  app:
    image: alpine:latest
    pull_policy: never
    container_name: {name}
    network_mode: none
    command: [sleep, '120']
    env_file:
      - path: local.env
        required: false
    volumes:
      - data:/data
volumes:
  data: {{}}
'''


def post(op, body, code=202):
    return api(base+'/'+op,code,'POST',body=json.dumps(body).encode())


def job(op, body, ok=True):
    key = post(op,body)['id']
    for _ in range(200):
        j = next(x for x in api('jobs') if x['id']==key)
        if j['state'] != 'running':
            require(j['state']==('ok' if ok else 'failed'),op+' '+j['output'][:180]); return
        time.sleep(.1)
    raise AssertionError('job did not finish')


def docker(*args):
    return subprocess.run(['docker',*args],capture_output=True,timeout=30)


def save(data,code=0):
    p = subprocess.run(c.command('file','save',name,'compose.yaml'),input=data,capture_output=True,timeout=30)
    c.safe(p.stdout+p.stderr)
    require(p.returncode==code,'save: '+p.stderr.decode()[:160])


def slow_files(root, path):
    from servers import SlowEngine, Fake, wait
    previous = c.sock
    c.sock = c.root/'files.sock'
    with Fake(str(c.sock),SlowEngine) as engine:
        engine.rows, engine.seen, engine.started = [], [], threading.Event()
        worker = threading.Thread(target=engine.serve_forever,daemon=True)
        worker.start()
        try:
            with c.server('--allow-actions','--allow-manage') as p:
                children = Path(f'/proc/{p.pid}/task/{p.pid}/children')
                require(name in api('files'),'missing managed stack')
                key = '?id='+hashlib.sha256(str(path).encode()).hexdigest()
                version = next((c.state/'versions'/name).glob('*/*')).name
                edit = dict(sha=hashlib.sha256(path.read_bytes()).hexdigest(),text=sample+'# '+c.marker)
                new = name+'-new'
                calls = [(base,None),(base+'/show'+key,None),(base+'/show'+key+'&version='+version,None),
                         (base+'/versions'+key,None),(base+'/volumes',None),
                         (base+'/restore'+key+'&version='+version,dict(sha=edit['sha'])),
                         (base+'/down',{}),(base+'/delete',dict(confirm=name))]
                calls += [(base+'/'+op+key,edit) for op in ['save','deploy','check']]
                calls += [('files/'+new+'/'+op,dict(text=edit['text'])) for op in ['create','create-deploy','check-new']]
                times = []
                def probe(route):
                    for url in ['/health','/api/jobs']:
                        start = time.monotonic()
                        _, data = c.request(url)
                        times.append(time.monotonic()-start)
                        require(times[-1]<.2,route+' blocked '+url+' for %.1f ms'%(times[-1]*1000))
                        if url=='/api/jobs':require(not json.loads(data),'abandoned job started')
                for route,payload in calls:
                    method = 'GET' if payload is None else 'POST'
                    body = b'' if payload is None else json.dumps(payload).encode()
                    engine.started.clear()
                    with c.connect() as client:
                        head = (f'{method} /api/{route} HTTP/1.1\r\nHost: {c.host}\r\nAuthorization: Bearer {c.token}\r\n'
                                f'Content-Length: {len(body)}\r\nContent-Type: application/json\r\nX-Hemodock: 1\r\n\r\n')
                        client.sendall(head.encode()+body)
                        require(engine.started.wait(2),'no Engine preflight for '+route)
                        kids = children.read_text().split()
                        require(len(kids)==1,'missing preflight child for '+route)
                        argv = Path('/proc/'+kids[0]+'/cmdline').read_bytes()
                        require(b'preflight' in argv,'wrong child');c.safe(argv)
                        probe(route)
                    wait(lambda:not children.read_text().strip(),1.5)
                # The extra volume lookup is also off-loop: allow the first read to finish.
                engine.started.clear()
                with concurrent.futures.ThreadPoolExecutor() as pool:
                    result=pool.submit(post,'down',{'volumes':['stale'],'confirm':'delete'},409)
                    require(engine.started.wait(2),'no down preflight')
                    engine.started.clear()
                    require(engine.started.wait(4),'no volume lookup')
                    probe('down volume list');result.result()
                require(not api('jobs') and not (root.parent/new).exists(),'abandoned change')
                require(path.read_text()==sample,'abandoned edit saved')
                require(not children.read_text().strip(),'leaked child')
                print(f'{len(calls)} abandoned lookups; peak health/jobs {max(times)*1000:.2f} ms')
        finally:
            engine.shutdown();worker.join();c.sock=previous


def test():
    root = c.state/'stacks'/name
    path = root/'compose.yaml'
    with check('create, check and enumerate a project; refuse duplicates and unsafe names'):
        cli('file','create','../bad',code=2)
        cli('file','create',name)
        cli('file','create',name,code=1)
        save(sample.encode())
        cli('file','check',name)
        require(set(cli('file','list',name).stdout.splitlines())=={b'compose.yaml',b'.env',b'local.env'},'env_file missing')
        require(cli('file','show',name,'compose.yaml').stdout==sample.encode(),'file changed')
        cli('file','show',name,'../key',code=1)
    with check('failed validation, invalid encoding, limits and special files'):
        for invalid in (b'services: [',b'\xff',b'#'*1048577,b'services: {app: {image: alpine, env_file: ../key}}'):
            save(invalid,1)
        require(path.read_text()==sample,'bad save replaced good file')
        local = root/'local.env'
        local.symlink_to(c.key)
        cli('file','show',name,'local.env',code=1)
        cli('file','check',name,code=1)
        local.unlink(); os.mkfifo(local)
        cli('file','show',name,'local.env',code=1,timeout=3)
        local.unlink(); local.write_bytes(b'\xff')
        cli('file','show',name,'local.env',code=1)
        local.write_bytes(b'a'*1048577)
        cli('file','show',name,'local.env',code=1)
        local.unlink()
    with check('mode, ownership, prior version and recorded restore'):
        path.chmod(0o640); st=path.stat()
        save((sample+'# note\n').encode()); now=path.stat()
        require((st.st_mode,st.st_uid,st.st_gid)==(now.st_mode,now.st_uid,now.st_gid) and st.st_ino!=now.st_ino,'metadata or rename')
        version=cli('file','versions',name,'compose.yaml').stdout.splitlines()[0].decode()
        cli('file','restore',name,'compose.yaml',version)
        require(path.read_text()==sample,'restore')
        backups=list((c.state/'versions'/name).glob('*/*'))
        require(len(backups)==3 and all(x.stat().st_mode&0o777==0o600 for x in backups),'private versions')
        require(any(x['action']=='restore' and x['ok'] for x in c.listing('history')),'no history')
        for i in range(48):
            (backups[0].parent/str(1000000000000000000+i)).write_text('# older version')
        save(sample.encode())
        ids=cli('file','versions',name,'compose.yaml').stdout.splitlines()
        require(len(ids)==50 and ids==sorted(ids,reverse=True) and ids[-1]==b'1000000000000000002','version retention')
    with check('2s Docker reads never block health or jobs; disconnect cancels every preflight'):
        slow_files(root,path)
    with check('view-only may list but never read, save or check'):
        (root/'.env').write_text('TOKEN='+c.marker+'\n')
        with c.server('--allow-actions'):
            files={x['name']:x['id'] for x in api(base)['files']}
            for value in files.values(): api(base+'/show?id='+value,403)
            for op in ['save','check','down','delete']: post(op,{},403)
    with check('custom root is passed to jobs'):
        with c.server('--allow-actions','--allow-manage','--stacks',str(c.root/'custom')):
            other=name+'-custom'
            j=api('files/'+other+'/create',202,'POST',body=b'{"text":"services: {}"}')
            for _ in range(100):
                if api('jobs')[0]['state']!='running':break
                time.sleep(.1)
            require((c.root/'custom'/other/'compose.yaml').is_file(),'wrong root')
    with c.server('--allow-actions','--allow-manage'):
        with check('conflicts, path refusal, environment edits and failed jobs do not leak'):
            files={x['name']:x['id'] for x in api(base)['files']}
            key='?id='+files['compose.yaml']; env='?id='+files['.env']
            api(base+'/',400); api(base+'/'+key,405)
            api(base+'/show?id=../key',400); api(base+'/show'+key+'&server=other',409)
            sha=api(base+'/show'+key)['sha']
            require(sha==hashlib.sha256(path.read_bytes()).hexdigest(),'SHA-256')
            path.write_text(sample+'# external\n')
            post('save'+key,{'sha':sha,'text':sample},409)
            path.write_text(sample)
            job('save'+key,{'sha':sha,'text':'services: [\n# '+c.marker},False)
            job('save'+env,{'sha':hashlib.sha256((root/'.env').read_bytes()).hexdigest(),'text':'TOKEN=changed\n'})
            require(api(base+'/show'+env)['text']=='TOKEN=changed\n','env edit')
            api('history')
        with check('real deploy, labels, down without volumes, explicit volume deletion and folder deletion'):
            vol=name+'_data'
            require(docker('container','inspect',name).returncode and docker('volume','inspect',vol).returncode,'fixture collision')
            require(not docker('image','inspect','alpine:latest').returncode,'need local alpine:latest')
            try:
                job('deploy'+key,{'sha':sha,'text':sample})
                require(api(base)['active'],'not running')
                # A second state can only discover this existing project through Compose labels.
                external = ['--state',str(c.root/'external'),'file']
                require(cli(*external,'show',name,'compose.yaml').stdout==sample.encode(),'label-only project')
                cli(*external,'delete',name,code=1)
                post('delete',{'confirm':name},409)
                require(api(base+'/volumes')==[vol],'wrong volume list')
                post('down',{'volumes':[vol]},400)
                post('down',{'volumes':['other'],'confirm':'delete'},409)
                job('down',{})
                require(not docker('volume','inspect',vol).returncode,'lost volume')
                job('down',{'volumes':[vol],'confirm':'delete'})
                require(docker('volume','inspect',vol).returncode,'volume survived')
                job('delete',{'confirm':name})
                require(not root.exists(),'folder survived')
            finally:
                docker('rm','-f',name); docker('volume','rm',vol)

    with check('single and list merges discover env_file; cyclic, excessive and unsafe imports fail closed'):
        cli('file','create',name)
        local=root/'local.env'
        local.write_text('TOKEN='+c.marker+'\n')
        template = ('x-path: &path local.env\n'
                    'x-common: &common\n  env_file: *path\n'
                    'x-more: &more\n  image: alpine:latest\n'
                    'services:\n  first:\n    <<: *common\n    image: alpine:latest\n'
                    '  second:\n    <<: [*more, *common]\n')
        path.write_text(template)
        cli('file','check',name)
        require(b'local.env' in cli('file','list',name).stdout,'merged environment missing')
        save(template.encode())
        local.unlink();local.symlink_to(c.key)
        cli('file','check',name,code=1)
        local.unlink()
        for escaped in ['../key',str(c.key)]:
            for merge in ['*common','[*more, *common]']:
                path.write_text(template.replace('local.env',escaped).replace('<<: *common','<<: '+merge))
                cli('file','check',name,code=1)
                require(b'key' not in cli('file','list',name).stdout,'external env_file listed')
        for feature in ['include','extends','label_file']:
            path.write_text('x-base: &base {'+feature+': nope.yaml}\n'+('<<: *base\nservices: {}' if feature=='include' else 'services: {app: {<<: *base, image: alpine}}'))
            require(feature.encode() in cli('file','check',name,code=1).stderr,'missing feature name')
        bomb='x-0: &a0 [x]\n'+''.join(f'x-{i}: &a{i} ['+', '.join([f'*a{i-1}']*8)+']\n' for i in range(1,10))
        for bad in ['x-cycle: &cycle {<<: *cycle}\n',bomb]:
            path.write_text(bad+'services: {}\n')
            require(b'YAML' in cli('file','check',name,code=1,timeout=8).stderr,'expansion not bounded')
        path.write_text('services: {}\n')
        cli('file','delete',name)
    with check('ordered custom env files: mirrored edits, private external file, deploy, down and recovery'):
        folder=c.root/'project';folder.mkdir()
        config=folder/'compose.yaml'; first=folder/'compose.env'; last=folder/'override.env'; outside=c.root/'elsewhere.env'
        first.write_text('SECONDS_TO_WAIT=invalid\n')
        last.write_text('SECONDS_TO_WAIT=3\n')
        outside.write_text('TAG=latest\nPRIVATE='+c.marker+'\n')
        config.write_text('services:\n  app:\n    image: alpine:${TAG:?}\n    pull_policy: never\n    network_mode: none\n'
                          '    container_name: '+name+'\n    stop_grace_period: ${SECONDS_TO_WAIT}s\n    command: [sleep, "180"]\n')
        require(docker('container','inspect',name).returncode,'fixture collision')
        try:
            start=docker('compose','-p',name,'--project-directory',str(folder),'-f',str(config),
                         '--env-file',str(first),'--env-file',str(outside),'--env-file',str(last),'up','-d','--pull','never')
            require(start.returncode==0,'could not start env fixture')
            cli('file','check',name)
            listing=cli('file','list',name)
            require(b'outside' in listing.stderr and b'elsewhere' not in listing.stdout,'external file not private')
            with c.server('--allow-actions','--allow-manage'):
                info=api(base); names={x['name']:x['id'] for x in info['files']}
                require(info['external_env'] and set(names)=={'.env','compose.yaml','compose.env','override.env'},'wrong custom file list')
                api(base+'/show?id='+hashlib.sha256(str(outside).encode()).hexdigest(),400)
                key='?id='+names['override.env']; sha=api(base+'/show'+key)['sha']
                job('save'+key,{'sha':sha,'text':'SECONDS_TO_WAIT=invalid\n'},False)
                job('save'+key,{'sha':sha,'text':'SECONDS_TO_WAIT=5\n'})
                require(last.read_text()=='SECONDS_TO_WAIT=5\n','wrong environment file saved')
                key='?id='+names['compose.yaml']; view=api(base+'/show'+key)
                job('deploy'+key,{'sha':view['sha'],'text':view['text']+'# updated\n'})
                label=docker('inspect','-f','{{index .Config.Labels "com.docker.compose.project.environment_file"}}',name)
                require(label.stdout.decode().strip()==','.join(map(str,[first,outside,last])),'lost --env-file order')
                job('down',{})
                require(docker('container','inspect',name).returncode,'normal down failed')
                job('deploy'+key,api(base+'/show'+key))
                config.write_text('services: [')
                denied=cli('file','down',name,code=1)
                require(b'--confirm-invalid' in denied.stderr,'no warning')
                job('down',{},False)
                require(not docker('container','inspect',name).returncode,'unconfirmed down')
                job('down',{'confirm_invalid':name})
                require(docker('container','inspect',name).returncode,'confirmed down failed')
                require(config.read_text()=='services: [','invalid file modified')
        finally:
            docker('rm','-f',name)

c.main(test)
