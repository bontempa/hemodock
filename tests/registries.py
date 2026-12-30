"""Loopback only. Requires Docker, Compose, gcc -static and Python bcrypt."""
import base64, concurrent.futures, hashlib, http.client, io, json, os, secrets, socket, subprocess, tarfile, threading, time, urllib.request
from pathlib import Path
import bcrypt
import common as c
from common import api, check, require
from transfer import manager, settled
from registry_engine import filtered
import servers
import shutil, struct
from unittest.mock import patch

prefix='hemodock-e2e-registries-'
reg=prefix+'registry'
project=prefix+secrets.token_hex(4)
user='fixture'


def docker(*args, data=None, ok=True):
    p=subprocess.run(['docker',*args],capture_output=True,input=data,timeout=100)
    c.safe(p.stdout+p.stderr)
    require(not ok or p.returncode==0,'docker '+args[0]+' failed: '+p.stderr.decode()[-160:])
    return p.stdout.decode().strip()


def cli(*args,data='',code=0):
    p=subprocess.run(c.command(*args),input=data.encode(),capture_output=True,timeout=120,cwd=c.root)
    c.safe(p.stdout+p.stderr)
    require(p.returncode==code,' '.join(args[:2])+' exit '+str(p.returncode)+' '+p.stderr.decode()[:200])
    return (p.stdout+p.stderr).decode()


def job(path,expected='ok',**values):
    j=api(path,202,'POST',body=json.dumps(values).encode())
    for _ in range(500):
        final=next(x for x in api('jobs') if x['id']==j['id'])
        if final['state']!='running':
            require(final['state']==expected,path+': '+final['output'][:160]);return final
        time.sleep(.1)
    raise AssertionError('job timeout')


def archive(files):
    b=io.BytesIO()
    with tarfile.open(fileobj=b,mode='w') as t:
        for name,data in files.items():
            i=tarfile.TarInfo(name);i.size=len(data);i.mode=0o755
            t.addfile(i,io.BytesIO(data))
    return b.getvalue()


def registry_image():
    tar=os.getenv('HEMODOCK_REGISTRY_TAR')
    data=Path(tar).read_bytes() if tar else urllib.request.urlopen(
        'https://github.com/distribution/distribution/releases/download/v3.0.0/registry_3.0.0_linux_amd64.tar.gz',timeout=45).read()
    require(hashlib.sha256(data).hexdigest()=='61c9a2c0d5981a78482025b6b69728521fbc78506d68b223d4a2eb825de5ca3d','registry checksum')
    with tarfile.open(fileobj=io.BytesIO(data)) as t: exe=t.extractfile('registry').read()
    cfg=b'version: 0.1\nstorage:\n  filesystem:\n    rootdirectory: /data\nhttp:\n  addr: :5000\nauth:\n  htpasswd:\n    realm: fixture\n    path: /passwd\n'
    line=user.encode()+b':'+bcrypt.hashpw(c.marker.encode(),bcrypt.gensalt(rounds=5))+b'\n'
    return archive({'registry':exe,'config.yml':cfg,'passwd':line})


def receipt(status):
    settled()
    job=next(j for j in api('jobs') if j['kind'] in ('image-import','image-archive'))
    event=next(e for e in api('history') if e['source']=='web' and e['kind'] in ('image-import','image-archive'))
    kind,action=('image-archive','check') if status==409 else ('image-import','upload')
    ok=status in (200,409)
    for row in (job,event):
        require((row['kind'],row['action'],row['target'])==(kind,action,'archive'),'wrong transfer receipt')
    require(job['state']==('ok' if ok else 'failed') and event['ok']==ok,'wrong transfer outcome')
    output=job['output'].strip()
    if status==409:require(output=='Archive checked. No images imported.','unexpected check output')
    elif ok:require(not output,'raw import result in job')
    else:require('Transfer failed.' in output and len(output)<80,'unsafe failure output')


def post_file(path,status=200,replace=None):
    con=http.client.HTTPConnection(c.host,timeout=100)
    with path.open('rb') as f:
        con.request('POST','/api/transfer/image'+('?replace='+replace if replace else ''),f,
                    {'Authorization':'Bearer '+c.token,'X-Hemodock':'1','Content-Type':'application/octet-stream','Content-Length':str(path.stat().st_size)})
        reply=con.getresponse();raw=reply.read();c.safe(raw);con.close();receipt(status)
        require(reply.status==status,'image upload '+str(reply.status)+' '+raw[:180].decode())
        return json.loads(raw)


def export(ref,path):
    con=http.client.HTTPConnection(c.host,timeout=100)
    con.request('GET','/api/transfer/image?ref='+ref,headers={'Authorization':'Bearer '+c.token})
    reply=con.getresponse();require(reply.status==200 and reply.chunked,'not a chunked download')
    with path.open('wb') as f:
        while block:=reply.read(262144):f.write(block)
    con.close();time.sleep(.2)


def image_id(ref):return docker('image','inspect','-f','{{.Id}}',ref)


def transfers(server,ref,other,large):
    tar=c.root/'image.tar'
    with check('chunked save, remove, upload and verify identity'):
        original=image_id(ref);export(ref,tar);docker('image','rm',ref)
        report=post_file(tar);require(ref in report['created'] and image_id(ref)==original,'changed identity')
    with check('CLI multi-export, import and conflict refusal, explicit replacement'):
        both=c.root/'both.tar';cli('image','export',ref,other,str(both))
        docker('tag',other,ref);moved=image_id(ref)
        require('replace' in cli('image','import',str(both),code=1),'missing conflict')
        plan=post_file(tar,409)
        require(plan['moves']==[dict(tag=ref,old=moved,incoming=original)] and image_id(ref)==moved,'wrong review')
        # Invalid confirmation must be rejected before reading the archive.
        con=http.client.HTTPConnection(c.host,timeout=5)
        con.request('POST','/api/transfer/image?replace=yes',headers={
            'Authorization':'Bearer '+c.token,'X-Hemodock':'1','Content-Type':'application/octet-stream',
            'Content-Length':str(tar.stat().st_size)})
        require(con.getresponse().status==400,'blanket replacement allowed');con.close()
        token=plan['confirmation']
        require(post_file(both,409,token)['confirmation']!=token,'changed tag set accepted')
        padded=c.root/'padded.tar';padded.write_bytes(tar.read_bytes()+bytes(512))
        require(post_file(padded,409,token)['confirmation']!=token,'changed bytes accepted')
        require(image_id(ref)==moved,'different archive was loaded')
        docker('tag',project+':registry',ref);intervening=image_id(ref)
        revised=post_file(tar,409,token)
        require(revised['confirmation']!=token and revised['moves'][0]['old']==intervening and image_id(ref)==intervening,'stale approval applied')
        require(ref in post_file(tar,replace=revised['confirmation'])['moved'] and image_id(ref)==original,'move not reported')
        require(not post_file(tar,409,token)['moves'],'stale approval silently reused after conflict disappeared')
        docker('tag',other,ref);cli('image','import',str(both),'--replace')
        require(image_id(ref)==original,'CLI did not replace')
    with check('Docker load failure is not a check or an early import success'):
        shim=c.root/'docker';waiting=c.root/'loading';release=c.root/'release'
        shim.write_text(f"""#!/bin/sh
if [ "$1" = load ]; then
    touch '{waiting}'
    for i in $(seq 100); do [ -f '{release}' ] && break; sleep .1; done
    if [ -f '{c.root}/allow-load' ]; then exec /usr/bin/docker "$@"; fi
    echo private-load-diagnostic >&2
    exit 1
fi
exec /usr/bin/docker "$@"
""");shim.chmod(0o700)
        try:
            before=api('history')
            with concurrent.futures.ThreadPoolExecutor(1) as pool:
                pending=pool.submit(post_file,tar,503)
                try:
                    servers.wait(waiting.exists,8)
                    require(api('jobs')[0]['state']=='running' and not pending.done(),'finished before load returned')
                    require(api('history')==before,'premature history entry')
                finally:release.touch()
                require('could not load' in pending.result()['error'],'wrong Docker load failure')
            # Pause after reading the complete request, reset the client, then
            # allow Docker to load the unchanged tag. Delivery must still fail.
            waiting.unlink();release.unlink();(c.root/'allow-load').touch()
            con=http.client.HTTPConnection(c.host,timeout=15)
            try:
                con.request('POST','/api/transfer/image',tar.read_bytes(),{
                    'Authorization':'Bearer '+c.token,'X-Hemodock':'1','Content-Type':'application/octet-stream'})
                servers.wait(waiting.exists,8)
                con.sock.setsockopt(socket.SOL_SOCKET,socket.SO_LINGER,struct.pack('ii',1,0))
            finally:con.close();release.touch()
            receipt(503)
        finally:shim.unlink()
    with check('broken, truncated, misleading index, traversal and disconnected upload'):
        bad=c.root/'bad.tar';raw=tar.read_bytes()
        with tarfile.open(tar) as src:
            manifest=json.load(src.extractfile('index.json'))['manifests'][0]['digest'].split(':')[1]
            descriptor=src.extractfile('blobs/sha256/'+manifest).read()
        damaged=raw.replace(descriptor,descriptor.replace(b'schemaVersion',b'schemaVersiom',1),1)
        for data in [b'wrong',raw[:-1024],archive({'../outside':b'no'}),damaged,raw.replace(ref.encode(),(ref[:-1]+'z').encode(),1)]:
            bad.write_bytes(data);post_file(bad,400)
        with c.connect() as sock:
            sock.sendall(('POST /api/transfer/image HTTP/1.1\r\nHost: '+c.host+'\r\nAuthorization: Bearer '+c.token+'\r\nX-Hemodock: 1\r\nContent-Type: application/octet-stream\r\nContent-Length: 999999\r\n\r\npartial').encode())
        time.sleep(.2);settled();require(not list((c.state/'transfer').iterdir()),'temporary file survived')
    with check('300 MiB streamed each way, server peak below 64 MiB'):
        big=c.root/'big.tar'
        with tarfile.open(big,'w') as t, open('/dev/urandom','rb') as data:
            i=tarfile.TarInfo('random');i.size=300*1024*1024;t.addfile(i,data)
        ident=docker('import',str(big),large);big.unlink();export(large,big)
        require(big.stat().st_size>=300*1024*1024,'large archive too small')
        docker('image','rm',large);post_file(big);require(image_id(large)==ident,'large ID')
        peak=int(Path(f'/proc/{server.pid}/status').read_text().split('VmHWM:')[1].split()[0]);print('VmHWM KiB',peak,flush=True)
        require(peak<65536,'peak KiB '+str(peak));big.unlink()


def failed_download():
    # Never report a partial Docker stream as a successful empty tar.
    shim=c.root/'docker'
    shim.write_text('#!/bin/sh\nif [ "$1" = save ]; then printf partial; exit 1; fi\nexec /usr/bin/docker "$@"\n')
    shim.chmod(0o700)
    try:
        with c.server('--allow-actions','--allow-manage'):
            con=http.client.HTTPConnection(c.host,timeout=15)
            con.request('GET','/api/transfer/image?ref='+project,headers={'Authorization':'Bearer '+c.token})
            response=con.getresponse()
            require(response.status==200 and response.chunked,'expected start of archive')
            try:response.read()
            except http.client.IncompleteRead as e:require(e.partial==b'partial','second response appended')
            else:raise AssertionError('failed save had a chunk terminator')
            finally:con.close()
            c.request('/health')
    finally:shim.unlink()


def forwarded(ref,tag):
    # The local listener has a fake Engine: only the SSH tunnel can succeed.
    target=c.root/'remote.sock';r=servers.fixture(c.root);r['socket']=str(target)
    original=image_id(ref);docker('tag',ref,tag)
    with filtered(target,c.sock,project+'-absent',tag,[original]) as proxy, servers.sshd(c.root,r['port'],'host'):
        previous=c.port,c.host,c.state
        try:
            c.state=c.root/'forwarded';c.state.mkdir(mode=0o700)
            shutil.copytree(previous[2]/'docker',c.state/'docker')
            with servers.local_engine(), c.server('--allow-actions','--allow-manage'):
                servers.finish(servers.post('add',r,202))
                servers.wait(lambda: any(x['status']=='Connected' for x in api('servers?watch=1')),30)
                for action in ('push','pull'):
                    if action=='pull':docker('image','rm',tag)
                    j=job('inventory/image/'+action+'?server=lab',name=tag)
                    require(j['server']=='lab','job escaped forwarded socket')
                require(image_id(tag)==original,'remote pull changed the image')
                for path in ('/images/'+tag.rsplit(':',1)[0]+'/push','/images/create'):
                    require(('POST',path,200) in proxy.seen,'Docker did not receive forwarded '+path)
                require(not proxy.denied,'unexpected forwarded requests: '+str(proxy.denied))
                servers.finish(servers.post('remove',dict(name='lab'),202))
        finally:c.port,c.host,c.state=previous


def automatic(ref,other,name):
    # A new book has no observations. Only the real scheduler can discover and
    # select this replacement. Advance this fixture's wall clock past the jitter.
    old=image_id(ref);new=image_id(other)
    require(old!=new,'automatic fixture tags must differ')
    prior=c.state,c.sock,c.port,c.host
    target=c.root/'scheduled.sock';offset=c.root/'advance';adapter=c.root/'clock.so'
    subprocess.run(['cc','-shared','-fPIC','-xc','-','-o',adapter],check=True,input=b"""
#define _GNU_SOURCE
#include <time.h>
#include <stdlib.h>
#include <unistd.h>
#include <sys/syscall.h>
int clock_gettime(clockid_t id,struct timespec *ts){
    int rc=syscall(SYS_clock_gettime,id,ts);
    const char *path=getenv("TEST_ADVANCE");
    if(!rc && id==CLOCK_REALTIME && path && !access(path,F_OK))ts->tv_sec+=300;
    return rc;
}
""")
    docker('run','--pull=never','--name',name,'-d','--network','none','--stop-timeout','1',ref)
    try:
        c.state=c.root/'scheduled';c.state.mkdir(mode=0o700)
        shutil.copytree(prior[0]/'docker',c.state/'docker')
        with filtered(target,c.sock,name,ref,[old,new]) as proxy:
            c.sock=target
            cli('update','policy',name,'auto')
            with patch.dict(os.environ,LD_PRELOAD=str(adapter),TEST_ADVANCE=str(offset)), c.server('--allow-actions','--allow-manage'):
                require(not api('updates')['book']['rows'],'unexpected earlier observation')
                time.sleep(1);offset.touch()
                def finished():
                    return next((j for j in api('jobs') if j['action']=='automatic' and j['state']!='running'),None)
                try:
                    j=servers.wait(finished,65)
                    require(j['target']==name and j['source']=='schedule' and j['state']=='ok','automatic job: '+j['output'][:200])
                    require(('POST','/images/create',200) in proxy.seen,'no scheduled Docker pull')
                    require(docker('inspect','-f','{{.Image}} {{.State.Running}}',name)==new+' true','replacement not running')
                    require(any(e['source']=='schedule' and e['action']=='automatic' and e['ok'] for e in api('history')),'missing scheduled receipt')
                except AssertionError:
                    print('Automatic job blocked requests:',proxy.denied,'last calls:',proxy.seen[-6:])
                    print('Observed update states:',[(x['state'],x['reason']) for x in api('updates')['book']['rows']]);raise
    finally:
        c.state,c.sock,c.port,c.host=prior
        docker('tag',old,ref)
        for found in docker('ps','-a','--filter','name='+name,'--format','{{.Names}}').splitlines():
            if found==name or found.startswith((name+'-new-',name+'-old-')):docker('rm','-f',found,ok=False)


def test():
    source=c.root/'source';source.mkdir();os.environ['DOCKER_CONFIG']=str(source)
    os.environ['HEMODOCK_TEST_GIT_PROTOCOLS']='file'
    os.environ['PATH']=str(c.root)+':'+os.environ['PATH']
    with check('failed save breaks the download without a final chunk'):failed_download()
    helper=c.root/'docker-credential-fixture'
    helper.write_text('#!/bin/sh\nread key\necho "$1 $key" >> "'+str(c.root/'calls')+'"\nif [ "$1" = list ]; then echo "{}"; else echo "credentials not found in native keychain";exit 1;fi\n');helper.chmod(0o700)
    port=c.free_port();address=f'127.0.0.1:{port}';second=f'localhost:{port}'
    repo=address+'/'+project;ref=repo+':probe';other=repo+':other';large=repo+':large';registry=project+':registry'
    app=project+'-app';git=project+'-git';solo=project+'-solo'
    require(not docker('ps','-aq','--filter','name=^/'+reg+'$') and not docker('images','-q',repo) and not docker('images','-q',registry),'fixture collision')
    settings={'credsStore':'fixture','credHelpers':{address:'fixture','elsewhere.invalid':'fixture'},'auths':{address:{'extra':42},'elsewhere.invalid':{}},'other':[1,2]}
    src=source/'config.json';src.write_text(json.dumps(settings))
    tiny=c.root/'tiny';subprocess.run(['gcc','-Os','-static','-s','-xc','-','-o',tiny],check=True,input=b'#include <unistd.h>\nint main(void){for(;;)pause();}')
    def version(tag,v):return docker('import','--change','CMD ["/tiny"]','-',tag,data=archive({'tiny':tiny.read_bytes(),'version':v.encode()}))
    def compose(name):return json.dumps({'services':{'app':dict(image=ref,container_name=name,network_mode='none',stop_grace_period='1s')}})
    config=c.state/'docker/config.json'
    done=threading.Event();leaked=[]
    def inspect_args():
        while not done.wait(.04):
            args=subprocess.check_output(['ps','-eo','args'])
            if c.marker.encode() in args or base64.b64encode((user+':'+c.marker).encode()) in args:leaked.append(True)
    thread=threading.Thread(target=inspect_args,daemon=True)
    made=False
    try:
        docker('import','-',registry,data=registry_image());docker('run','--name',reg,'--pull=never','-d','-p',f'127.0.0.1:{port}:5000',registry,'/registry','serve','/config.yml');made=True
        time.sleep(.7);thread.start()
        with c.server('--allow-actions','--allow-manage') as server:
            job('updates/schedule',hours=0,timeout=120)
            with check('wrong password, manager read only, unreachable requires separate permission'):
                limited=manager('limited');api('registries',auth=False,extra=limited)
                api('registries/add',403,'POST',False,b'{}',extra=limited)
                job('registries/add','failed',address=address,user=user,password='incorrect',anyway=True)
                require(not config.exists(),'saved rejected password')
                offline='127.0.0.1:'+str(c.free_port());cli('registry','add',offline,user,data=c.marker,code=1)
                job('registries/add',address=offline,user=user,password=c.marker,anyway=True)
                require(api('registries')[0]['result']=='unreachable','offline status')
                job('registries/remove',address=offline)
            with check('two concurrent addresses, private merge, test, expired password and replace'):
                with concurrent.futures.ThreadPoolExecutor(2) as pool:
                    list(pool.map(lambda host:cli('registry','add',host,user,data=c.marker+'\n'),[address,second]))
                rows=json.loads(cli('registry','list'));require({x['address'] for x in rows}=={address,second},'lost update')
                require(all(set(x)=={'address','user','password_set','result','tested'} for x in api('registries')),'unsafe projection')
                d=json.loads(config.read_bytes());require(not config.stat().st_mode&0o077 and d['other']==[1,2] and d['auths'][address]['extra']==42 and d['credHelpers']['elsewhere.invalid']=='fixture','config merge')
                job('registries/test',address=address)
                d['auths'][address]['auth']=base64.b64encode(b'fixture:expired').decode();config.write_text(json.dumps(d))
                cli('registry','test',address,code=1);require(any(x['result']=='rejected' for x in api('registries')),'expired accepted')
                job('registries/add',address=address,user=user,password=c.marker)
            with check('authenticated push and pull override global and per-address helpers'):
                version(ref,'first');job('inventory/image/push',name=ref);docker('image','rm',ref)
                job('inventory/image/pull',name=ref);version(other,'second')
                require(not (c.root/'calls').exists() or address not in (c.root/'calls').read_text(),'helper overrode login')
            with check('authenticated push and pull via loopback SSH to filtered Engine only'):
                forwarded(ref,repo+':forwarded')
            with check('private stack and Git deploy after forced registry pull'):
                stack=c.root/'compose.yaml';stack.write_text(compose(app))
                docker('compose','-p',project,'-f',str(stack),'up','-d','--pull','never');cli('stack','deploy',project)
                folder=c.root/'repo';folder.mkdir();(folder/'compose.yaml').write_text(compose(git))
                for args in [('init','-b','main'),('add','.'),('commit','-m','fixture')]:
                    subprocess.run(['git','-c','core.hooksPath=/dev/null','-c','user.name=Fixture','-c','user.email=test@example.invalid',*args],cwd=folder,check=True,capture_output=True)
                cli('git','add',git,folder.as_uri());cli('git','deploy',git)
                require(docker('inspect','-f','{{.State.Running}}',git)=='true','Git deploy')
            with check('check private update, apply to standalone container'):
                old=image_id(ref);docker('run','--pull=never','--name',solo,'-d','--network','none','--stop-timeout','1',ref)
                docker('tag',other,ref);cli('image','push',ref);docker('tag',old,ref)
                row,=json.loads(cli('update','check','--only',solo,'--json'));require(row['state']=='available',row['reason'])
                cli('update','apply',solo);require(docker('inspect','-f','{{.Image}}',solo)!=old,'update missed')
                docker('tag',old,ref)
            with check('scheduled private scan and automatic standalone replacement through filtered Engine'):
                automatic(ref,other,project+'-automatic')
            transfers(server,ref,other,large)
            with check('remove last, deny unsigned push and verify original configuration and redaction'):
                for host in [address,second]:cli('registry','remove',host)
                require(api('registries')==[] and json.loads(src.read_bytes())==settings,'original config changed')
                denial=job('inventory/image/push','failed',name=ref)
                require('sign in' in denial['output'].lower() or 'sign-in' in denial['output'].lower(),'missing sign-in advice')
                api('jobs');api('history');c.request('/');cli('history','--json');c.safe(docker('logs',reg).encode())
                require(not leaked,'password in arguments')
    finally:
        done.set()
        if thread.ident:thread.join()
        if made:docker('rm','-f',reg,ok=False)
        for n in [solo,git,app]:docker('rm','-f',n,ok=False)
        for tag in docker('images','--format','{{.Repository}}:{{.Tag}}',repo).splitlines():
            if tag.startswith(repo+':hemodock-previous-') or tag in [ref,other,large,repo+':forwarded']:docker('image','rm',tag,ok=False)
        docker('image','rm',registry,ok=False)


if __name__=='__main__':c.main(test)
