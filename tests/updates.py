"""Local registry exercise; uses no shared tags or builder cache. Requires gcc -static."""
import hashlib, io, json, os, subprocess, tarfile, time, urllib.request
from contextlib import contextmanager
from pathlib import Path
import common as c
from common import check, require

P = 'hemodock-e2e-updates'
REG = P+'-registry'
APP = P+'-app'
SIDE = P+'-side'
OUT = P+'-outside'
PIN = P+'-pin'
LOCAL = P+'-local'


def docker(*args, data=None):
    r = subprocess.run(['docker', *args], input=data, capture_output=True, timeout=60)
    require(not r.returncode, 'docker '+args[0]+' failed: '+r.stderr.decode()[-300:])
    return r.stdout.decode().strip()


def image(tag, files, labels=()):
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode='w') as tar:
        for name, data in files.items():
            f = tarfile.TarInfo(name)
            f.mode, f.size = 0o755, len(data)
            tar.addfile(f, io.BytesIO(data))
    args = []
    for label in labels:
        args += ['--change', 'LABEL '+label]
    return docker('import', *args, '-', tag, data=b.getvalue())


@contextmanager
def fixture():
    require(not docker('ps','-a','--filter','name='+P,'--format','{{.Names}}'), 'name already in use')
    port = c.free_port()
    repo = f'127.0.0.1:{port}/{P}'
    require(not docker('images','-q',repo), 'tag already in use')
    archive = os.getenv('HEMODOCK_REGISTRY_TAR')
    blob = Path(archive).read_bytes() if archive else urllib.request.urlopen(
        'https://github.com/distribution/distribution/releases/download/v3.0.0/registry_3.0.0_linux_amd64.tar.gz',timeout=40).read()
    require(hashlib.sha256(blob).hexdigest() == '61c9a2c0d5981a78482025b6b69728521fbc78506d68b223d4a2eb825de5ca3d','registry checksum')
    with tarfile.open(fileobj=io.BytesIO(blob)) as tar:
        exe = tar.extractfile('registry').read()
    subprocess.run(['gcc','-static','-Os','-s','-o',c.root/'tiny','-xc','-'],check=True,
                   input=b'''#include <unistd.h>
#include <string.h>
#include <arpa/inet.h>
int main(int n, char **v) {
    struct sockaddr_in a={.sin_family=AF_INET,.sin_port=htons(4911),.sin_addr.s_addr=htonl(INADDR_LOOPBACK)};
    if(n==1)for(;;) pause();
    if(!strcmp(v[1],"check")){if(!access("/slow",0))sleep(4);return access("/ok",0);}
    int fd=socket(AF_INET,SOCK_STREAM,0);
    if(!strcmp(v[1],"probe")) {
        char c=0;
        return connect(fd,(void*)&a,sizeof a)||read(fd,&c,1)!=1||c!='Y';
    }
    if(bind(fd,(void*)&a,sizeof a)||listen(fd,8))return 1;
    for(;;){int c=accept(fd,0,0);write(c,access("/disconnect",0)?"Y":"N",1);close(c);}
}''')
    tags, names = [], []
    def start(n,*args):
        docker('run','--name',n,'--pull','never','-d',*args)
        names.append(n)
    def version(v):
        files = {'tiny':(c.root/'tiny').read_bytes(), 'version':v.encode()}
        if v != 'bad': files['ok'] = b''
        if v.startswith('slow'): files['slow'] = b''
        if v=='disconnect': files['disconnect'] = b''
        tag = repo+':'+v
        ident = image(tag, files, ['org.opencontainers.image.version='+('\"<img src=x onerror=alert(1)>\"' if v=='local' else v),'org.opencontainers.image.source=https://example.org/releases'])
        tags.append(tag)
        if v != 'local':
            docker('push',tag)
            url = f'http://127.0.0.1:{port}/v2/{P}/manifests/'
            with urllib.request.urlopen(urllib.request.Request(url+v,headers={'Accept':'application/vnd.docker.distribution.manifest.v2+json, application/vnd.oci.image.manifest.v1+json'})) as r:
                manifest, mime = r.read(), r.headers['Content-Type']
            with urllib.request.urlopen(urllib.request.Request(url+'stable',data=manifest,method='PUT',headers={'Content-Type':mime})) as r:
                assert r.status == 201
        return ident
    try:
        image(repo+':registry',{'registry':exe,'config.yml':b'version: 0.1\nstorage:\n  filesystem:\n    rootdirectory: /data\nhttp:\n  addr: :5000\n'})
        tags.append(repo+':registry')
        start(REG,'-p',f'127.0.0.1:{port}:5000',tags[-1],'/registry','serve','/config.yml')
        time.sleep(.5)
        version('one')
        stable = repo+':stable'
        docker('pull',stable)
        tags.append(stable)
        pinned = docker('image','inspect','-f','{{index .RepoDigests 0}}',stable)
        start(PIN,'--network','none',pinned,'/tiny')
        version('local')
        start(LOCAL,'--network','none','--label','hemodock.update=notify',repo+':local','/tiny')
        file = c.root/'compose.yaml'
        file.write_text(json.dumps({'services':{
            'app':{'container_name':APP,'image':stable,'network_mode':'none','command':['/tiny','listen'],
                   'stop_grace_period':'1s','healthcheck':{'test':['CMD','/tiny','check'],'interval':'1s','retries':1}},
            'side':{'container_name':SIDE,'image':repo+':local','network_mode':'service:app','command':['/tiny'],
                    'stop_grace_period':'1s','healthcheck':{'test':['CMD','/tiny','probe'],'interval':'1s','retries':1}}
        }}))
        names.extend([APP,SIDE])
        docker('compose','-p',P,'-f',str(file),'up','-d','--pull','never','--wait','app','side')
        yield version, stable, file
    finally:
        for n in reversed(names): docker('rm','-f',n)
        for tag in docker('images','--format','{{.Repository}}:{{.Tag}}',repo).splitlines():
            if tag.startswith(repo+':hemodock-previous-') or tag == repo+':index': docker('image','rm',tag)
        for tag in reversed(tags): docker('image','rm',tag)



def scan():
    rows = json.loads(c.cli('update','check','--json','--only',APP,PIN,LOCAL).stdout)
    require(len(rows) == 3,'wrong number of observations')
    return {r['name']:r for r in rows}


def post(path,value,status=202):
    return c.api('updates/'+path,status,'POST',body=json.dumps(value).encode())


def finish(job):
    for _ in range(400):
        j = next(x for x in c.api('jobs') if x['id']==job['id'])
        if j['state'] != 'running':
            require(j['state']=='ok','job failed: '+j['output'][-200:])
            return j
        time.sleep(.1)
    raise AssertionError('job still running')


def current():
    return docker('inspect','-f','{{.Image}} {{.State.Health.Status}}',APP)


def network():
    owner=docker('inspect','-f','{{.Id}}',APP)
    mode=docker('inspect','-f','{{.HostConfig.NetworkMode}}',SIDE)
    require(mode=='container:'+owner,'dependent joined a stale network: '+mode)
    docker('exec',SIDE,'/tiny','probe')
    require(docker('inspect','-f','{{.State.Health.Status}}',SIDE)=='healthy','dependent not healthy')
    return docker('inspect','-f','{{.Id}}',SIDE)


def book(): return json.loads((c.state/'conf'/'updates.json').read_text())


def interrupt(image, action="apply"):
    with subprocess.Popen(c.command('update',action,P),stdout=subprocess.PIPE,stderr=subprocess.PIPE) as child:
        try:
            for _ in range(300):
                if child.poll() is not None: raise AssertionError('worker exited early: '+child.stderr.read().decode())
                try: status=current()
                except AssertionError: status=''
                if book()['pending']==APP and status==image+' starting' and not Path(
                    f'/proc/{child.pid}/task/{child.pid}/children').read_text().strip(): break
                time.sleep(.08)
            else: raise AssertionError('worker never reached health wait')
            c.cli('update','resolve',code=1)
        finally:
            child.kill(); child.wait()
        require(child.returncode==-9 and book()['pending']==APP,'missing recovery marker')
    return docker('inspect','-f','{{.Id}}',APP)


def test():
    with fixture() as (version,stable,file):
        original = current()
        initial_side=network()
        with check('pinned, local, label and matching registry digest'):
            rows=scan()
            for name,expected in [(APP,'current'),(PIN,'pinned'),(LOCAL,'local')]:
                r=rows[name]
                require(r['state']==expected,name+': '+r['state']+' '+r['reason']+' '+r['old'])
            require(rows[LOCAL]['label']=='notify','update label ignored')
            require(rows[APP]['version']=='one' and rows[APP]['source'].startswith('https://'),'missing release details')
        two=version('two')
        with check('detect replacement without moving local tag'):
            r=scan()[APP]
            require(r['state']=='available' and r['old']!=r['digest'],r['state']+' '+r['reason'])
            require(docker('image','inspect','-f','{{.Id}}',stable)==original.split()[0],'check changed local tag')
        if os.getenv('HEMODOCK_UPDATES_UI_STATE'):
            import shutil, sys
            target=Path(os.environ['HEMODOCK_UPDATES_UI_STATE'])
            shutil.copytree(c.state,target,dirs_exist_ok=True)
            if not os.getenv('HEMODOCK_UPDATES_UI_PIPE'): return
            c.state=target
            print('READY',flush=True)
            if sys.stdin.readline().strip()!='interrupt': return
            slow=version('slow')
            scan()
            interrupt(slow)
            print('INTERRUPTED',flush=True)
            sys.stdin.readline()
            return
        with check('invalid CLI, missing permissions, remote refusal'), c.server():
            c.cli('update','policy','--bad','auto',code=2)
            c.cli('update','policy',P,'maybe',code=2)
            c.api('updates',401,auth=False)
            c.api('updates?server=other',409)
            for path in ['policy','check','schedule','apply','rollback','batch','resolve']: post(path,{},403)
        with check('policy, invalid input and stale confirmations'), c.server('--allow-actions','--allow-manage'):
            post('policy',{'name':'-bad','mode':'auto'},400)
            post('policy',{'name':P,'mode':'auto','days':'Fri;echo'},400)
            post('schedule',{'hours':1,'timeout':0},400)
            post('apply',{'target':P,'names':[APP],'stamp':'stale'},409)
            finish(post('schedule',{'hours':0,'timeout':8}))
            finish(post('policy',dict(name=P,mode='notify',days='Fri',start=2,end=5,wait=1,skip='beta*')))
            data=c.api('updates')
            require(data['book']['policies'][0]['mode']=='notify','policy not saved')
            post('apply',{'target':P,'names':[PIN],'stamp':data['stamp']},409)
        with check('live external network sharing blocks a previously confirmed plan'):
            docker('run','--pull','never','-d','--name',OUT,'--network','container:'+APP,stable.rsplit(':',1)[0]+':local','/tiny')
            try:
                p=c.cli('update','apply',P,code=1)
                require(OUT.encode() in p.stderr,'missing external dependent: '+p.stderr.decode())
                r=scan()[APP]
                require(r['blocked'] and OUT in r['reason'],'external container not named')
                require(network()==initial_side,'refusal restarted the dependent')
            finally: docker('rm','-f',OUT)
            r=scan()[APP]
            require([m['name'] for m in r['dependents']]==[SIDE],'missing restart plan: '+r['reason'])
        with check('changed source refuses pull and restart'):
            source=file.read_text()
            try:
                file.write_text(source.replace(':stable',':local'))
                c.cli('update','apply',P,code=1)
                require(current()==original,'source change caused a restart')
            finally: file.write_text(source)
        with check('recorded job installs expected image, waits for health and refuses overlap'), c.server('--allow-actions'):
            data=c.api('updates')
            post('apply',{'target':P,'names':[APP],'stamp':data['stamp']},409)
            ask={'target':P,'names':[APP,SIDE],'stamp':data['stamp']}
            job=post('apply',ask)
            post('apply',ask,409)
            finish(job)
            require(current()==two+' healthy','new image not healthy')
            require(network()!=initial_side,'dependent not recreated')
            h=c.api('updates')['book']['history'][-1]
            require(h['before']['version']=='one' and h['after']['version']=='two','release versions missing')
        with check('manual rollback returns to previous id'):
            c.cli('update','rollback')
            require(current()==original,'wrong restored image')
            network()
        version('bad')
        with check('failed health restores previous ID, records rollback and blocks the digest'):
            r=scan()[APP]
            require(r['state']=='available' and not r['blocked'],'bad release not detected')
            p=c.cli('update','apply',P,code=1)
            require(b'Rolled back' in p.stderr,'not rolled back: '+p.stderr.decode())
            require(current()==original,'wrong image after rollback')
            network()
            require(scan()[APP]['blocked'],'failed digest not blocked')
            c.cli('update','apply',P,code=1)
            history=c.listing('history')
            require(any(x['action']=='apply' and not x['ok'] for x in history),'missing failed action')
            require(not c.cli('history-pending').stdout,'unclosed reservation')
        with check('a platform index compares at the tag level, not the child manifest'):
            url='http://'+stable.split('/')[0]+'/v2/'+P+'/manifests/'
            with urllib.request.urlopen(urllib.request.Request(url+'two',headers={'Accept':'application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json'})) as r:
                child=r.read()
                desc=dict(mediaType=r.headers['Content-Type'],size=len(child),digest=r.headers['Docker-Content-Digest'],platform={'os':'linux','architecture':'amd64'})
            media='application/vnd.oci.image.index.v1+json'
            index=json.dumps(dict(schemaVersion=2,mediaType=media,manifests=[desc])).encode()
            with urllib.request.urlopen(urllib.request.Request(url+'stable',data=index,method='PUT',headers={'Content-Type':media})) as r:
                digest=r.headers['Docker-Content-Digest']
            require(scan()[APP]['digest']==digest,'did not resolve index digest')
            c.cli('update','apply',P)
            docker('tag',stable,stable.rsplit(':',1)[0]+':index')
            checked=scan()[APP]
            require(checked['old']==digest and checked['state']=='current','incorrect index comparison')
            c.cli('update','rollback')
            require(current()==original,'wrong restored image after index')
        with check('a failed dependent alone rolls back the group'):
            version('disconnect')
            scan()
            p=c.cli('update','apply',P,code=1)
            require(b'Rolled back' in p.stderr and current()==original,'dependent health ignored: '+p.stderr.decode())
            network()
        with check('SIGKILL during health wait; resolve repairs tag, closes claim, never restarts'):
            slow=version('slow')
            scan()
            ident=interrupt(slow)
            for _ in range(100):
                if current()==slow+' healthy': break
                time.sleep(.15)
            require(current()==slow+' healthy','interrupted container not healthy')
            side=network()
            docker('tag',original.split()[0],stable)
            c.cli('update','apply',P,code=1)
            p=c.cli('update','resolve')
            require(b'Updated' in p.stdout and not book()['pending'],'resolution missing')
            require(not c.cli('history-pending').stdout,'interrupted claim still blocks future jobs')
            require(docker('image','inspect','-f','{{.Id}}',stable)==slow,'image tag not repaired')
            require(network()==side and docker('inspect','-f','{{.Id}}',APP)==ident,'resolve restarted containers')
            c.cli('update','resolve',code=1)
        with check('backup rotation respects images in use, exact ownership and newest rollback'):
            repo=stable.rsplit(':',1)[0]
            sentinel=repo+':hemodock-previous-'+'a'*64
            docker('tag',slow,sentinel)
            def tags(): return docker('images','--format','{{.Repository}}:{{.Tag}}',repo).splitlines()
            def backups(): return {x['id']:x['tag'] for x in book()['backups']}
            first=backups()[original.split()[0]]
            three=version('three')
            scan(); c.cli('update','apply',P)
            require(current()==three+' healthy','next update failed')
            second=backups()[slow]
            require(first in tags() and second in tags(),'removed image in use or current backup')
            version('four')
            scan(); c.cli('update','apply',P)
            require(first in tags() and second not in tags() and sentinel in tags(),'wrong tags retired')
            require(backups()[three] in tags(),'no latest rollback tag')
            c.cli('update','rollback')
            require(current()==three+' healthy','latest rollback failed')
            network()
        with check('interrupted rollback repairs the old tag without another restart'):
            slow=version('slowold')
            scan(); c.cli('update','apply',P)
            five=version('five')
            scan(); c.cli('update','apply',P)
            ident=interrupt(slow,'rollback')
            for _ in range(100):
                if current()==slow+' healthy': break
                time.sleep(.15)
            side=network()
            docker('tag',five,stable)
            p=c.cli('update','resolve')
            require(b'Still on the old image' in p.stdout,'wrong old-image outcome')
            require(docker('image','inspect','-f','{{.Id}}',stable)==slow,'old image tag not restored')
            require(docker('inspect','-f','{{.Id}}',APP)==ident and network()==side,'resolve restarted group')
            require(not c.cli('history-pending').stdout,'interrupted rollback claim still pending')
        with check('ACT resolve job records needs attention without restarting'):
            slow=version('slow2')
            scan()
            ident=interrupt(slow)
            with c.server('--allow-actions'):
                job=finish(post('resolve',{}))
                require('Needs attention' in job['output'] or 'Updated' in job['output'],'missing resolution')
                post('resolve',{},409)
            require(not book()['pending'] and book()['history'][-1]['observed'].startswith(slow),'no observed image')
            require(docker('inspect','-f','{{.Id}}',APP)==ident,'resolve restarted container')
        with check('policy CLI and check worker fail closed on a missing socket'):
            c.cli('update','policy',P,'off')
            real = c.sock
            try:
                c.sock=c.root/'missing.sock'
                with c.server('--allow-actions'):
                    post('check',{})
                    for _ in range(100):
                        report=c.api('updates')
                        if not report['busy']: break
                        time.sleep(.1)
                    require(report['error'] and not report['busy'],'failed task not reported')
                    require(report['book']['rows'],'failed task cleared previous observations')
            finally: c.sock=real
        with check('invalid settings fail closed'):
            f=c.state/'conf'/'updates.json'
            f.write_text('{')
            c.cli('update','policy',P,'notify',code=1)
            require(f.read_text()=='{','damaged settings overwritten')


c.main(test)
