"""Stream the real binary against an isolated state; Docker is not needed."""
import hashlib, http.client, json, os, secrets, socket, subprocess, threading, time
from pathlib import Path
import common as c
from common import check, require

route = '/api/transfer/volume-backup?file='
opts = ('--allow-actions','--allow-manage')
name = 'large.tar.gz'
size = 300*1024*1024


def open_transfer(file=name, length=None, auth=None, extra=(), marker=True, upload=False):
    method = 'POST' if length is not None or upload else 'GET'
    lines = [f'{method} {route}{file} HTTP/1.1', 'Host: '+c.host]
    lines += ['Authorization: Bearer '+c.token] if auth is None else auth
    if length is not None: lines.append('Content-Length: '+str(length))
    if method=='POST':
        lines.append('Content-Type: application/octet-stream')
        if marker: lines.append('X-Hemodock: 1')
    lines.extend(extra)
    s = c.connect(12)
    s.sendall(('\r\n'.join(lines)+'\r\n\r\n').encode())
    return s


def response(s,status=200):
    r=http.client.HTTPResponse(s);r.begin()
    require(r.status==status,f'expected HTTP {status}, got {r.status}')
    return r


def settled():
    for _ in range(150):
        if not any(j['state']=='running' for j in c.api('jobs')):
            time.sleep(.05);return
        time.sleep(.04)
    raise AssertionError('upload not settled')


def manager(user,role='manager'):
    password=secrets.token_hex(18)
    p=subprocess.run(c.command('user','add',user,role),input=password.encode(),capture_output=True)
    require(not p.returncode,'user setup failed')
    _,ticket=c.request('/login',202,'POST',False,json.dumps(dict(name=user,password=password)).encode())
    for _ in range(150):
        time.sleep(.1)
        h,data=c.request('/login',(202,204),'POST',False,ticket)
        if not data:return ['Cookie: '+h['set-cookie'].split(';')[0]]
    raise AssertionError('sign-in timed out')


def large(server):
    done=threading.Event(); samples=[]; failures=[]
    def probe():
        try:
            while not done.is_set():
                start=time.monotonic();c.request('/health',auth=False);elapsed=time.monotonic()-start
                status=Path(f'/proc/{server.pid}/status').read_text()
                samples.append((elapsed,int(status.split('VmHWM:')[1].split()[0])))
                done.wait(.01)
        except Exception as e: failures.append(type(e).__name__)
    t=threading.Thread(target=probe);t.start()
    try:
        chunk=os.urandom(256*1024); digest=hashlib.sha256()
        with open_transfer(length=size,extra=['Expect: 100-continue']) as s:
            require(s.recv(1024).startswith(b'HTTP/1.1 100 Continue'),'no continue')
            for _ in range(size//len(chunk)):
                digest.update(chunk);s.sendall(chunk)
            response(s).read()
        settled()
        require((folder/name).stat().st_mode & 0o777 == 0o600,'archive not private')
        got=hashlib.sha256(); total=0
        with open_transfer() as s:
            r=response(s)
            require(r.length==size and r.getheader('Content-Disposition')=='attachment; filename="'+name+'"' and r.getheader('X-Content-Type-Options')=='nosniff','download headers')
            while chunk:=r.read(262144):
                got.update(chunk);total+=len(chunk)
        require(total==size and digest.digest()==got.digest(),'bytes changed')
    finally:
        done.set();t.join()
    require(len(samples)>2 and not failures,'health probes failed')
    ms=max(x for x,_ in samples)*1000;rss=max(y for _,y in samples)
    print(f'300 MiB each way, {len(samples)} health probes, peak {ms:.2f} ms, server VmHWM {rss} KiB')
    require(ms<100 and rss<65536,'memory or latency bound exceeded')


def test():
    global folder
    c.sock=c.root/'unused.sock';folder=c.state/'backups/volumes'; temp=c.state/'transfer'
    with check('permission and framing before body storage'),c.server():
        for auth,status in [([],401),(None,403)]:
            with open_transfer(length=size,auth=auth) as s: response(s,status).read()
        c.request(route+name,403,'POST',body=b'\xff'*8192,omit=['Content-Type'],extra=['Content-Type: application/octet-stream'])
        require(not temp.exists() and not folder.exists(),'created storage for refused request')
    with check('default two GiB limit, blocked viewer and foreign Host'),c.server(*opts):
        with open_transfer(length=2*1024**3+1) as s:response(s,413).read()
        with open_transfer(length=10,extra=['Host: other.invalid']) as s:response(s,403).read()
        viewer=manager('restricted','viewer')
        with open_transfer(length=size,auth=viewer) as s:response(s,403).read()
        require(not temp.exists() and not folder.exists(),'created storage for refused request')
    with c.server(*opts,'--upload-limit','301MiB') as server:
        with check('headers, names, ordinary limits and size refused before transfer'):
            for kwargs,status in [({'upload':True},400),({'length':0},400),({'length':size*2},413),
                                 ({'length':9,'marker':False},403),({'length':9,'extra':['Origin: null']},403),
                                 ({'length':9,'extra':['Content-Length: 9']},400),({'file':'a%22%0D%0AX.tar.gz'},400),
                                 ({'file':'a%22b.tar.gz'},400),({'file':'..%2Fsecret.tar.gz'},400)]:
                with open_transfer(**kwargs) as s: response(s,status).read()
            c.request('/api/transfer/other',413,'POST',omit=['Content-Length'],extra=['Content-Length: 1048577'])
            c.request('/api/job',413,'POST',auth=False,omit=['Content-Length'],extra=['Content-Length: 4097'])
            require(not temp.exists(),'premature storage')
        with check('large binary upload and download under load'): large(server)
        with check('disconnect, short, extra, duplicate and symlink never publish or replace'):
            time.sleep(.1)
            for sent,declared in [(12,24),(15,10)]:
                with open_transfer('bad.tar.gz',declared) as s:
                    s.sendall(b'x'*sent); s.shutdown(socket.SHUT_WR); response(s,400).read()
                settled()
            with open_transfer('bad.tar.gz',size) as s: s.sendall(b'x'*65536);time.sleep(.1)
            settled()
            require(not (folder/'bad.tar.gz').exists() and not list(temp.iterdir()),'partial file')
            with open_transfer(length=4) as s: s.sendall(b'evil');response(s,409).read()
            settled();require((folder/name).stat().st_size==size,'overwritten')
            link=folder/'link.tar.gz';link.symlink_to(c.key)
            with open_transfer(link.name) as s:response(s,404).read()
            link.unlink();time.sleep(.1)
        with check('two people at once, third refused; very slow reader and writer'):
            second,third=manager('second'),manager('third')
            with open_transfer('slow.tar.gz',4) as sender,open_transfer(auth=second) as reader:
                sender.sendall(b'a'); r=response(reader);r.read(1)
                with open_transfer() as s: response(s,429).read()
                with open_transfer('third.tar.gz',4,third) as s: response(s,429).read()
                for b in b'bcd':
                    time.sleep(2);c.request('/health',auth=False);r.read(1);sender.sendall(bytes([b]))
                response(sender).read();r.close()
            settled();require((folder/'slow.tar.gz').read_bytes()==b'abcd','slow upload failed')
        with check('idle timeout releases the slot but progress renews it'):
            # Two callers: no bytes on the first socket, one byte per 11 s on the second.
            expect=['Expect: 100-continue']
            with open_transfer('idle.tar.gz',9,extra=expect) as idle,open_transfer('steady.tar.gz',3,second,extra=expect) as steady:
                for client in [idle,steady]:
                    require(b'100 Continue' in client.recv(1024),'concurrent upload not admitted')
                for b in b'abc':
                    time.sleep(11);c.request('/health',auth=False);steady.sendall(bytes([b]))
                response(idle,400).read();response(steady).read()
            settled();require(not (folder/'idle.tar.gz').exists() and (folder/'steady.tar.gz').read_bytes()==b'abc','idle cleanup')
        with check('mid-download truncation breaks Content-Length'):
            time.sleep(.15)
            with open_transfer() as s:
                r=response(s);r.read(1)
                (folder/name).write_bytes(b'')
                while r.read(65536):pass
                require(r.length>0,'truncated response looked complete')
            (folder/name).unlink()
    with check('fake small filesystem keeps five percent free before continue'):
        shim=c.root/'space.so'
        subprocess.run(['cc','-x','c','-','-shared','-fPIC','-o',shim],check=True,input=b'''
#include <sys/statvfs.h>
int fstatvfs(int fd,struct statvfs *s) {
    *s=(struct statvfs){.f_frsize=4096,.f_blocks=1000,.f_bavail=51};return 0;
}''')
        from unittest.mock import patch
        with patch.dict(os.environ,LD_PRELOAD=str(shim)),c.server(*opts):
            with open_transfer(length=4097,extra=['Expect: 100-continue']) as s:response(s,507).read()
            settled();require(not (folder/name).exists(),'oversubscribed disk')
            with open_transfer('fits.tar.gz',4096) as s:s.sendall(bytes(4096));response(s).read()
            settled()
    with check('abrupt death removes unlinked partial only; startup preserves unrelated files'):
        sentinel=temp/'leave.part';sentinel.write_bytes(b'keep')
        c.port=c.free_port();c.host=f'127.0.0.1:{c.port}'
        p=subprocess.Popen(c.command('serve','--token-file',c.key,'--port',str(c.port),*opts),stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                try: c.connect().close();break
                except OSError:time.sleep(.04)
            with open_transfer(length=size,extra=['Expect: 100-continue']) as s:
                require(b'100 Continue' in s.recv(1024),'upload did not start')
                s.sendall(b'x'*65536);time.sleep(.1);p.kill();p.wait()
        finally:
            if p.poll() is None:p.kill();p.wait()
        with c.server(*opts):
            require(list(temp.iterdir())==[sentinel] and sentinel.read_bytes()==b'keep','unrelated file changed')
            require(not (folder/name).exists(),'partial published')
            c.request('/health')


if __name__=='__main__': c.main(test)
