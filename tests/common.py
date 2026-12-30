"""Small black-box test helpers. Never echo captured data or credentials."""
import contextlib, json, os, random, secrets, socket, subprocess, sys, tempfile, time
from pathlib import Path

passed = failed = 0
marker = secrets.token_hex(24)
token = secrets.token_hex(32)


def require(ok, message):
    if not ok:
        raise AssertionError(message)


@contextlib.contextmanager
def check(label):
    global passed, failed
    try:
        yield
    except Exception as exc:
        failed += 1
        why = str(exc) if isinstance(exc, AssertionError) else type(exc).__name__
        print('FAIL', label, '-', why, flush=True)
    else:
        passed += 1
        print('PASS', label, flush=True)


def main(test):
    global binary, root, state, sock, key
    if len(sys.argv) != 2:
        sys.exit('usage: python3 ' + sys.argv[0] + ' PATH_TO_BINARY')
    binary = Path(sys.argv[1]).resolve(strict=True)
    for k in list(os.environ):
        if k.startswith('COMPOSE_') or k in ('HEMODOCK_SOURCE', 'HEMODOCK_TICKET', 'DOCKER_CONTEXT', 'DOCKER_HOST'):
            del os.environ[k]
    if not binary.is_file() or not os.access(binary, os.X_OK):
        sys.exit('expected executable file')
    with check('fixture setup and teardown'), tempfile.TemporaryDirectory() as d:
        root = Path(d).resolve()
        state, sock, key = root/'state', Path('/var/run/docker.sock'), root/'key'
        key.touch(mode=0o600)
        key.write_text(token)
        test()
    print(f'{passed} passed, {failed} failed')
    sys.exit(int(bool(failed)))


def free_port():
    for n in random.sample(range(19450, 19500), 50):
        with socket.socket() as s:
            try:
                s.bind(('127.0.0.1', n))
                return n
            except OSError:
                pass
    raise RuntimeError('no free port')


def safe(data):
    require(marker.encode() not in data, 'environment marker disclosed')
    require(token.encode() not in data, 'token disclosed')


def command(*args):
    return [binary, '--state', state, '--socket', sock, *args]


def cli(*args, code=0, timeout=45):
    p = subprocess.run(command(*args), cwd=root, capture_output=True, timeout=timeout)
    safe(p.stdout + p.stderr)
    require(p.returncode == code, f'expected exit {code}, got {p.returncode}')
    if code:
        require(p.stderr.startswith(b'hemodock: '), 'missing hemodock: error on stderr')
    return p


def listing(name):
    return json.loads(cli(name, '--json').stdout)


def connect(timeout=8):
    return socket.create_connection(('127.0.0.1', port), timeout)


@contextlib.contextmanager
def server(*opts):
    global port, host
    port = free_port()
    host = f'127.0.0.1:{port}'
    with tempfile.TemporaryFile() as out:
        p = subprocess.Popen(command('serve', '--token-file', key, '--port', str(port), *opts),
                             cwd=root, stdout=out, stderr=out)
        try:
            for _ in range(100):
                require(p.poll() is None, f'serve exited {p.returncode}')
                try:
                    connect(.2).close()
                    break
                except OSError:
                    time.sleep(.03)
            else:
                raise AssertionError('server not listening')
            yield p
        finally:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(5)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
            out.seek(0)
            safe(out.read())
            require(p.returncode == 0, f'server exit {p.returncode}, expected 0')


security = {'connection':'close', 'cache-control':'no-store', 'x-content-type-options':'nosniff',
            'x-frame-options':'DENY', 'referrer-policy':'no-referrer',
            'content-security-policy':"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; connect-src 'self'; base-uri 'none'; form-action 'none'"}


def request(path, status=200, method='GET', auth=True, body=b'', extra=(), omit=(), timeout=8):
    headers = [('Host', host), ('Content-Length', str(len(body)))]
    if auth:
        headers.append(('Authorization', 'Bearer ' + token))
    if method == 'POST':
        headers.extend([('Content-Type','application/json'), ('X-Hemodock','1')])
    lines = [method+' '+path+' HTTP/1.1'] + [k+': '+v for k,v in headers if k not in omit] + list(extra)
    with connect(timeout) as s:
        s.sendall(('\r\n'.join(lines)+'\r\n\r\n').encode() + body)
        chunks = []
        while True:
            try:
                part = s.recv(65536)
            except ConnectionResetError:
                break
            if not part:
                break
            chunks.append(part)
    raw = b''.join(chunks)
    safe(raw)
    head, sep, data = raw.partition(b'\r\n\r\n')
    require(sep, 'no complete HTTP reply')
    fields = head.decode('latin1').split('\r\n')
    code = int(fields[0].split()[1])
    require(code in (status if isinstance(status, tuple) else (status,)), f'expected HTTP {status}, got {code}')
    h = {k.lower():v.strip() for k,v in (line.split(':',1) for line in fields[1:])}
    for k,v in security.items():
        if k == 'content-security-policy' and path.split('?', 1)[0] == '/' and code == 200:
            v = v.replace("script-src 'unsafe-inline'", "script-src 'unsafe-inline' 'wasm-unsafe-eval'", 1)
        require(h.get(k) == v, 'missing or wrong '+k)
    require(h.get('content-length','').isdigit(), 'missing or invalid Content-Length')
    if method == 'HEAD':
        require(not data, 'HEAD sent body')
    else:
        require(len(data) == int(h['content-length']), 'wrong reply length')
        if code >= 400:
            err = json.loads(data)['error']
            require(isinstance(err,str) and err.strip(), 'missing error sentence')
    return h, data


def api(path, *args, **kw):
    return json.loads(request('/api/'+path, *args, **kw)[1])
