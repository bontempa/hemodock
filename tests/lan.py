"""Linux + cc, dynamic release binary. Loopback and a fake Engine only."""
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import threading
import time

import common as c
from hostile import Engine, Fake, cid, name

IP = '10.20.4.7'
LAN = ['--bind', IP, '--passwordless-lan', 'lo/22']
ACTION = '/api/containers/' + name + '/start'


def exercise(engine, env, actions):
    port = c.free_port()
    host = f'{IP}:{port}'
    args = c.command('serve', '--port', str(port), *LAN)
    if actions:
        args.append('--allow-actions')
    proc = subprocess.Popen(args, env=env, cwd=c.root)

    def request(path, expected=200, src='7.254', post=False, local=False, **override):
        target = '127.0.0.1' if local else '127.0.0.2'
        authority = f'{target}:{port}' if local else host
        conn = http.client.HTTPConnection(target, port, timeout=2,
                                          source_address=('127.0.' + src, 0))
        headers = {'Host': authority}
        if post:
            headers.update({'Origin': 'http://' + authority, 'Content-Type': 'application/json', 'X-Hemodock': '1'})
        headers.update(override)
        try:
            conn.request('POST' if post else 'GET', path, '{}' if post else None,
                         {k: v for k, v in headers.items() if v is not None})
            r = conn.getresponse()
            c.require(r.status == expected, f'{path}: got {r.status}, expected {expected}')
            c.require(not r.getheader('Set-Cookie'), 'unexpected cookie')
            return r.read()
        except (http.client.RemoteDisconnected, ConnectionResetError, BrokenPipeError):
            if expected is not None:
                raise
        finally:
            conn.close()

    try:
        for _ in range(100):
            c.require(proc.poll() is None, 'listener exited')
            try:
                request('/health', src='4.1')
                break
            except ConnectionRefusedError:
                time.sleep(.02)
        else:
            raise AssertionError('listener did not start')
        with c.check('loopback health only; allow-actions=' + str(actions)):
            def local(path, expected=200, **kwargs):
                return request(path, expected, src='0.1', local=True, **kwargs)
            for path in ('/', '/health'):
                c.require(local(path) == b'ok', 'unexpected health response')
                local(path, 403, post=True)
                local(path, 403, Host=host)
                request(path, None, local=True, src='0.2')
            for path in ('/version', '/login', '/logout', '/?probe', '/health?probe',
                         '/api/overview', '/api/job', '/api/icons', '/api/metrics', '/api/search', ACTION):
                local(path, 403, Authorization='Bearer ' + c.token)
            local('/api/search', 403, post=True)
            local(ACTION, 403, post=True)
            local(ACTION, 403, post=True, Host=host, Origin='http://' + host)
            c.require(not engine.seen, 'local probes reached Engine')
            c.require(b'<!doctype html>' in request('/'), 'LAN dashboard missing')
        for src in ('3.255', '8.0', '4.0', '7.255', '4.7', '0.1'):
            request('/health', None, src=src)
            request(ACTION, None, src=src, post=True, **{'X-Forwarded-For': IP})
        request('/', 403, Host='localhost')
        request('/health', 403, Host=IP)
        request('/api/job', 403, Origin='null')
        request('/api/job', 403, Forwarded='for=10.20.4.1')
        request('/login', 404, post=True)
        request('/logout', 404, post=True)
        o = json.loads(request('/api/overview'))
        c.require(o['passwordless_lan'] and o['actions_allowed'] is actions, 'wrong access mode')
        c.require(b'hemodock_container_running' in request('/api/metrics'), 'missing LAN metrics')
        request('/api/search', 403, post=True, Origin='http://other')
        request('/api/search', 400, post=True)
        request(ACTION, 405)
        for headers in ({'Origin': None}, {'Origin': 'https://' + host}, {'Origin': 'http://other'},
                        {'X-Hemodock': None}, {'X-Forwarded-For': IP}, {'Host': 'other'}):
            request(ACTION, 403, post=True, **headers)
        request(ACTION, 415, post=True, **{'Content-Type': 'text/plain'})
        request(ACTION, 202 if actions else 403, post=True)
        if actions:
            for _ in range(100):
                job = json.loads(request('/api/job'))
                if job['state'] != 'running':
                    break
                time.sleep(.02)
            c.require(job['state'] == 'ok', 'fixture action did not finish')
            event = json.loads(request('/api/history'))[0]
            c.require(event['target'] == name and event['ok'] and event['source'] == 'web', 'missing web event')
        writes = [path for method, path, _ in engine.seen if method == 'POST']
        c.require(writes == (['/containers/' + cid + '/start'] if actions else []), 'wrong Engine writes')
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=3)


def test():
    os.environ.pop('HEMODOCK_HEALTH_URL', None)
    c.sock = c.root / 'fake.sock'
    adapter = c.root / 'lan.so'
    subprocess.run(['cc', '-Wall', '-Werror', '-shared', '-fPIC', Path(__file__).with_name('lan_fixture.c'),
                    '-o', adapter], check=True)
    env = dict(os.environ, LD_PRELOAD=str(adapter))
    with c.check('invalid LAN configurations fail closed'):
        for opts in ([], LAN[2:], ['--bind', '0.0.0.0', *LAN[2:]], ['--bind', '127.0.0.2', *LAN[2:]],
                     [*LAN, '--token-file', c.key], [*LAN, '--allow-host', 'other'], [*LAN, '--secure-cookie'],
                     [*LAN[:-1], 'lo/0'], [*LAN[:-1], 'lo/21'], [*LAN[:-1], 'missing/22']):
            result = subprocess.run(c.command('serve', *opts), env=env, capture_output=True, timeout=2)
            c.require(result.returncode == 2, 'invalid configuration not rejected')
        c.cli('serve', '--bind', '127.0.0.2', *LAN[2:], code=2, timeout=2)
    with c.check('occupied loopback port prevents partial startup'), socket.socket() as busy:
        busy.bind(('127.0.0.1', 0))
        busy.listen()
        port = str(busy.getsockname()[1])
        result = subprocess.run(c.command('serve', '--port', port, *LAN), env=env, capture_output=True, timeout=2)
        c.require(result.returncode == 1 and b'127.0.0.1' in result.stderr, 'expected health bind failure')
    with Fake(str(c.sock), Engine) as engine:
        engine.rows = [dict(Id=cid, Names=['/' + name], Image='fixture', ImageID='sha256:' + cid,
                            State='running', Status='Up', Created=123, Ports=[], Mounts=[],
                            NetworkSettings={'Networks': {}}, Labels={})]
        thread = threading.Thread(target=engine.serve_forever, daemon=True)
        thread.start()
        try:
            for actions in (False, True):
                engine.seen = []
                with c.check('peer, origin and action checks; allow-actions=' + str(actions)):
                    exercise(engine, env, actions)
        finally:
            engine.shutdown()
            thread.join()


if __name__ == '__main__':
    c.main(test)
