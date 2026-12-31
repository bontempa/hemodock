"""python3 tests/hostile.py PATH_TO_BINARY — no Docker daemon needed."""
import json, os, socket, socketserver, struct, threading, time
from pathlib import Path
import common as c
from common import api, check, cli, listing, request, require

name = 'hemodock-e2e-probe'
cid = 'ab'*32
base = '/api/containers/'+name
post = 'POST'
actions = [f'/api/{kind}/{name}/{a}' for kind in ('containers','stacks')
           for a in ('start','stop','restart','deploy') if kind == 'stacks' or a != 'deploy']


def frame(text, stream=1):
    return struct.pack('>BxxxI', stream, len(text)) + text


class Engine(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            verb, path, version = self.rfile.readline().decode().split()
            while self.rfile.readline() not in (b'', b'\r\n'):
                pass
            f = self.server
            f.seen.append((verb,path,version))
            status, data = 200, f.rows
            if path == '/version':
                data = {'Version':'26.1.0'}
            elif path == '/containers/json?all=1':
                if f.mode == 'hang':
                    time.sleep(9)
                    return
                if f.mode == 'empty':
                    return
                if f.mode == '500':
                    status, data = 500, {'message':'fixture unavailable'}
            elif path == '/containers/'+cid+'/json':
                data = {'Id':cid,'Name':'/'+name,'Image':'sha256:'+cid,
                        'Config':{'Image':'fixture','Tty':f.tty,'Env':['PRIVATE='+c.marker], 'Cmd':['sleep','600']},
                        'HostConfig':{'RestartPolicy':{'Name':'no'}}, 'RestartCount':0,
                        'State':{'Status':'running','StartedAt':'','FinishedAt':'','ExitCode':0},
                        'Mounts':[], 'NetworkSettings':{'Networks':{}}}
            elif path.startswith('/containers/'+cid+'/logs?'):
                data = f.logs
            elif path == '/containers/'+cid+'/start' and verb == post:
                status, data = 304, b''
            elif path in ('/networks','/images/json','/volumes'):
                data = {'Volumes':None} if path == '/volumes' else (getattr(f,'images',[]) if path == '/images/json' else [])
            else:
                status, data = 404, {'message':'unexpected path'}
            if not isinstance(data,bytes):
                data = json.dumps(data).encode()
            self.wfile.write(f'HTTP/1.0 {status} Reply\r\nContent-Length: {len(data)}\r\nConnection: close\r\n\r\n'.encode()+data)
        except (ValueError, OSError):
            pass


class Fake(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    mode, tty, logs = '', False, b''


def login(secure=False):
    h,_ = request('/login',204,post,False,json.dumps({'token':c.token}).encode())
    cookie,*attrs = h['set-cookie'].split(';')
    flags = {x.strip().lower() for x in attrs}
    require({'httponly','samesite=strict','path=/','max-age=43200'} <= flags and
            ('secure' in flags) == secure, 'incorrect cookie attributes')
    require('=' in cookie and cookie.split('=',1)[1], 'empty session')
    return ['Cookie: '+cookie]


def icons():
    art = c.root/'art'
    art.mkdir()
    for path in (art/'missing',c.key):
        with check('icons reject '+path.name):
            p = cli('serve','--token-file',c.key,'--port',str(c.free_port()),'--icons',path,code=1,timeout=2)
            require(b'--icons' in p.stderr and b'directory' in p.stderr,'missing directory error')
    (art/'App.svg').write_bytes(b'<svg/>')
    (art/'app.png').write_bytes(b'second')
    (art/'db.png').write_bytes(b'\x00\xff')
    (art/'tile.webp').write_bytes(b'x')
    (art/'large.png').write_bytes(bytes(131073))
    (art/'empty.png').touch()
    (art/'folder.svg').mkdir()
    (art/'other.gif').write_bytes(b'x')
    os.mkfifo(art/'pipe.svg')
    with c.server('--icons',art):
        with check('icons require sign-in'):
            api('icons',401,auth=False)
        with check('icons reject POST'):
            api('icons',405,post)
        with check('icons lowercase, data URIs and first duplicate'):
            data = api('icons')
            require(data.get('app')=='data:image/svg+xml;base64,PHN2Zy8+' and
                    data.get('db')=='data:image/png;base64,AP8=' and
                    data.get('tile')=='data:image/webp;base64,eA==','wrong icon encoding')
        with check('icons skip oversized, empty, unsupported and nonregular files'):
            require(set(api('icons'))=={'app','db','tile'},'wrong icon list')
        with check('icons reread directory'):
            (art/'App.svg').unlink()
            require(api('icons')['app']=='data:image/png;base64,c2Vjb25k','stale icon')
        with check('icons stop at total byte limit'):
            for i in range(33):
                (art/f'z{i:02}.png').write_bytes(bytes(131072))
            data = api('icons')
            require('z30' in data and 'z31' not in data and 'z32' not in data,'wrong byte cap')


def http(f):
    with check('icons disabled by default'):
        require(api('icons')=={},'expected empty object')
    with check('overview host capacity, sample interval and unmatched usage'):
        data = api('overview')
        require(type(data['cores']) is int and data['cores']>=1 and
                type(data['memory']) is int and data['memory']>=0 and
                type(data['step']) is int and data['step']==5 and data['usage']==[], 'wrong usage fields')
    with check('GET / page without data'):
        page = request('/',auth=False)[1]
        require(page and name.encode() not in page, 'missing page or embedded data')
    with check('GET client WASM, no directory or method expansion'):
        headers, wasm = request('/client-v1.wasm',auth=False)
        require(headers.get('content-type') == 'application/wasm' and wasm.startswith(b'\0asm\1\0\0\0'), 'invalid WASM response')
        request('/client-v1.wasm',401,'POST',False)
        request('/client-v2.wasm',401,auth=False)
    with check('GET /health and /version'):
        require(request('/health',auth=False)[1].strip()==b'ok' and
                json.loads(request('/version',auth=False)[1])=='0.4.3', 'unexpected public body')
    for label,hosts,status in [('missing',[],403), ('duplicate',[c.host,c.host],403),
                               ('foreign',['other.invalid'],403), ('IP',[c.host],200),
                               ('localhost',['localhost'],200), ('allowed',['test.invalid'],200)]:
        with check('GET /health Host '+label):
            request('/health',status,auth=False,omit=['Host'],extra=['Host: '+h for h in hosts])
    routes = [base,base+'/logs?tail=2'] + ['/api/'+x for x in ('overview','images','volumes','networks','history','job')]
    for path in routes+actions+['/logout']:
        with check('anonymous '+path):
            data = request(path,401,'GET' if path in routes else post,False)[1]
            require(json.loads(data)=={'error':'sign in'}, 'wrong sign-in error')
    for body in (b'{}',b'{"token":"invalid"}'):
        with check('POST /login '+('missing' if body==b'{}' else 'wrong')+' token'):
            request('/login',401,post,False,body)
    with check('wrong bearer'):
        request('/api/job',401,auth=False,extra=['Authorization: Bearer invalid'])
    with check('valid bearer'):
        require(api('overview')['actions_allowed'] is False, 'expected read-only overview')
    with check('login, cookie, logout and replay'):
        cookie = login()
        request('/api/job',auth=False,extra=cookie)
        h,_ = request('/logout',204,post,False,extra=cookie)
        require('max-age=0' in h['set-cookie'].lower(), 'logout did not expire cookie')
        request('/api/job',401,auth=False,extra=cookie)
    with check('oldest session evicted after 33 logins'):
        cookies = [login() for _ in range(33)]
        request('/api/job',401,auth=False,extra=cookies[0])
        for cookie in (cookies[1],cookies[-1]):
            request('/api/job',auth=False,extra=cookie)
    for label,drop,extra,expected in [
        ('no X-Hemodock',['X-Hemodock'],[],403), ('wrong type',['Content-Type'],['Content-Type: text/plain'],415),
        ('foreign Origin',[],['Origin: http://other.invalid'],403), ('wrong port',[],['Origin: http://127.0.0.1'],403),
        ('matching Origin',[],['Origin: http://'+c.host],204), ('transfer',[],['Transfer-Encoding: chunked'],400),
        ('duplicate length',[],['Content-Length: 2'],400), ('negative',['Content-Length'],['Content-Length: -2'],400),
        ('huge',['Content-Length'],['Content-Length: '+'9'*40],(400,413)),
        ('short body',['Content-Length'],['Content-Length: 8'],400),
        ('extra bytes',['Content-Length'],['Content-Length: 1'],400), ('oversize head',[],['X-Test: '+'a'*8300],431)]:
        with check('POST /logout '+label):
            request('/logout',expected,post,body=b'{}',extra=extra,omit=drop)
    with check('POST /logout oversized body'):
        request('/logout',413,post,body=b'a'*4097)
    for method,path in [('GET','/login'),('PUT','/api/job'),(post,'/health'),('GET',actions[0])]:
        with check(method+' '+path+' wrong method'):
            request(path,405,method)
    for path in ('/health','/api/job','/unknown'):
        with check('HEAD '+path):
            request(path,(200,405) if path!='/unknown' else (404,405),'HEAD')
    for label,bad in [('traversal','../job'),('encoded slash','a%2Fb'),('NUL','a%00'),('long','a'*129),
                      ('encoded control','a%1b'),('raw control','a\x01'),('raw NUL','a\0')]:
        with check('GET container '+label):
            request('/api/containers/'+bad,(400,404))
    for path in actions:
        with check('read-only POST '+path):
            request(path,403,post)
    with check('no Engine POST in read-only mode'):
        require(f.seen and not any(v==post for v,_,_ in f.seen), 'unexpected POST or fake not reached')


def stability(p):
    with check('slow and silent peers; concurrent health and request deadline'):
        with c.connect() as a, c.connect() as b:
            for byte in b'GET /':
                b.sendall(bytes([byte]))
                time.sleep(.1)
            start = time.monotonic()
            request('/health',timeout=2)
            require(time.monotonic()-start < .5, 'health took >=0.5s')
            time.sleep(5)
            for peer in (a,b):
                peer.settimeout(.5)
                try:
                    while peer.recv(1024):
                        pass
                except ConnectionResetError:
                    pass
    with check('spare browser connections: no delay, late use works, closed without a reply'):
        spare = [c.connect() for _ in range(6)]
        try:
            start = time.monotonic()
            request('/health',timeout=3)
            require(time.monotonic()-start < .5, 'spare connections delayed another request')
            time.sleep(1.5)
            spare[0].sendall(b'GET /health HTTP/1.1\r\nHost: localhost\r\n\r\n')
            require(spare[0].recv(99).startswith(b'HTTP/1.1 200'), 'late request on a spare connection refused')
            spare[1].settimeout(8)
            require(spare[1].recv(99)==b'', 'silent connection was sent a reply')
        finally:
            for s in spare:
                s.close()
    with check('more silent connections than places: a new request still gets in'):
        crowd = [c.connect() for _ in range(150)]
        try:
            start = time.monotonic()
            request('/health',timeout=3)
            require(time.monotonic()-start < 1, 'crowded out')
        finally:
            for s in crowd:
                s.close()
    proc = Path('/proc')/str(p.pid)
    with check('200 aborted connections; settled fd counts'):
        counts = []
        for i in range(5):
            if i:
                for _ in range(50):
                    with c.connect(2) as s:
                        s.setsockopt(socket.SOL_SOCKET,socket.SO_LINGER,struct.pack('ii',1,0))
                        s.sendall(b'GET / HTTP/1.1\r\nHost: localhost\r\n\r\n')
            request('/health',timeout=3)
            time.sleep(1.3)
            counts.append(len(list((proc/'fd').iterdir())))
        require(max(counts)==min(counts), f'fd counts {counts}')
    with check('idle CPU below 2% of one core over 10s'):
        def cpu():
            return sum(map(int,(proc/'stat').read_text().rsplit(')',1)[1].split()[11:13]))/os.sysconf('SC_CLK_TCK')
        t = cpu()
        time.sleep(10)
        used = cpu()-t
        require(used < .2, f'{used:.3f} CPU seconds')


def engine(f,row):
    for mode,data in [('empty',[]),('500',[]),('truncated',b'[{'),('object',{}),('string', 'bad'),
                      ('bad entry',[42]),('bad Names',[dict(row,Names=17)]),('hang',[])]:
        f.mode, f.rows = mode,data
        with check('ps --json Engine '+mode):
            p = cli('ps','--json',code=1,timeout=7)
            if mode=='500':
                require(b'fixture unavailable' in p.stderr, 'Docker message omitted')
        with check('GET overview Engine '+mode):
            api('overview',503,timeout=7)
    f.mode, f.rows = '',[row]
    with check('HTTP unknown container'):
        request(base+'-missing',404)
    with check('nullable arrays, absent Health and private environment'):
        item, = listing('ps')
        require(item['health'] is None and item['ports']==[] and listing('volumes')==[], 'null handling')
        require(api('containers/'+name)['environment']==['PRIVATE'], 'expected names only')
    with check('nameless container listed by short id, link alias ignored'):
        f.rows = [dict(row,Names=[]),dict(row,Id='c'*64,Names=['/web/db','/db'])]
        require([x['name'] for x in listing('ps')]==[cid[:12],'db'],'wrong fallback or alias')
    for label,bad in [('short','a'*63),('long','b'*65),('nonhex','z'*64),('path','../bad')]:
        f.rows = [dict(row,Id=bad)]
        f.seen.clear()
        with check('start invalid id '+label):
            cli('start',name,code=1)
        with check('logs invalid id '+label):
            cli('logs',name,code=1)
        with check('no Engine path for '+label+' id'):
            require(f.seen and all(x=='/containers/json?all=1' for _,x,_ in f.seen), 'unsafe path or no lookup')
    f.rows = [row,dict(row,Id='c'*64)]
    f.seen.clear()
    with check('ambiguous name refused before POST'):
        cli('start',name,code=1)
        require(f.seen and not any(v==post for v,_,_ in f.seen),'missing lookup or ambiguous action reached Engine')
    dirty = 'alpha\x01\x1b[31mred\x07\x7f'
    f.rows = [dict(row,Names=['/'+dirty],Image=dirty)]
    with check('ps neutralizes terminal controls in names and images'):
        p = cli('ps')
        clean(p)
        require(p.stdout.count(b'alpha')>=2,'name or image omitted')
    f.rows = [row]
    for label,tty,data in [('controls',False,frame(dirty.encode()+b'\n')),('non-UTF8',False,frame(b'alpha\xff\n')),
                           ('TTY',True,b'alpha\n'),('truncated',False,frame(b'alpha\n')+frame(b'omega\n')[:-3])]:
        f.tty,f.logs = tty,data
        f.seen.clear()
        with check('logs '+label):
            p = cli('logs',name,'--tail','3')
            clean(p)
            require(b'alpha' in p.stdout+p.stderr,'valid log lost')
            require(('GET','/containers/'+cid+'/logs?stdout=1&stderr=1&timestamps=1&tail=3','HTTP/1.0') in f.seen,'wrong Engine log request')
    f.rows = [dict(row,Names=[f'/node{i:04}'],Id=f'{i:064x}') for i in reversed(range(2000))]
    with check('2000 containers sorted, no loss'):
        require([x['name'] for x in listing('ps')]==[f'node{i:04}' for i in range(2000)], 'wrong names/order')
    f.rows = [row]
    f.seen.clear()
    with check('start 304 is success using full id'):
        cli('start',name)
        require((post,'/containers/'+cid+'/start','HTTP/1.0') in f.seen,'missing exact POST')


def clean(p):
    require(not any(x==127 or (x<32 and x not in (9,10)) for x in p.stdout+p.stderr),'raw terminal control')


def test():
    c.sock = c.root/'fake.sock'
    icons()
    with check('missing socket'):
        cli('ps','--json',code=1)
    with socket.socket(socket.AF_UNIX) as s:
        s.bind(str(c.sock))
    with check('connection refused'):
        cli('ps','--json',code=1)
    c.sock.unlink()
    row = dict(Id=cid,Names=['/'+name],Image='fixture',ImageID='sha256:'+cid,State='running',Status='Up',
               Created=123,Ports=None,Mounts=None,NetworkSettings={'Networks':None},
               Labels={'com.docker.compose.project':name,'com.docker.compose.service':'probe'})
    with Fake(str(c.sock),Engine) as f:
        f.rows, f.seen = [row],[]
        thread = threading.Thread(target=f.serve_forever,daemon=True)
        thread.start()
        try:
            with check('read-only server lifecycle'), c.server('--allow-host','test.invalid') as p:
                http(f)
                stability(p)
                engine(f,row)
            with check('secure session cookie'), c.server('--secure-cookie'):
                login(True)
        finally:
            f.shutdown()
            thread.join()


if __name__ == '__main__':
    c.main(test)
