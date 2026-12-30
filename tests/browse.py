"""Disposable Docker objects only. Unrelated server inventory uses a private socket."""
import base64, contextlib, hashlib, http.client, io, json, os, secrets, shutil, socket, subprocess, tarfile, threading, time
from pathlib import Path
from urllib.parse import urlencode
from unittest.mock import patch
import common as c
from common import check, require
from hostile import Engine, Fake
import transfer

prefix='hemodock-e2e-browse-'+secrets.token_hex(6)
vol=prefix+'-data'
app=prefix+'-app'
target='volume:'+vol
image='hemodock-helper:1'
seed_image='python:3.13-slim'  # Fixture authoring only, never sent to HemoDock.
opts=('--allow-actions','--allow-manage')
docker_path=shutil.which('docker')
fixture_socket=os.environ.get('BROWSE_TEST_SOCKET','')
fixture_host='unix://'+fixture_socket

def docker(*args,stdin=None):
    require(fixture_socket.startswith('/') and Path(fixture_socket).is_socket(),
            'BROWSE_TEST_SOCKET must name the disposable Engine socket')
    return subprocess.run([docker_path,'--host',fixture_host,*args],input=stdin,capture_output=True,check=True,timeout=90).stdout

def ident(path):return base64.b64encode(os.fsencode(path)).decode()
def query(path,source=target,**extra):return '?'+urlencode(dict(target=source,id=ident(path),**extra))
def read(op,path='/',status=200,source=target,**extra):
    return c.api('browse/'+op+query(path,source,**extra),status,timeout=22)

def cmd(*args,stdin=None,ok=True):
    p=subprocess.run(c.command('browse',*args),input=stdin,capture_output=True,timeout=55)
    if bool(p.returncode)==ok:raise AssertionError('command '+args[0]+' status '+str(p.returncode)+' '+p.stderr.decode(errors='replace')[:150])
    return p.stdout

def change(op,path,**extra):
    body=dict(target=target,path=ident(path),**extra)
    j=c.api('browse/'+op,202,'POST',body=json.dumps(body).encode())
    for _ in range(250):
        time.sleep(.12)
        job=next(x for x in c.api('jobs') if x['id']==j['id'])
        if job['state']!='running':return job['state']=='ok'
    raise AssertionError('job timeout')

def send(path,data,status=200,**extra):
    conn=http.client.HTTPConnection(c.host,timeout=60)
    conn.request('POST','/api/transfer/browse'+query(path,**extra),data,{'Authorization':'Bearer '+c.token,'X-Hemodock':'1','Content-Type':'application/octet-stream'})
    r=conn.getresponse();msg=r.read();conn.close()
    require(r.status==status,'HTTP '+str(r.status)+' '+str(msg[:150]));transfer.settled()
    return json.loads(msg)

@contextlib.contextmanager
def download(path,source=target):
    conn=http.client.HTTPConnection(c.host,timeout=60)
    try:
        conn.request('GET','/api/transfer/browse'+query(path,source),headers={'Authorization':'Bearer '+c.token})
        r=conn.getresponse();require(r.status==200,'download status '+str(r.status));yield r
    finally:conn.close();time.sleep(.15)

def large(server):
    done=threading.Event();samples=[];errors=[]
    def probe():
        try:
            while not done.wait(.025):
                before=time.monotonic();c.request('/health',auth=False);dt=time.monotonic()-before
                rss=int(Path(f'/proc/{server.pid}/status').read_text().split('VmHWM:')[1].split()[0]);samples.append((dt,rss))
        except Exception as e:errors.append(type(e).__name__)
    thread=threading.Thread(target=probe);thread.start()
    try:
        block=os.urandom(1024*1024);digest=hashlib.sha256();conn=http.client.HTTPConnection(c.host,timeout=100)
        conn.putrequest('POST','/api/transfer/browse'+query('/large'))
        for k,v in [('Content-Length',300*len(block)),('Content-Type','application/octet-stream'),('Authorization','Bearer '+c.token),('X-Hemodock','1')]:conn.putheader(k,v)
        conn.endheaders()
        for _ in range(300):conn.send(block);digest.update(block)
        r=conn.getresponse();require(r.status==200,'upload '+str(r.status));r.read();conn.close();transfer.settled()
        got=hashlib.sha256()
        with download('/large') as stream:
            while chunk:=stream.read(262144):got.update(chunk)
        require(got.digest()==digest.digest(),'large file mismatch')
    finally:
        done.set();thread.join()
        if samples:print('300 MiB each way, %d probes, %.2f ms peak, %d KiB VmHWM'%(len(samples),1000*max(x for x,y in samples),max(y for x,y in samples)),flush=True)
    require(samples and not errors and max(x for x,y in samples)<.1 and max(y for x,y in samples)<65536,'health or RSS bound')

# The app polls the Engine even when no page is open. Keep that socket private;
# send only the browser's explicitly targeted CLI children to the fixture daemon.
@contextlib.contextmanager
def isolated():
    c.sock=c.root/'inventory.sock';hook=c.root/'docker'
    # Both one-shot helpers and the persistent lease must use the inspected ID.
    helper_id=docker('image','inspect','--format','{{.Id}}',image).decode().strip()
    hook.write_text('''#!/bin/sh
case "$1" in
  ps) case "$*" in *label=io.hemodock.browse=*|*volume=hemodock-e2e-browse-*) ;; *) exit 42;; esac;;
  run)
    case " $* " in *" --pull=never "*) ;; *) exit 42;; esac
    case " $* " in
      *" --entrypoint=/bin/sleep $BROWSE_HELPER_ID 180 "*|*" --workdir=/data --entrypoint=/usr/local/bin/hd-browse $BROWSE_HELPER_ID ") ;;
      *) exit 42;;
    esac;;
  exec) case " $* " in *" -i --workdir=/data "*" /usr/local/bin/hd-browse ") ;; *) exit 42;; esac;;
  rm|cp|image|volume|container) ;;
  *) exit 42;;
esac
if [ "$1" = image ] && [ -e "$BROWSE_MISSING" ]; then exit 1; fi
export DOCKER_HOST="$BROWSE_FIXTURE_HOST"
exec "${BROWSE_DOCKER}" "$@"
''');hook.chmod(0o700)
    with patch.dict(os.environ,PATH=str(c.root)+':'+os.environ['PATH'],BROWSE_MISSING=str(c.root/'missing'),BROWSE_DOCKER=docker_path,
                    BROWSE_HELPER_ID=helper_id,BROWSE_FIXTURE_HOST=fixture_host),Fake(str(c.sock),Engine) as engine:
        engine.rows=[dict(Id='ab'*32,Names=['/'+app],Image='alpine:latest',ImageID='sha256:'+'ab'*32,State='running',Status='Up',Created=1,Ports=None,Mounts=None,NetworkSettings={'Networks':None},Labels={})];engine.seen=[];thread=threading.Thread(target=engine.serve_forever,daemon=True);thread.start()
        try:yield
        finally:engine.shutdown();thread.join()

names=[b'\xff',b'--help',b'quote"\'',b'new\nline',b'control\x01',b'<img onerror=alert(1)>']

def crash():
    c.port=c.free_port();c.host='127.0.0.1:'+str(c.port)
    p=subprocess.Popen(c.command('serve','--token-file',c.key,'--port',str(c.port),*opts),stderr=subprocess.DEVNULL)
    def helpers():
        owner=hashlib.sha256(os.fsencode(c.state)).hexdigest()
        return docker('ps','-aq','--filter','label=io.hemodock.browse='+owner)
    try:
        for _ in range(150):
            try:c.connect().close();break
            except OSError:time.sleep(.04)
        read('ls');require(helpers(),'no helper to test');p.kill();p.wait()
    finally:
        if p.poll() is None:p.kill();p.wait()
    with c.server(*opts):
        for _ in range(50):
            if not helpers():return
            time.sleep(.25)
        raise AssertionError('helper survived restart')

def scratch_container():
    name=prefix+'-bare';tag=name+':fixture'
    tar=io.BytesIO()
    with tarfile.open(fileobj=tar,mode='w') as f:
        data=b'no shell here';entry=tarfile.TarInfo('sample');entry.size=len(data);f.addfile(entry,io.BytesIO(data))
    docker('import','-',tag,stdin=tar.getvalue())
    try:
        docker('create','--pull=never','--name',name,'--network=none',tag,'/missing')
        try:require(cmd('cat','container:'+name,'/sample')==data,'shell-free read')
        finally:docker('rm',name)
    finally:docker('image','rm',tag)

# A real extended ACL with a named user. The capability xattr grants no bits.
protected_seed="""
import struct
os.mkdir('protected');os.chdir('protected');os.mkdir('default')
for name in ['uid','gid','cap','acl','default/plain']:
    with open(name,'wb') as f:f.write(b'unchanged')
os.chmod('uid',0o4640);os.chmod('gid',0o2640)
os.setxattr('cap','security.capability',struct.pack('<IIIII',0x02000000,0,0,0,0))
acl=struct.pack('<I',2)+b''.join(struct.pack('<HHI',tag,bits,uid) for tag,bits,uid in
    [(1,6,0xffffffff),(2,4,1234),(4,0,0xffffffff),(16,4,0xffffffff),(32,0,0xffffffff)])
os.setxattr('acl','system.posix_acl_access',acl)
os.setxattr('default','system.posix_acl_default',acl)
assert 'security.capability' in os.listxattr('cap')
assert 'system.posix_acl_access' in os.listxattr('acl')
assert 'system.posix_acl_access' not in os.listxattr('default/plain')
"""

def protected():
    for name in ['uid','gid','cap','acl','default/plain']:
        path='/protected/'+name
        row=read('cat',path)
        reason='access controls' if name in ('acl','default/plain') else 'setuid'
        error=send(path,b'must not replace',409,version=row['version'])
        require(reason in error['error'],'wrong refusal for '+name)
        require(read('cat',path)==row and row['text']=='unchanged','original changed: '+name)
    require('access controls' in send('/protected/default/new',b'new',409)['error'],'inherited ACL')
    require(read('ls','/protected/default')['total']==1,'unexpected publication')
    require(read('ls','/protected')['total']==5,'leftover temporary')

def passkey_files():
    import passkey as pk
    saved=c.sock
    pk.fixture();c.sock=saved
    def request(path,expected,body=None,local=False,cookie=''):
        address,port,source=('127.0.0.2',pk.port,'127.0.4.1') if local else ('127.0.0.1',pk.proxy,'127.0.0.1')
        conn=http.client.HTTPConnection(address,port,timeout=30,source_address=(source,0))
        headers={'Host':pk.lan if local else pk.host,'Cookie':cookie}
        if body is not None:
            binary=isinstance(body,bytes)
            headers.update({'Origin':'http://'+pk.lan if local else pk.origin,'X-Hemodock':'1',
                            'Content-Type':'application/octet-stream' if binary else 'application/json'})
            if not binary:body=json.dumps(body)
        try:
            conn.request('POST' if body is not None else 'GET',path,body,headers)
            res=conn.getresponse();data=res.read()
            require(res.status==expected,f'{path.split("?")[0]} expected {expected}, got {res.status}')
            return data
        finally:conn.close()
    with patch.object(c,'state',c.root/'passkey-state'),pk.server():
        folder='/passkey';file=folder+'/test';payload=b'private\0\xff'
        mkdir='/api/browse/mkdir';form=dict(target=target,path=ident(folder))
        ls='/api/browse/ls'+query('/');cat='/api/browse/cat'+query(file)
        transfer_url='/api/transfer/browse'+query(file)
        key=pk.Key();pk.finish(key.proof('setup',pk.begin('setup',pk.ticket())))
        cookie=pk.finish(key.proof('login',pk.begin('login'),1))
        for route,body in [(ls,None),(cat,None),(mkdir,form),(transfer_url,None),(transfer_url,payload)]:
            request(route,403,body,local=True)
            request(route,403,body,local=True,cookie=cookie)
            request(route,401,body)
        job=json.loads(request(mkdir,202,form,cookie=cookie))
        for _ in range(200):
            jobs=json.loads(request('/api/jobs',200,cookie=cookie))
            state=next(j['state'] for j in jobs if j['id']==job['id'])
            if state!='running':break
            time.sleep(.1)
        require(state=='ok','passkey mkdir')
        require(any(row['name']=='passkey' for row in json.loads(request(ls,200,cookie=cookie))['entries']),'passkey listing')
        request(transfer_url,200,payload,cookie=cookie)
        pk.wait_upload(cookie)
        require(request(transfer_url,200,cookie=cookie)==payload,'passkey binary round trip')
        require(json.loads(request('/api/browse/cat'+query('/--help'),200,cookie=cookie))['text']=='private','passkey text read')

def exercise():
    with check('MANAGE and stack scope before Docker'),c.server('--allow-actions'):
        read('ls',status=403);c.request('/api/transfer/browse'+query('/a'),403)
    with c.server(*opts) as server:
        with check('restricted manager and viewer'):
            command=c.command
            with patch.object(c,'command',lambda *args:command(*args,'test')):
                limited=transfer.manager('scoped')
            for auth,code in [(limited,404),(transfer.manager('reader','viewer'),403)]:
                for route in ['browse/ls','transfer/browse']:c.request('/api/'+route+query('/a'),code,auth=False,extra=auth)
        with check('cold and warm listings; hostile names and links'):
            for label in ['cold','warm']:
                start=time.monotonic();rows=read('ls');print(label,'%.2f ms'%((time.monotonic()-start)*1000),flush=True)
            require(rows.get('in_use') and rows.get('writable'),'running volume warning')
            items={base64.b64decode(x['id']):x for x in rows['entries']}
            require(all(k in items for k in names),'lost names')
            require(items[b'link']['link']=='/etc/passwd' and items[b'up']['link']=='../../','links')
            for path in ['/pipe','/link','/up/etc/passwd']:read('cat',path,409)
            with download(b'/\xff') as stream:require(stream.read()==b'private','invalid byte download')
            require(change('rm',b'/\xff',version=items[b'\xff']['version']),'delete by id')
        with check('20,000 entries, first and last pages'):
            start=time.monotonic();data=read('ls','/many');elapsed=time.monotonic()-start;print('20k listing %.2f ms'%(elapsed*1000),flush=True)
            require(data['total']==20000 and len(data['entries'])==100 and read('ls','/many',page=199)['entries'][-1]['name']=='19999' and elapsed<5,'pagination or time %.2f'%elapsed)
        with check('upload, compare version, rename, recursive confirmation, tar'):
            require(change('mkdir','/new'),'mkdir')
            require(change('put','/new/empty'),'empty upload')
            empty=read('cat','/new/empty');require(empty['text']=='','empty read')
            require(change('rm','/new/empty',version=empty['version']),'remove empty file')
            send('/new/item',b'private')
            old=read('cat','/new/item');require(old['text']=='private','cat')
            send('/new/item',b'updated',version=old['version']);send('/new/item',b'stale',409,version=old['version'])
            current=read('cat','/new/item');require(current['text']=='updated','stale save')
            require(change('mv','/new/item',dest=ident('/new/moved'),version=current['version']),'rename')
            with download('/new') as stream:
                with tarfile.open(fileobj=io.BytesIO(stream.read()),mode='r:gz') as tar:require(tar.extractfile('moved').read()==b'updated','tar')
            count=read('count','/new');require(count['count']==1,'count')
            require(not change('rm','/new',version=count['version']),'missing confirmation')
            require(change('rm','/new',version=count['version'],confirm='delete'),'delete confirmed')
            require(b'private' not in c.cli('history','--json').stdout,'history leaked')
        with check('owner, mode, extended attributes and text size limit'):
            row=read('cat','/owner/state.db')
            send('/owner/state.db',b'x'*1048576,version=row['version'])
            require(len(read('cat','/owner/state.db')['text'])==1048576,'1 MiB edit')
            send('/owner/over',b'x'*1048577);read('cat','/owner/over',409)
            rows={x['name']:x for x in read('ls','/owner')['entries']}
            require(rows['over']['owner']=='1234:1235','parent owner')
            require(rows['state.db']['owner']=='1236:1237' and rows['state.db']['mode']=='0604','old owner or mode')
            docker('run','--rm','--name',prefix+'-metadata','--pull=never','--network=none','-v',vol+':/data:ro',seed_image,'python','-c',"import os;assert os.getxattr('/data/owner/state.db','user.fixture')==b'test'")
        with check('read-only running container over Engine archive'):
            source='container:'+app
            require(read('cat','/etc/alpine-release',source=source)['text'].strip(),'read only')
            require(read('ls','/etc',source=source)['total']>1,'archive list')
        with check('missing image names required local tag'):
            marker=c.root/'missing';marker.touch()
            try:require(image in read('cat','/etc/alpine-release',status=409,source='container:'+app)['error'],'image advice')
            finally:marker.unlink()
        with check('aborted request and swapped link leave no file'):
            with c.connect() as sock:
                url='/api/transfer/browse'+query('/partial')
                sock.sendall((f'POST {url} HTTP/1.1\r\nHost: {c.host}\r\nAuthorization: Bearer {c.token}\r\nX-Hemodock: 1\r\nContent-Type: application/octet-stream\r\nContent-Length: 100000\r\n\r\n').encode()+b'bad')
                sock.shutdown(socket.SHUT_WR);transfer.response(sock,400).read()
            transfer.settled();require(not any(x['name']=='partial' for x in read('ls')['entries']),'partial published')
            require(change('mkdir','/swap'),'mkdir swap')
            conn=http.client.HTTPConnection(c.host,timeout=60);conn.putrequest('POST','/api/transfer/browse'+query('/swap/value'))
            for k,v in [('Content-Length',4),('Content-Type','application/octet-stream'),('Authorization','Bearer '+c.token),('X-Hemodock','1')]:conn.putheader(k,v)
            conn.endheaders();conn.send(b'ab')
            docker('run','--rm','--name',prefix+'-swap','--pull=never','--network=none','-v',vol+':/data','alpine:latest','sh','-ec','mv /data/swap /data/old; ln -s ../../ /data/swap')
            conn.send(b'cd');resp=conn.getresponse();require(resp.status==409,'swapped link followed');resp.read();conn.close();transfer.settled()
        with check('privileged files, explicit ACL and inherited default ACL stay untouched'):protected()
        with check('large binary streaming'):large(server)
    with check('LAN denied; passkey session lists, reads, changes, uploads and downloads'):passkey_files()
    with check('server death and restart release the helper'):crash()
    with check('scratch filesystem, no shell or executable'):scratch_container()
    with check('container writes limited to whole writable volume mounts'):
        source='container:'+app
        cmd('put',source,'/data/readonly',stdin=b'deny',ok=False)
        name=prefix+'-rw'
        docker('create','--name',name,'--pull=never','--network=none','-v',vol+':/store','alpine:latest','true')
        try:
            source='container:'+name
            cmd('put',source,'/store/mapped',stdin=b'from container')
            require(cmd('cat',target,'/mapped')==b'from container','wrong volume')
            require(json.loads(cmd('ls',source,'/store'))['writable'],'missing write controls')
            cmd('rm',source,'/store',ok=False);cmd('rm',source,'/store/mapped')
        finally:docker('rm',name)
    with check('stopped container and CLI round trip'):
        docker('stop','-t','1',app)
        require(cmd('cat','container:'+app,'/etc/alpine-release').strip(),'stopped read')
        cmd('put',target,'/cli',stdin=b'cli data');require(cmd('get',target,'/cli')==b'cli data','CLI bytes')
        cmd('rm',target,'/cli');cmd('rm',target,'/',ok=False)

def test():
    docker('image','inspect',image);docker('image','inspect','alpine:latest');docker('image','inspect',seed_image)
    docker('volume','create',vol)
    try:
        script="import os;os.chdir('/data');os.mkdir('many');os.mkfifo('pipe');os.symlink('/etc/passwd','link');os.symlink('../../','up');"+\
            "[open(n,'wb').write(b'private') for n in "+repr(names)+"];[open('many/%05d'%i,'wb').close() for i in range(20000)]"
        script+=";os.mkdir('owner');os.chown('owner',1234,1235);open('owner/state.db','wb').write(b'old');os.chown('owner/state.db',1236,1237);os.chmod('owner/state.db',0o604);os.setxattr('owner/state.db',b'user.fixture',b'test')"
        script+='\n'+protected_seed
        docker('run','--rm','--pull=never','--name',prefix+'-seed','--network=none','-v',vol+':/data',seed_image,'python','-c',script)
        docker('run','-d','--pull=never','--name',app,'--read-only','--network=none','-v',vol+':/data:ro','alpine:latest','sleep','900')
        try:
            with isolated():
                if os.getenv('HD_BROWSE_PAGE'):
                    env=dict(os.environ,HD_BROWSE_VOLUME=vol,HD_BROWSE_APP=app,HD_BROWSE_SOCKET=str(c.sock))
                    subprocess.run(['node',Path(__file__).with_suffix('.cjs'),c.binary],env=env,check=True,timeout=130)
                else:exercise()
        finally:docker('rm','-f',app)
    finally:
        for i in range(30):
            try:docker('volume','rm',vol);break
            except subprocess.CalledProcessError:
                if i==29:raise
                time.sleep(.5)

if __name__=='__main__':c.main(test)
