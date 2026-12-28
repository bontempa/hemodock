"""Real Docker, using only fresh resources. Loopback registry only, no external calls or bulk cleanup."""
import json, os, secrets, subprocess, time, tarfile
import common as c
from common import check, require, api

prefix = 'hemodock-e2e-resources-' + secrets.token_hex(5)
app, other, vol, restored, net, tag = [prefix+'-'+x for x in ('app','other','data','copy','net','image')]


def docker(*args, ok=True):
    p = subprocess.run(['docker', *args], capture_output=True, timeout=45)
    require(not ok or not p.returncode, 'docker '+args[0]+' failed')
    return p.stdout.decode().strip()


def inspect(name):
    return json.loads(docker('inspect', name))[0]


def cli(*args, data='', code=0):
    body = data if isinstance(data, str) else json.dumps(data)
    p = subprocess.run(c.command(*args), input=body.encode(), capture_output=True, timeout=55)
    c.safe(p.stdout+p.stderr)
    require(p.returncode == code, ' '.join(args[:2])+' exit '+str(p.returncode)+' '+p.stderr.decode()[:180])
    return p.stdout.decode()


def post(path, code=202, **kw):
    return api(path, code, 'POST', body=json.dumps(kw).encode())


def job(path, state='ok', **kw):
    n = post(path, **kw)['id']
    for _ in range(300):
        x = next(x for x in api('jobs') if x['id']==n)
        if x['state']!='running':
            require(x['state']==state, path+': '+x['output'][:180]); return x
        time.sleep(.15)
    raise AssertionError('job timed out')


def check_original(before):
    current=inspect(app)
    require(current['Id']==before['Id'] and current['State']['Running'], 'original not running under its own name')
    docker('exec',app,'test','-f','/data/.probe')


def interrupt(step):
    before=inspect(app)
    marker=c.state/'replacements'/(app+'.json')
    env=os.environ.copy()
    if step=='rename':
        # Kill the real worker at the gap after Docker has renamed the original, before its CLI returns.
        hook=c.root/'docker'
        hook.write_text('#!/bin/sh\n/usr/bin/docker "$@" || exit 1\nif [ "$1" = rename ]; then kill -KILL "$PPID"; fi\n')
        hook.chmod(0o700);env['PATH']=str(c.root)+':'+env['PATH']
    proc=subprocess.Popen(c.command('container','recreate',app),env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    try:
        proc.stdin.write(b'{"WorkingDir":"/"}');proc.stdin.close()
        if step=='verify':
            for _ in range(600):
                if marker.exists() and json.loads(marker.read_bytes())['step']=='verify':break
                if proc.poll() is not None:break
                time.sleep(.05)
            require(proc.poll() is None and marker.exists() and json.loads(marker.read_bytes())['step']==step,'did not reach verification')
            proc.kill()
        require(proc.wait(35)==-9,'expected SIGKILL')
        raw=marker.read_bytes();c.safe(raw);record=json.loads(raw)
        require(record['step']==step and record['old']==before['Id'] and not marker.stat().st_mode&0o077,'incorrect or public checkpoint')
        require(inspect(record['saved'])['Id']==before['Id'],'parked identity changed')
        require(api('control/pending')==[app],'missing recovery action')
        if step=='verify':
            require(inspect(app)['Id']==record['fresh'],'replacement not installed')
            job('control/recover',name=app)
        else:cli('container','recover',app)
        check_original(before)
        require(not marker.exists() and not cli('history-pending').strip(),'recovery left a pending ticket')
    finally:
        if proc.poll() is None:proc.kill();proc.wait()
        if step=='rename':hook.unlink(missing_ok=True)


def image_defaults():
    old,new=prefix+'-old',prefix+'-new'
    try:
        for label,image in [('old',old),('new',new)]:
            docker('create','--pull=never','--name',other,'--network','none','alpine:latest','true')
            changes=['ENV VERSION='+label,'ENV PATH=/'+label,'WORKDIR /'+label,'USER '+('10' if label=='old' else '11'),
                     'LABEL edition='+label,'EXPOSE '+('8001' if label=='old' else '8002'),
                     'ENTRYPOINT ["/bin/'+('echo' if label=='old' else 'true')+'"]','CMD ["'+label+'"]']
            docker('commit',*[a for change in changes for a in ('--change',change)],other,image)
            docker('rm',other)
        docker('create','--pull=never','--name',other,'--network','none','--label','custom=kept','-e','EXTRA=kept',old)
        before=inspect(other);cli('container','recreate',other,data={'Image':new});after=inspect(other)
        cfg=after['Config'];defaults=inspect(new)['Config']
        for key in ['Cmd','Entrypoint','User','WorkingDir','ExposedPorts']:
            require(cfg[key]==defaults[key],key+' copied from old image')
        require('VERSION=new' in cfg['Env'] and 'PATH=/new' in cfg['Env'] and 'EXTRA=kept' in cfg['Env'],'inherited env not reset')
        require(cfg['Labels']['edition']=='new' and cfg['Labels']['custom']=='kept','label merge failed')
        require(cfg['Hostname']==after['Id'][:12]!=before['Id'][:12],'old generated hostname retained')
        require(after['State']['Status']=='created' and not after['State']['Running'],'stopped edit started')
    finally:
        docker('rm','-f',other,ok=False)
        for image in (old,new):docker('image','rm','--no-prune',image,ok=False)


def account_routes():
    def sign_in(name,role,*stacks):
        password=secrets.token_hex(20)
        cli('user','add',name,role,*stacks,data=password)
        body=json.dumps(dict(name=name,password=password)).encode()
        _,ticket=c.request('/login',202,'POST',False,body)
        for _ in range(200):
            time.sleep(.1)
            headers,data=c.request('/login',(202,204),'POST',False,ticket)
            if not data:return ['Cookie: '+headers['set-cookie'].split(';')[0]]
        raise AssertionError('sign-in timed out')
    limited=sign_in('limited','manager',prefix)
    viewer=sign_in('watcher','viewer')
    reads=['control/pending','control/config/'+app,'inventory/system/df','inventory/volume/backups',
           'inventory/image/history?name='+inspect(app)['Image'],'inventory/image/users?name='+inspect(app)['Image'],
           'inventory/volume/users?name='+vol,'inventory/network/users?name='+net]
    writes=['control/'+x for x in 'pause unpause kill rename start stop restart create recreate recover rm'.split()]
    for kind,actions in [('image','pull build tag rm'),('volume','create backup restore rm'),
                         ('network','create rm connect disconnect'),('system','clean')]:
        writes.extend('inventory/'+kind+'/'+x for x in actions.split())
    for path in reads:api(path,404,auth=False,extra=limited)
    for path in writes:
        for actor,status in [(limited,404),(viewer,403)]:
            api(path,status,'POST',False,b'{}',extra=actor)
    for path in reads[:2]+[reads[3]]:api(path,403,auth=False,extra=viewer)
    events=api('users/audit')
    for action,target in [('pause',app),('connect',net),('create',vol)]:
        require(any(e['person']=='admin' and e['address']=='127.0.0.1' and e['action']==action and e['target']==target
                    for e in events),'missing audit address for '+action)


def standalone_updates(ref,publish):
    name=prefix+'-solo'
    marker=c.state/'replacements'/(name+'.json')
    def scan():
        row,=json.loads(cli('update','check','--json','--only',name))
        require(row['state']=='available' and not row['blocked'],str(row))
        return row['digest']
    def restored(old,digest,since):
        now=inspect(name)
        require(now['Id']==old['Id'] and now['State']['Running'],'lost original ID')
        require(inspect(ref)['Id']==old['Image']==now['Image'],'wrong restored tag')
        starts=docker('events','--since',since,'--until',str(time.time()),'--filter','container='+old['Id'],
                      '--filter','event=start','--format','{{.Action}}')
        require(starts=='start','expected exactly one restart of the original: '+starts)
        book=api('updates')['book']
        require(not book['pending'] and digest in book['bad'],'unsettled receipt or missing hold')
        require(not marker.exists() and not cli('history-pending').strip(),'pending action')
    try:
        publish('one');cli('image','pull',ref)
        docker('run','--name',name,'--network','none','--pull=never','--stop-timeout','1','-d','-e','KEEP=yes',ref)
        with check('image-only CLI help, expected ID, no stdin and same-tag defaults'):
            require('--image' in cli('container','recreate','--help'),'missing help')
            before=inspect(name)
            cli('container','recreate',name,'--image',ref,'0'*64,code=1)
            require(inspect(name)['Id']==before['Id'],'ignored stale id')
            cli('container','recreate',name,'--image',ref,before['Id'])
            require(inspect(name)['Id']!=before['Id'],'no replacement')
        with check('standalone job replaces same tag and uses exactly one history turn'):
            job('updates/schedule',hours=0,timeout=2)  # Shorter than the standalone proof period.
            old=inspect(name);publish('two');scan()
            before=len(api('history'));start=time.monotonic()
            job('updates/apply',target=name,names=[name],stamp=api('updates')['stamp'])
            now=inspect(name);history=api('history')
            require(time.monotonic()-start>=10 and now['Image']!=old['Image'] and now['Image']==inspect(ref)['Id'],'wrong replacement')
            require({'KEEP=yes','VERSION=two'}<=set(now['Config']['Env']) and now['Config']['Cmd']==['/tiny','two'],'old defaults leaked')
            require(len(history)==before+1 and not cli('history-pending').strip(),'extra or unfinished action')
        with check('manual standalone rollback after success'):
            cli('update','rollback',name)
            require(inspect(name)['Image']==old['Image']==inspect(ref)['Id'] and inspect(name)['State']['Running'],'rollback failed')
        for version in ['crash','unhealthy','interrupt']:
            with check('standalone '+version+' restores ID, tag and holds digest'):
                old=inspect(name);publish(version);digest=scan();since=str(time.time())
                if version=='interrupt':
                    with subprocess.Popen(c.command('update','apply',name),stdout=subprocess.PIPE,stderr=subprocess.PIPE) as child:
                        try:
                            for _ in range(400):
                                if child.poll() is not None:raise AssertionError(child.stderr.read().decode())
                                if marker.exists() and json.loads(marker.read_text())['step']=='verify':break
                                time.sleep(.05)
                            else:raise AssertionError('never reached proof period')
                        finally:child.kill();child.wait()
                        require(child.returncode==-9,'worker not killed')
                    err=c.cli('update','resolve',code=1).stderr
                    require(b'container recover' in err and marker.exists(),'accepted unproved replacement')
                    cli('container','recover',name)
                    started=inspect(name)['State']['StartedAt']
                    cli('update','resolve')
                    require(inspect(name)['State']['StartedAt']==started,'resolve restarted original')
                else:
                    result=job('updates/apply','failed',target=name,names=[name],stamp=api('updates')['stamp'])
                    require('Rolled back' in result['output'],result['output'])
                restored(old,digest,since)
    finally:
        for n in docker('ps','-a','--filter','name='+name,'--format','{{.Names}}').splitlines():
            if n==name or n.startswith((name+'-old-',name+'-new-')):docker('rm','-f',n,ok=False)
        repo=ref.rsplit(':',1)[0]
        for tag in docker('images','--format','{{.Repository}}:{{.Tag}}',repo).splitlines():
            if tag.startswith(repo+':hemodock-previous-'):docker('image','rm','--no-prune',tag,ok=False)


def local_images():
    # Serve a single actual Docker v2 manifest, config and compressed layer on loopback.
    import gzip,hashlib,http.server,io,threading
    def digest(data):return 'sha256:'+hashlib.sha256(data).hexdigest()
    def encode(x):return json.dumps(x,separators=(',',':')).encode()
    files={}; seen=[]
    def blob(data,media):
        files[digest(data)]=(media,data)
        return dict(mediaType=media,size=len(data),digest=digest(data))
    tar=io.BytesIO()
    tiny=c.root/'resource-tiny'
    subprocess.run(['gcc','-Os','-static','-s','-xc','-','-o',tiny],check=True,input=b"""
#include <unistd.h>
#include <string.h>
int main(int argc,char **argv) {
    if(argc<2 || !strcmp(argv[1],"fail"))return 1;
    if(!strcmp(argv[1],"crash")){sleep(1);return 1;}
    for(;;)pause();
}""")
    with tarfile.open(fileobj=tar,mode='w') as archive:
        archive.add(tiny,arcname='tiny')
    layer=tar.getvalue()
    media='application/vnd.docker.distribution.manifest.v2+json'
    manifest=b''
    def publish(version):
        nonlocal manifest
        settings=dict(Labels={'test':prefix},Cmd=['/tiny',version],Env=['VERSION='+version])
        if version=='unhealthy':settings['Healthcheck']=dict(Test=['CMD','/tiny','fail'],Interval=1000000000,Retries=1)
        config=encode(dict(architecture='amd64',os='linux',rootfs=dict(type='layers',diff_ids=[digest(layer)]),
                           config=settings,history=[dict(created_by='resources')]))
        manifest=encode(dict(schemaVersion=2,mediaType=media,config=blob(config,'application/vnd.docker.container.image.v1+json'),
                             layers=[blob(gzip.compress(layer,mtime=0),'application/vnd.docker.image.rootfs.diff.tar.gzip')]))
    publish('one')
    class Registry(http.server.BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            key=self.path.split('?')[0].split('/')[-1]
            if self.path=='/v2/':typ,data='application/json',b'{}'
            elif key in ('probe',digest(manifest)):typ,data=media,manifest
            elif key in files:typ,data=files[key]
            else:self.send_error(404);return
            self.send_response(200);self.send_header('Content-Type',typ);self.send_header('Content-Length',str(len(data)))
            self.send_header('Docker-Content-Digest',digest(data));self.send_header('Docker-Distribution-Api-Version','registry/2.0');self.end_headers()
            if self.command=='GET':seen.append(key);self.wfile.write(data)
        do_HEAD=do_GET
    with http.server.ThreadingHTTPServer(('127.0.0.1',0),Registry) as server:
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        ref=f'127.0.0.1:{server.server_port}/{prefix}:probe';built=prefix+'-scratch:probe'
        try:
            with check('real pull from loopback registry, including compressed layer'):
                result=job('inventory/image/pull',name=ref)
                require(set(files).issubset(seen),'daemon did not fetch config and layer')
                require(inspect(ref)['Config']['Labels']['test']==prefix,'wrong registry image')
                require('succeeded' in result['output'],'missing pull status')
            standalone_updates(ref,publish)
            with check('real Docker build from stdin, no context or base image'):
                result=job('inventory/image/build',name=built,dockerfile='FROM scratch\nLABEL test='+prefix+'\n')
                require(inspect(built)['Config']['Labels']['test']==prefix,'missing build label')
                require('Build step' in result['output'],'missing real build progress')
        finally:
            server.shutdown();thread.join()
            for image in [ref,built]:docker('image','rm','--no-prune',image,ok=False)


def missing_image():
    # The Unix socket fixture returns 404 for image inspect. Never remove a live base image.
    import threading
    from hostile import Fake, Engine, cid, name
    saved=c.sock
    c.sock=c.root/'missing.sock'
    try:
        with Fake(str(c.sock),Engine) as server:
            server.rows=[dict(Id=cid,Names=['/'+name],Image='fixture',ImageID='sha256:'+cid,State='running',Status='Up',Created=123,Ports=None,Mounts=None,NetworkSettings={'Networks':None},Labels={})]
            server.mode='';server.tty=False;server.seen=[]
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                result=subprocess.run(c.command('container','recreate',name),input=b'{"Image":"different"}',capture_output=True,timeout=10)
                c.safe(result.stderr+result.stdout)
                require(result.returncode==1 and b'--keep-defaults' in result.stderr,'no explicit fallback for missing image')
                require(not any(verb=='POST' for verb,_,_ in server.seen),'modified container without consent')
                server.seen.clear()
                cli('system','clean','container:'+cid,code=1)
                paths=[path for _,path,_ in server.seen]
                require(paths.count('/containers/json?all=1')==1 and '/containers/'+cid+'/json' in paths and '/system/df' not in paths,'cleanup did not check one item directly')
            finally:server.shutdown();thread.join()
    finally:c.sock=saved


def test():
    with check('missing local image needs confirmation; cleanup uses direct inspect'):missing_image()
    with check('read-only denies inspection of values and writes'), c.server():
        api('control/config/'+app,403)
        post('control/pause',403,name=app)
        post('inventory/network/create',403,name=net)
        api('inventory/volume/backups',403)
    with check('action permission alone cannot edit'), c.server('--allow-actions'):
        post('control/rm',403,name=app)
        post('inventory/system/clean',403,ids=['all'])
    for kind, names in [('container',[app,other]), ('volume',[vol,restored]), ('network',[net]), ('image',[tag])]:
        for name in names:
            require(not docker(kind,'inspect',name,ok=False).strip('[] \n'), 'fixture name already in use')
    try:
        with c.server('--allow-actions','--allow-manage'):
            local_images()
            with check('reject hostile references and traversal'):
                post('control/rm',400,name=app,others=['--force'])
                post('control/kill',400,name=app,value='TERM;echo bad')
                post('inventory/image/pull',400,name='--all-tags')
                post('inventory/volume/restore',400,name=vol,value='../backup.tar.gz')
                post('inventory/system/clean',400,ids=['volume:../other:123'])
                post('control/create',400,name='bad/name',config={'Image':'alpine'})
                cli('container','rm','--force',code=2)
            with check('private configuration by stdin and environment names only on detail'):
                job('inventory/volume/create',name=vol,config={'Driver':'local','Labels':{'test':'yes'}})
                job('inventory/network/create',name=net,config={'Driver':'bridge','Attachable':True,'Internal':True,'Labels':{'com.docker.compose.project':prefix}})
                require(json.loads(docker('volume','inspect',vol))[0]['Labels']['test']=='yes','missing label')
                config={'Image':'alpine:latest','Env':['PRIVATE='+c.marker], 'Cmd':['sh','-c',"trap 'exit 0' TERM; while :; do sleep 1; done"],
                        'HostConfig':{'Binds':[vol+':/data'],'NetworkMode':'bridge','Memory':33554432}}
                job('control/create',name=app,config=config)
                require('PRIVATE' in api('containers/'+app)['environment'],'missing key')
                require('PRIVATE='+c.marker in inspect(app)['Config']['Env'],'environment not delivered')
                docker('exec',app,'touch','/data/.probe')
                require(api('inventory/volume/users?name='+vol)==[app],'volume reference missing')
                post('inventory/volume/rm',400,name=vol)
                job('inventory/volume/rm','failed',name=vol,confirm='delete')
            with check('pause, unpause, rename, connect, disconnect and inspect references'):
                job('control/pause',name=app); require(inspect(app)['State']['Paused'],'not paused')
                cli('container','unpause',app)
                cli('container','rename',app,other); cli('container','rename',other,app)
                job('inventory/network/connect',name=net,value=app)
                require(api('inventory/network/users?name='+net)==[app],'network reference missing')
                job('inventory/network/disconnect',name=net,value=app)
                docker('network','connect','--alias','alias-probe',net,app)
            with check('scoped account 404, viewer denied all writes and audit source'):account_routes()
            with check('failed create and failed start restore original running ID, data and name'):
                before=inspect(app)
                for edit in [{'Image':prefix+'-missing:absent'},{'Cmd':['/no-such-program']}]:
                    j=job('control/recreate','failed',name=app,config=edit,id=before['Id'])
                    require('original container was restored' in j['output'],'no rollback: '+j['output'][:160])
                    after=inspect(app)
                    require(after['Id']==before['Id'] and after['State']['Running'],'rollback lost running identity')
                    docker('exec',app,'test','-f','/data/.probe')
            with check('edit preserves networks, aliases, memory, mounts and environment'):
                before=inspect(app)
                start=time.monotonic();cli('container','recreate',app,data={'WorkingDir':'/data'})
                require(time.monotonic()-start>=10,'deleted original too early')
                after=inspect(app)
                require(before['Id'] != after['Id'] and after['State']['Running'],'no replacement')
                require(after['Config']['WorkingDir']=='/data' and after['Config']['Env']==before['Config']['Env'],'lost config')
                require(after['HostConfig']['Memory']==33554432,'lost limit')
                require('alias-probe' in after['NetworkSettings']['Networks'][net]['Aliases'],'lost alias')
                docker('exec',app,'test','-f','/data/.probe')
                job('control/recreate','failed',name=app,id=before['Id'],config={'WorkingDir':'/'})
            for label,edit in [('exits after 1s',{'Cmd':['sh','-c','sleep 1']}),
                               ('exits after 5s',{'Cmd':['sh','-c','sleep 5']}),
                               ('becomes unhealthy',{'Healthcheck':{'Test':['CMD','false'],'Interval':1000000000,'Retries':1}}),
                               ('restart loop',{'Cmd':['sh','-c','sleep 1; exit 1'],'HostConfig':{'RestartPolicy':{'Name':'always'}}})]:
                with check('restore original ID and data when replacement '+label):
                    before=inspect(app);j=job('control/recreate','failed',name=app,config=edit)
                    require('original container was restored' in j['output'],'no rollback: '+j['output'][:180]);check_original(before)
            for step in ['rename','verify']:
                with check('recover SIGKILL at '+step):interrupt(step)
            for flag,value in [('--network','container:'+app),('--pid','container:'+app),('--ipc','container:'+app),('--volumes-from',app+':ro')]:
                with check('refuse shared '+flag+' before stopping'):
                    before=inspect(app)
                    try:
                        docker('create','--pull=never','--name',other,flag,value,'alpine:latest','true')
                        j=job('control/recreate','failed',name=app,config={'WorkingDir':'/'})
                        require(other in j['output'] and inspect(app)['State']['StartedAt']==before['State']['StartedAt'],'did not name dependent or stopped original')
                    finally:docker('rm','-f',other,ok=False)
            with check('different local image drops inherited defaults and generated hostname, keeps overrides'):image_defaults()
            with check('stopped edit stays stopped; explicit start waits for healthy'):
                cli('container','stop',app);cli('container','recreate',app,data={'WorkingDir':'/'})
                require(inspect(app)['State']['Status']=='created','stopped container started unexpectedly')
                job('control/recreate',name=app,start=True,config={'Healthcheck':{'Test':['CMD','true'],'Interval':1000000000,'Retries':1}})
                require(inspect(app)['State']['Health']['Status']=='healthy','did not wait for healthy')
                docker('exec',app,'test','-f','/data/.probe')
            with check('Compose refused and bulk commands operate on selected names only'):
                docker('run','--pull=never','-d','--network','none','--stop-timeout','1','--name',other,'--label','com.docker.compose.project='+prefix,'alpine:latest','sleep','300')
                api('control/config/'+other,409)
                job('control/recreate','failed',name=other,config={'WorkingDir':'/'})
                job('control/stop',name=app,others=[other])
                require(not any(inspect(x)['State']['Running'] for x in (app,other)),'bulk stop failed')
                job('control/start',name=app,others=[other])
                require(all(inspect(x)['State']['Running'] for x in (app,other)),'bulk start failed')
                cli('container','kill',other,'SIGKILL')
                cli('container','rm',other,'--force')
            with check('backup, restore and refuse nonempty destination including hidden files'):
                job('inventory/volume/backup',name=vol)
                archives=api('inventory/volume/backups'); file=archives['files'][0]
                with tarfile.open(c.state/'backups'/'volumes'/file) as f:
                    require('./.probe' in f.getnames(),'backup missing file')
                job('inventory/volume/restore',name=restored,value=file)
                docker('run','--rm','--pull=never','--name',other,'--network','none','-v',restored+':/data:ro','alpine:latest','test','-f','/data/.probe')
                job('inventory/volume/restore','failed',name=restored,value=file)
            with check('image tag and layer projection, report blocking users'):
                cli('image','tag','alpine:latest',tag)
                require(json.loads(cli('image','history',tag)), 'empty layers')
                require(app in job('inventory/image/rm','failed',name=tag)['output'],'missing image user')
            with check('disk preview, stale selection rejected and only chosen ID removed'):
                cli('container','stop',app)
                items=json.loads(cli('system','df'))
                require(any(x['kind']=='network' and x['name']==net and x['stack']==prefix for x in items),'missing network stack')
                item=next(x for x in items if x['name']==app and x['kind']=='container')
                require(item['available'] and item['id']=='container:'+inspect(app)['Id'],'wrong preview')
                cli('container','start',app)
                job('inventory/system/clean','failed',ids=[item['id']])
                require(inspect(app)['State']['Running'],'stale selection removed a running container')
                cli('container','stop',app)
                job('inventory/system/clean',ids=[item['id']])
                require(not docker('container','inspect',app,ok=False).strip('[] \n'),'selected ID still exists')
                docker('volume','inspect',vol);docker('volume','inspect',restored)
                keys=[x['id'] for x in json.loads(cli('system','df')) if x['name'] in (net,vol,restored) and x['kind'] in ('volume','network')]
                require(len(keys)==3,'missing cleanable items')
                post('inventory/system/clean',400,ids=keys)
                post('inventory/system/clean',400,ids=keys+['--confirm=delete'])
                job('inventory/system/clean',ids=keys,confirm='delete')
                for kind,name in [('volume',vol),('volume',restored),('network',net)]:
                    require(not docker(kind,'inspect',name,ok=False).strip('[] \n'),'selected resource still present')
                require(not cli('history-pending').strip(),'pending ticket')
                api('history');api('jobs')
            with check('build and pull progress redact child output and pipe Dockerfile'):
                # Isolate the CLI transport: no real registry or shared builder state.
                shim=c.root/'docker'
                shim.write_text('#!/bin/sh\ncase "$1" in\n build) read line; test "$line" = "FROM scratch" || exit 1; echo "Step 1/2 : ENV PRIVATE='+c.marker+'";;\n pull) echo "012345abcdef: Pull complete"; echo "'+c.marker+'";;\n *) exit 1;; esac\n')
                shim.chmod(0o700); old=os.environ['PATH']; os.environ['PATH']=str(c.root)+':'+old
                try:
                    require('Build step 1/2' in cli('image','build',tag,data='FROM scratch\n'),'no build progress')
                    require('Pull complete' in cli('image','pull',tag),'no layer progress')
                finally:
                    os.environ['PATH']=old
    finally:
        for candidate in docker('ps','-a','-f','name='+prefix,'--format','{{.Names}}').splitlines():
            if candidate.startswith(prefix+'-'):docker('rm','-f',candidate,ok=False)
        for name in (app,other):docker('rm','-f',name,ok=False)
        for name in (vol,restored):docker('volume','rm',name,ok=False)
        docker('network','rm',net,ok=False)
        docker('image','rm','--no-prune',tag,ok=False)


c.main(test)
