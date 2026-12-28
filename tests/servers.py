"""Real local OpenSSH, disposable Docker target, private credentials and state."""
import contextlib, concurrent.futures, json, os, pwd, secrets, signal, socket, subprocess, sys, time, threading
from hostile import Fake, Engine
from pathlib import Path
import common as c
from common import require, check


def wait(fn, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = fn()
        if value:
            return value
        time.sleep(.12)
    raise AssertionError('timeout waiting for ' + fn.__name__)


def generate(path):
    subprocess.run(['ssh-keygen','-q','-t','ed25519','-N','','-f',path], check=True)
    return subprocess.check_output(['ssh-keygen','-lf',str(path)+'.pub'], text=True).split()[1]


@contextlib.contextmanager
def sshd(folder, port, hostkey):
    conf = folder/'sshd_config'
    conf.write_text(f'''ListenAddress 127.0.0.1
Port {port}
HostKey {folder/hostkey}
AuthorizedKeysFile {folder/'client.pub'}
PidFile {folder/'sshd.pid'}
UsePAM no
StrictModes no
PasswordAuthentication no
KbdInteractiveAuthentication no
AllowTcpForwarding local
AllowStreamLocalForwarding yes
AllowAgentForwarding no
MaxSessions 0
''')
    p = subprocess.Popen(['/usr/bin/sshd','-D','-e','-f',conf], start_new_session=True, stderr=subprocess.DEVNULL)
    try:
        def ready():
            require(p.poll() is None,'private sshd stopped')
            with socket.socket() as sock:
                return not sock.connect_ex(('127.0.0.1',port))
        wait(ready)
        yield
    finally:
        if p.poll() is None:
            p.terminate()
        p.wait(timeout=5)


def fixture(folder):
    generate(folder/'client')
    digest = generate(folder/'host')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port = sock.getsockname()[1]
    return dict(name='lab',user=pwd.getpwuid(os.getuid()).pw_name,host='127.0.0.1',port=port,
                key=str(folder/'client'),socket='/var/run/docker.sock',enabled=True,pin='',fingerprint=digest)


def post(action, data, status=200):
    return c.api('servers/'+action,status,'POST',body=json.dumps(data).encode(),timeout=14)


def finish(job):
    def done():
        return next((j for j in c.api('jobs') if j['id']==job['id'] and j['state']!='running'),None)
    result = wait(done)
    require(result['state']=='ok','job failed: '+result['action'])


@contextlib.contextmanager
def local_engine():
    # Keep the local baseline deterministic even under concurrent Docker builds.
    # The remote still uses real Docker over SSH; local fallback cannot pass the test.
    previous = c.sock
    c.sock = c.root/'empty.sock'
    with Fake(str(c.sock),Engine) as engine:
        engine.rows, engine.seen = [], []
        worker = threading.Thread(target=engine.serve_forever,daemon=True)
        worker.start()
        try:
            yield
        finally:
            engine.shutdown(); worker.join()
            c.sock = previous


class SlowEngine(Engine):
    def handle(self):
        self.server.started.set()
        time.sleep(2)
        try:
            method,path,_ = self.rfile.readline().decode().split()
            while self.rfile.readline() not in (b'', b'\r\n'):
                pass
            self.server.seen.append((method,path))
            data = {'/containers/json?all=1':self.server.rows,'/version':{'Version':'slow'},
                    '/images/sha256:'+'a'*64+'/history':[], '/images/json':[], '/volumes':{'Volumes':[]}, '/networks':[]}.get(path)
            if path.endswith('/json') and path.startswith('/containers/'):
                data = dict(Id='a'*64,Name='/first',Image='test',Config=dict(Image='test',Tty=True),
                            HostConfig={'RestartPolicy':{'Name':'no'}},RestartCount=0,
                            State=dict(Status='running',StartedAt='',FinishedAt='',ExitCode=0),Mounts=[],NetworkSettings={'Networks':{}})
            status = 204 if method=='POST' else 200
            raw = b'' if method=='POST' else b'test\n' if '/logs?' in path else json.dumps(data).encode()
            self.wfile.write(f'HTTP/1.0 {status} Reply\r\nContent-Length: {len(raw)}\r\n\r\n'.encode()+raw)
        except (ValueError,OSError):
            pass


def slow_local():
    previous = c.sock
    c.sock = c.root/'slow.sock'
    with Fake(str(c.sock),SlowEngine) as engine:
        engine.seen,engine.started = [],threading.Event()
        engine.rows = [dict(Id=letter*64,Names=['/'+name],Image='fixture',ImageID='test',State='running',
                            Status='Up',Created=1) for letter,name in [('a','first'),('b','second')]]
        worker = threading.Thread(target=engine.serve_forever,daemon=True)
        worker.start()
        try:
            with c.server('--allow-actions','--allow-manage') as p, concurrent.futures.ThreadPoolExecutor(12) as pool:
                children = Path(f'/proc/{p.pid}/task/{p.pid}/children')
                def abandon(path,method):
                    s = c.connect()
                    s.sendall((f'{method} /api/{path} HTTP/1.1\r\nHost: {c.host}\r\nAuthorization: Bearer '+c.token+
                               '\r\nContent-Length: 0\r\nContent-Type: application/json\r\nX-Hemodock: 1\r\n\r\n').encode())
                    return s
                with contextlib.ExitStack() as group:
                    group.enter_context(abandon('containers/first/stop','POST'))
                    for _ in range(11): group.enter_context(abandon('overview','GET'))
                    wait(lambda:len(children.read_text().split())==12)
                    c.api('overview',429)
                wait(lambda:not children.read_text().strip(),1.5)
                require(not c.api('jobs'),'abandoned preflight started an action')
                engine.started.clear()
                overview = pool.submit(c.api,'overview')
                require(engine.started.wait(1),'no local request reached Engine')
                time.sleep(.05)
                def probe():
                    for url in ('/health','/api/jobs'):
                        start = time.monotonic(); c.request(url); times.append(time.monotonic()-start)
                        require(times[-1]<.2,'local read blocked '+url)
                times = []
                probe()
                stops = [pool.submit(c.api,'containers/'+n+'/stop',202,'POST',body=b'{}') for n in ('first','second')]
                reads = [pool.submit(c.request,'/api/'+url,timeout=12) for url in ('images','volumes','networks','metrics','containers/first','containers/first/logs')]
                search = pool.submit(c.api,'search',method='POST',body=b'{"scope":"containers","query":"first"}')
                time.sleep(.15)
                probe()
                c.api('containers/first/stop',409,'POST',body=b'{}')
                require(not overview.done() and all(not f.done() for f in stops),'reads did not overlap')
                jobs = [f.result() for f in stops]
                require(len({j['id'] for j in jobs})==2,'expected two accepted stops')
                probe()
                require(overview.result()['docker']=='slow' and search.result()==['first'],'wrong deferred data')
                for f in reads: f.result()
                reads = [pool.submit(c.request,'/api/'+url,timeout=12) for url in ('control/config/first',
                    'inventory/image/history?name=sha256:'+'a'*64,'inventory/volume/users?name=data')]
                time.sleep(.15)
                probe()
                require(all(not f.done() for f in reads),'management reads did not wait')
                for f in reads: f.result()
                for j in jobs: finish(j)
                require(len([x for x in engine.seen if x[0]=='POST'])==2,'duplicate action')
                print('peak /health and /api/jobs with 2s Engine ms',round(max(times)*1000,2))
        finally:
            engine.shutdown(); worker.join(); c.sock = previous


def test():
    with check('slow local reads and stop lookups, duplicate, disconnect, park limit'):
        slow_local()
    r = fixture(c.root)
    name = 'hemodock-e2e-servers-'+secrets.token_hex(5)
    args = ['server','add','lab',r['user'],r['host'],'--port',str(r['port']),'--key',r['key']]
    def docker(*args):
        return subprocess.check_output(['docker',*args],text=True,timeout=25).strip()
    def tunnel(p):
        for pid in Path(f'/proc/{p.pid}/task/{p.pid}/children').read_text().split():
            try:
                argv = Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')
                if b'-N' in argv and str(c.state/'run/lab.sock').encode()+b':/var/run/docker.sock' in argv:
                    return int(pid)
            except FileNotFoundError:
                pass
    with check('read-only and unauthenticated clients cannot configure SSH'), c.server():
        post('scan',r,403)
        post('add',r,403)
        c.api('servers',401,auth=False)
    with sshd(c.root,r['port'],'host'):
        with check('CLI requires the true fingerprint before writing'):
            require(r['fingerprint'].encode() in c.cli(*args,code=1).stderr,'missing fingerprint')
            c.cli(*args,'--fingerprint','SHA256:wrong',code=1)
            require(not (c.state/'conf/servers.json').exists(),'saved without consent')
        docker('create','--pull=never','--name',name,'--network','none','--stop-timeout','1',
               '--label','com.docker.compose.project='+name,'alpine:latest','sh','-c','echo hello; exec sleep 900')
        try:
            with local_engine(), c.server('--allow-actions','--allow-manage') as p:
                with check('bad names, options, traversal and forwarding injection'):
                    for k,v in [('name','../bad'),('host','-oProxyCommand=sh'),('user','bob\nfoo'),('socket','/a:b'),('key','/a/../key'),('port',0)]:
                        post('scan',{**r,k:v},400)
                    c.api('overview?server=missing',404)
                    post('add',{**r,'fingerprint':''},400)
                with check('scan, confirm and save through a recorded job'):
                    require(post('scan',r)==r['fingerprint'],'wrong SSH digest')
                    finish(post('add',r,202))
                    wait(lambda: c.api('servers'))
                    require(post('test',r),'test connection failed')
                def online():
                    card = c.api('servers?watch=1')[0]
                    return card if card['status']=='Connected' else None
                with check('cached lists and CLI temporary tunnels'):
                    card = wait(online)
                    require(card['docker'] and card['memory'] and card['cores'],'missing version or capacity')
                    for kind in ('ps','stacks','images','volumes','networks'):
                        cli = json.loads(c.cli('--server','lab',kind,'--json').stdout)
                        headers,body = c.request('/api/'+('containers' if kind=='ps' else kind)+'?server=lab')
                        require(headers['age'].isdigit() and isinstance(json.loads(body),list),'bad cached list')
                        if kind in ('ps','stacks'):
                            require(any(x['name']==name for x in cli) and name.encode() in body,'missing fixture')
                    require(c.api('overview?server=lab')['server']=='lab','wrong server')
                    require(name.encode() in c.request('/api/metrics?server=lab')[1],'remote metrics missing')
                    require(name in c.api('search?server=lab',method='POST',body=json.dumps(dict(scope='containers',query=name)).encode()),'remote search missing')
                with check('remote controls, inspect, logs, stack restrictions'):
                    c.api('stacks/'+name+'/deploy?server=lab',409,'POST',body=b'{}')
                    finish(c.api('containers/'+name+'/start?server=lab',202,'POST',body=b'{}'))
                    require(docker('inspect','-f','{{.State.Running}}',name)=='true','remote start failed')
                    require(c.api('containers/'+name+'?server=lab')['name']==name,'wrong detail')
                    require('hello' in str(c.api('containers/'+name+'/logs?server=lab')),'wrong logs')
                    require(b'hello' in c.cli('--server','lab','logs',name).stdout,'wrong CLI logs')
                    c.cli('--server','lab','stop',name)
                    require(docker('inspect','-f','{{.State.Running}}',name)=='false','remote stop failed')
                    finish(c.api('stacks/'+name+'/start?server=lab',202,'POST',body=b'{}'))
                    c.cli('--server','lab','stack','stop',name)
                    kinds = {(e['kind'],e['action']) for e in c.api('history') if e['target']==name}
                    require(kinds=={('remote-container','start'),('remote-container','stop'),('remote-stack','start'),('remote-stack','stop')},
                            'remote actions look local: '+str(sorted(kinds)))
                with check('tunnel death and recovery'):
                    pid = wait(lambda:tunnel(p))
                    os.kill(pid,signal.SIGKILL)
                    wait(lambda:tunnel(p) not in (None,pid))
                    wait(online)
                    c.api('containers/'+name+'?server=lab')
                with check('hung remote parks only its client and ends in 504'), socket.socket(socket.AF_UNIX) as hung:
                    path = str(c.root/'hung.sock')
                    hung.bind(path); hung.listen(); hung.settimeout(12)
                    finish(post('edit',{**r,'socket':path},202))
                    with hung.accept()[0], concurrent.futures.ThreadPoolExecutor() as pool:
                        parked = pool.submit(c.api,'containers/'+name+'/logs?server=lab',504,timeout=13)
                        with hung.accept()[0]:
                            times = []
                            for url in ['/health','/','/api/overview']*4:
                                start = time.monotonic(); c.request(url); times.append(time.monotonic()-start)
                            print('peak local response ms', round(max(times)*1000,2))
                            require(max(times)<.1 and not parked.done(),'main loop stalled')
                            parked.result()
        finally:
            docker('rm','-f',name)
    generate(c.root/'other')
    with check('changed host key is refused and explained'), sshd(c.root,r['port'],'other'), c.server():
        wait(lambda: 'key changed' in c.api('servers')[0]['status'])
        c.api('overview?server=lab',503)
        require(b'key changed' in c.cli('server','test','lab',code=1).stderr,'missing host key warning')
    with check('CLI remove, add, list and remove'):
        c.cli('server','remove','lab')
        with sshd(c.root,r['port'],'host'):
            c.cli(*args,'--fingerprint',r['fingerprint'])
            require(b'lab' in c.cli('server','list').stdout,'missing CLI server')
            c.cli('server','test','lab')
        c.cli('server','remove','lab')
        require(not json.loads(c.cli('server','list','--json').stdout),'remove did not persist')


if __name__=='__main__':
    if sys.argv[1]=='fixture':
        root = Path(sys.argv[2]); r = fixture(root)
        with sshd(root,r['port'],'host'):
            print(json.dumps(r),flush=True)
            sys.stdin.readline()
    else:
        c.main(test)
