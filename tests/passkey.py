"""Real listeners, LAN fixture, disposable state and software ES256/RS256 authenticators."""
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
import http.client
import hmac
import socket
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import time

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
import common as c
from hostile import Fake, Engine
from lan import LAN, IP


def enc(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip('=')


def fixture():
    global host, origin, lan, port, proxy, clock, env
    os.environ.pop('HEMODOCK_HEALTH_URL', None)
    port, proxy = c.free_port(), c.free_port()
    while proxy == port:
        proxy = c.free_port()
    host = f'localhost:{proxy}'
    origin = 'http://' + host
    lan = f'{IP}:{port}'
    c.sock = c.root / 'fake.sock'
    clock = c.root / 'offset'
    adapter = c.root / 'lan.so'
    # Advance only the test process's real-time clock, never deadlines or the host clock.
    src = c.root / 'clock.c'
    src.write_text(r"""
#define _GNU_SOURCE
#include <time.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/syscall.h>
#include <unistd.h>
int clock_gettime(clockid_t id, struct timespec *out) {
    int rc = syscall(SYS_clock_gettime, id, out);
    if (!rc && id == CLOCK_REALTIME && getenv("TEST_OFFSET")) {
        FILE *fp = fopen(getenv("TEST_OFFSET"), "r");
        long offset;
        if (fp) { if (fscanf(fp, "%ld", &offset) == 1) out->tv_sec += offset; fclose(fp); }
    }
    return rc;
}
""")
    subprocess.run(['cc', '-Wall', '-Werror', '-shared', '-fPIC', Path(__file__).with_name('lan_fixture.c'),
                    src, '-o', adapter], check=True)
    env = dict(os.environ, LD_PRELOAD=str(adapter), TEST_OFFSET=str(clock))


@contextmanager
def server(token=False):
    opts = ['--token-file', c.key, '--port', str(proxy)] if token else [*LAN, '--port', str(port), '--passkey-port', str(proxy)]
    proc = subprocess.Popen(c.command('serve', '--passkey-origin', origin, '--allow-actions', '--allow-manage',
                                      '--allow-shell', *opts), env=env, cwd=c.root)
    try:
        for _ in range(100):
            assert proc.poll() is None, 'startup failed'
            try:
                ask('/health'); break
            except ConnectionRefusedError:
                time.sleep(.03)
        else:
            raise AssertionError('server not ready')
        yield
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=5)


def ask(path, data=None, expected=200, local=False, cookie='', **override):
    target, dest, source = ('127.0.0.2', port, '127.0.4.1') if local else ('127.0.0.1', proxy, '127.0.0.1')
    conn = http.client.HTTPConnection(target, dest, timeout=6, source_address=(source, 0))
    headers = {'Host': lan if local else host, 'Cookie': cookie}
    if data is not None:
        headers.update({'Content-Type': 'application/json', 'Origin': 'http://' + lan if local else origin, 'X-Hemodock': '1'})
    headers.update(override)
    try:
        conn.request('POST' if data is not None else 'GET', path, json.dumps(data) if data is not None else None,
                     {k:v for k,v in headers.items() if v is not None})
        r = conn.getresponse()
        body = r.read()
        assert r.status in (expected if isinstance(expected, tuple) else (expected,)), f'{path} expected {expected}, got {r.status}'
        if r.status == 204:
            header = r.getheader('Set-Cookie')
            assert 'HttpOnly' in header and 'SameSite=Strict' in header
            assert ('; Secure' in header) == origin.startswith('https:')
            return header.split(';')[0]
        if path == '/health': return body
        return json.loads(body)
    finally:
        conn.close()


def wait_upload(cookie):
    # The transfer child replies before the poll loop releases its account slot.
    for _ in range(150):
        if not any(j['state']=='running' for j in ask('/api/jobs',cookie=cookie)):
            return
        time.sleep(.04)
    raise AssertionError('upload job did not finish')


def ticket(expected=200, **headers):
    return ask('/passkey/ticket', {}, expected, True, **headers)


def begin(purpose, ticket='', cookie='', expected=200):
    return ask('/passkey/begin', dict(purpose=purpose, ticket=ticket), expected, cookie=cookie).get('challenge')


class Key:
    def __init__(self, alg=-7):
        self.alg = alg
        self.key = ec.generate_private_key(ec.SECP256R1()) if alg == -7 else rsa.generate_private_key(65537,2048)
        self.raw = secrets.token_bytes(32)
        self.id = enc(self.raw)
        self.spki = enc(self.key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo))

    def proof(self, purpose, challenge, counter=0, rp='localhost', flags=5, client=None, **changes):
        create = purpose in ('setup','add')
        info = dict(type='webauthn.create' if create else 'webauthn.get', challenge=challenge, origin=origin, crossOrigin=False)
        info.update(client or {})
        raw = json.dumps(info).encode()
        auth = sha256(rp.encode()).digest() + bytes([flags | (64 if create else 0)]) + counter.to_bytes(4,'big')
        form = dict(purpose=purpose, challenge=challenge, id=self.id, client=enc(raw))
        if create:
            auth += bytes(16)+len(self.raw).to_bytes(2,'big')+self.raw
            form.update(name='Test key', spki=self.spki, alg=self.alg)
        else:
            args = (ec.ECDSA(hashes.SHA256()),) if self.alg == -7 else (padding.PKCS1v15(),hashes.SHA256())
            form.update(signature=enc(self.key.sign(auth+sha256(raw).digest(), *args)))
        return dict(form, auth=enc(auth)) | changes


def finish(form, expected=204, cookie=''):
    result = ask('/passkey/finish', form, (202,expected), cookie=cookie)
    for _ in range(100):
        if not isinstance(result,dict) or 'id' not in result: return result
        time.sleep(.05)
        result = ask('/passkey/result', {'ticket':result['id']}, (202,expected), cookie=cookie)
    raise AssertionError('verification timeout')


def review(key):
    # Empty, throwaway token-mode store with an administrator-owned viewer API key.
    old = c.state
    c.state = c.root/'compat'
    conf = c.state/'conf'
    conf.mkdir(parents=True)
    secret = secrets.token_hex(32)
    users = conf/'users.json'
    users.write_text(json.dumps(dict(keys=[dict(owner='admin',info=dict(name='probe',role='viewer',expires=0),
        hash=base64.b64encode(sha256(secret.encode()).digest()).decode())])))
    ref = 'a'*40
    (conf/'git.json').write_text(json.dumps([dict(source=dict(name='example',url='https://git.example/project'),id=ref,secret=ref)]))
    (conf/f'git-key-{ref}.json').write_text(json.dumps(dict(hook=c.marker)))
    data = dict(ref='refs/heads/ignored')
    signature = 'sha256='+hmac.new(c.marker.encode(),json.dumps(data).encode(),sha256).hexdigest()
    hook_headers = {'X-Hemodock':None,'Origin':None,'X-Hub-Signature-256':signature}
    with server(True):
        for bearer,level in [(c.token,5),(secret,1)]:
            with c.check(f'token mode preserves bearer level {level}'):
                auth = 'Bearer '+bearer
                assert ask('/api/overview',Authorization=auth)['level']==level
                ask('/api/overview',expected=403,Authorization=auth,Host='wrong.example')
                ask('/api/search',{},400,Authorization=auth,Origin=None)
                ask('/api/search',{},403,Authorization=auth,Origin=None,**{'X-Hemodock':None})
        with c.check('token mode preserves signed Git webhook without browser headers'):
            ask('/hooks/git/example',data,202,**hook_headers)
            ask('/hooks/git/example',dict(ref='different'),403,**hook_headers)
            ask('/hooks/git/example',data,403,Host='wrong.example',**hook_headers)
    with server():
        ask('/hooks/git/example',data,403,**hook_headers)
        ask('/hooks/git/example',data,202,True,**hook_headers)
        ask('/api/job',expected=401,Authorization='Bearer '+c.token)
        with c.check('bounded login challenges leave confirmation usable'):
            cookie = finish(key.proof('setup',begin('setup',ticket())))
            confirm = begin('confirm',cookie=cookie)
            first = begin('login')
            for _ in range(68): latest = begin('login')
            finish(key.proof('login',first),403)
            finish(key.proof('login',latest))
            finish(key.proof('confirm',confirm),200,cookie)
        clock.write_text('400')
        with c.check('unfinished logins do not displace a confirmation proof'):
            confirm = begin('confirm',cookie=cookie)
            pending = ask('/passkey/finish',key.proof('confirm',confirm),202,cookie=cookie)
            for i in range(18):
                proof = ask('/passkey/finish',key.proof('login',begin('login')),202)
                if i == 0: oldest = proof['id']
                time.sleep(.04)
            finish(key.proof('login',begin('login')))
            ask('/passkey/result',dict(ticket=oldest),403)
            assert ask('/passkey/result',dict(ticket=pending['id']),cookie=cookie)['challenge']
        with c.check('polls expire, input extends idle only, streams close at expiry'):
            clock.write_text('800')
            idle = finish(key.proof('login',begin('login')))
            active = finish(key.proof('login',begin('login')))
            with socket.create_connection(('127.0.0.1',proxy),timeout=4) as stream:
                stream.sendall(f'GET /api/stream?topic=events HTTP/1.1\r\nHost: {host}\r\nCookie: {idle}\r\n\r\n'.encode())
                assert b'200 OK' in stream.recv(4096)
                for offset in (1400,2000,2500):
                    clock.write_text(str(offset))
                    ask('/api/overview',cookie=idle)
                    ask('/passkey/activity',{},cookie=active)
                clock.write_text('2601')
                ask('/api/job',expected=401,cookie=idle)
                assert stream.recv(4096)==b''
            for offset in range(2700,44000,1200):
                clock.write_text(str(offset))
                ask('/passkey/activity',{},cookie=active)
            clock.write_text('44001')
            ask('/api/job',expected=401,cookie=active)
        clock.write_text('0')
    users.write_text(json.dumps(dict(people=[dict(info=dict(name='operator'))])))
    for url,reason in [(origin,b'named account'),('https://dock.example:443',b'leave'),('http://localhost:80',b'leave')]:
        with c.check('startup refuses '+url+' with guidance'):
            result = subprocess.run(c.command('serve','--port',str(proxy),'--token-file',c.key,'--allow-host','dock.example',
                '--passkey-origin',url),capture_output=True,timeout=1.5)
            assert result.returncode and reason in result.stderr.lower()
    c.state = old


def exercise():
    global host,origin
    path = c.state/'conf'/'passkeys.json'
    key, second = Key(), Key(-257)
    review(key)
    args = c.command('serve','--token-file',c.key,'--port',str(proxy),'--passkey-origin',origin)
    missing = subprocess.run(args, env=dict(os.environ,PATH=str(c.root)), capture_output=True, timeout=4)
    assert missing.returncode == 1 and b'openssl' in missing.stderr, 'missing openssl not reported'
    c.cli('serve','--token-file',c.key,'--port',str(proxy),'--passkey-origin','https://dock.example',code=2,timeout=3)
    c.cli('passkey','setup',code=2)
    with server():
        assert ask('/passkey/status')['back'] == 'http://'+lan
        ask('/api/job',expected=401)
        ask('/login',{'token':''},403)
        ask('/passkey/ticket',{},403)
        for headers in ({'Host':'other.example'}, {'Origin':'https://other.example'}, {'Origin':None}, {'X-Hemodock':None}):
            ticket(403,**headers)
            ask('/passkey/begin',{},403,**headers)
        ask('/passkey/begin',{'purpose':'setup','ticket':'x'*16384},413)
        before = ticket()
        current = ticket()
        assert current != before and current not in path.read_text()
        begin('setup',before,expected=403)
        begin('setup','wrong',expected=429)
        with c.check('wrong ticket does not block valid setup'):
            begin('setup',current)
        clock.write_text('4')
        begin('setup','wrong',expected=403)
        clock.write_text('601')
        begin('setup',current,expected=403)
        clock.write_text('605')
        current = ticket()
        begin('setup','',expected=403)
        clock.write_text('609')
        for change in (dict(alg=-8),dict(spki='AA'),dict(id='AA'),dict(flags=1),dict(flags=4),dict(rp='other'),dict(client={'type':'webauthn.get'})):
            finish(key.proof('setup',begin('setup',current),**change),403)
        race = [key.proof('setup',begin('setup',current)) for _ in range(2)]
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda data:ask('/passkey/finish',data,(204,409)),race))
        cookies = [x for x in results if isinstance(x,str)]
        assert len(cookies)==1
        cookie = cookies[0]
        ticket(409)
        begin('setup',current,expected=403)
        events = [json.loads(x) for x in (c.state/'audit.jsonl').read_text().splitlines()]
        assert any(x['action']=='passkey-ticket' and x['address']=='10.20.4.1' for x in events)
        assert any(x['action']=='passkey-add' and x['address']=='127.0.0.1' for x in events)
        assert current not in str(events)
        assert ask('/api/overview',cookie=cookie)['level']==5
        view=ask('/api/overview',local=True,cookie=cookie)
        assert view['level']==2 and view['actions_allowed'] and not view['manage_allowed'] and not view['shell_allowed']
        for route in ('control/rm','terminal/open','servers/add'):
            assert origin in ask('/api/'+route,{},403,True,cookie)['error']
        with c.check('registry logins and image jobs require the separate signed passkey listener'):
            for route,body in [('registries',None),('registries/add',{}),('registries/test',{}),('registries/remove',{}),
                               ('inventory/image/push',{}),('inventory/image/pull',{}),
                               ('transfer/image?ref=hemodock-e2e-registries-only:demo',None),('transfer/image',{})]:
                path_api='/api/'+route
                assert origin in ask(path_api,body,403,True,cookie)['error']
                ask(path_api,body,401)
                if body is not None:
                    ask(path_api,body,403,cookie=cookie,Origin='https://other.example')
                    ask(path_api,body,403,cookie=cookie,**{'X-Hemodock':None})
            assert not (c.state/'docker/config.json').exists() and not (c.state/'transfer').exists()
            assert not ask('/api/jobs',cookie=cookie)
            assert ask('/api/registries',cookie=cookie)==[]
            ask('/api/registries/add',{},400,cookie=cookie)
            ask('/api/inventory/image/push',{},400,cookie=cookie)
            ask('/api/transfer/image',expected=400,cookie=cookie)
        with c.check('volume backups transfer only inside the passkey session'):
            backup='/api/transfer/volume-backup?file=fixture.tar.gz'
            for data in (None,{}):
                assert origin in ask(backup,data,403,True,cookie)['error']
                ask(backup,data,401)
            ask(backup,{},403,cookie=cookie,Origin='https://other.example')
            ask(backup,{},403,cookie=cookie,**{'X-Hemodock':None})
            assert not (c.state/'backups/volumes/fixture.tar.gz').exists()
            ask(backup,{'probe':True},cookie=cookie)
            wait_upload(cookie)
            assert ask(backup,cookie=cookie)=={'probe':True}
        ask('/passkey/remove',{'id':key.id},409,cookie=cookie)
        ask('/passkey/rename',{'id':key.id,'name':'Updated'},cookie=cookie)
        assert b'Updated' in c.cli('passkey','list').stdout
        ask('/logout',{},204,cookie=cookie)
        ask('/api/job',expected=401,cookie=cookie)
        for change in (dict(client={'type':'webauthn.create'}),dict(client={'challenge':'other'}),dict(client={'origin':'https://other.example'}),
                       dict(client={'crossOrigin':True}),dict(rp='other'),dict(flags=1),dict(flags=4),dict(id='AA'),dict(signature='AA')):
            finish(key.proof('login',begin('login'),**change),403)
        expired = key.proof('login',begin('login'))
        clock.write_text('910')
        finish(expired,403)
        changed = key.proof('login',begin('login'))
        changed['client'] = enc(base64.urlsafe_b64decode(changed['client']+'==')+b' ')
        finish(changed,403)
        login = key.proof('login',begin('login'),1)
        cookie = finish(login)
        finish(login,403)
        finish(key.proof('login',begin('login'),1),403)
        begin('add',cookie=cookie,expected=403)
        challenge = finish(key.proof('confirm',begin('confirm',cookie=cookie),2),200,cookie)['challenge']
        finish(second.proof('add',challenge),200,cookie)
        other = finish(second.proof('login',begin('login')))
        ask('/passkey/remove',{'id':key.id},cookie=other)
        ask('/api/job',expected=401,cookie=cookie)
        clock.write_text('2600')
        ask('/api/job',cookie=other)
        clock.write_text('2711')
        ask('/api/job',expected=401,cookie=other)
    with server():
        ask('/api/job',expected=401,cookie=other)
        other = finish(second.proof('login',begin('login')))
        c.cli('passkey','remove',second.id)
        ask('/api/job',expected=401,cookie=other)
        pending = ticket()
        c.cli('passkey','reset')
        begin('setup',pending,expected=403)
        clock.write_text('2720')
        finish(key.proof('setup',begin('setup',ticket())))
        for data in ('','{}','invalid'):
            path.write_text(data)
            ticket(503)
            ask('/passkey/status',expected=503)
    c.cli('serve','--token-file',c.key,'--port',str(proxy),'--passkey-origin',origin,code=1,timeout=3)
    c.state = c.root/'token-state'
    with server(True):
        begin('setup',expected=403)
        token = ask('/login',{'token':c.token},204)
        ask('/api/job',expected=401,cookie=token)
        finish(key.proof('setup',begin('setup',cookie=token)),cookie=token)
        ask('/login',{'token':c.token},403)
        ask('/passkey/ticket',{},403)
        c.cli('passkey','reset')
        assert ask('/passkey/status')['setup']
    # Simulate what a TLS terminator sends over its loopback connection.
    c.state = c.root/'proxy-state'
    host = 'dock.example:8443'
    origin = 'https://' + host
    with server():
        ask('/passkey/begin',{},403,Origin='http://'+host)
        ask('/passkey/begin',{},403,Origin='https://dock.example')
        ask('/health',expected=403,Host='dock.example')
        ask('/health',**{'X-Forwarded-Proto':'https'})
        nonce = begin('setup',ticket())
        proof = key.proof('setup',nonce,rp='dock.example')
        cookie = finish(proof)
        ask('/api/job',cookie=cookie)
        ask('/logout',{},204,cookie=cookie)


def test():
    global origin, host
    fixture()
    with Fake(str(c.sock), Engine) as engine:
        engine.rows,engine.seen=[],[]
        thread = threading.Thread(target=engine.serve_forever,daemon=True)
        thread.start()
        try:
            if os.environ.get('PASSKEY_UI'):
                with server():
                    print(json.dumps(dict(lan=lan,port=port,origin=origin,state=str(c.state),clock=str(clock))),flush=True)
                    next_mode = sys.stdin.readline()
                if next_mode.strip() == 'offline':
                    original = host,origin
                    host,origin = 'dock.example','https://dock.example'
                    c.state = c.root/'offline-state'
                    with server():
                        print(json.dumps(dict(origin=origin)),flush=True)
                        next_mode = sys.stdin.readline()
                    host,origin = original
                if next_mode.strip() == 'token':
                    c.state = c.root/'token-state'
                    with server(True):
                        print(json.dumps(dict(key=str(c.key))),flush=True)
                        sys.stdin.readline()
            else:
                exercise()
        finally:
            engine.shutdown()
            thread.join()


if __name__ == '__main__':
    c.main(test)
