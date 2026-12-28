"""Background tasks and live streams, against real Docker with one disposable container each."""
import json, secrets, subprocess, time
from pathlib import Path

import common as c
from common import check, request, require

TAG = secrets.token_hex(4)
NAMES = [f'hemodock-e2e-stream-{TAG}-a', f'hemodock-e2e-stream-{TAG}-b']


def docker(*args, ok=True):
    p = subprocess.run(['docker', *args], capture_output=True, text=True, timeout=60)
    require(not ok or p.returncode == 0, 'docker ' + args[0] + ' failed')
    return p.stdout.strip()


def open_stream(topic, auth=True):
    s = c.connect(20)
    head = f'GET /api/stream?topic={topic} HTTP/1.1\r\nHost: {c.host}\r\n'
    s.sendall((head + (f'Authorization: Bearer {c.token}\r\n' if auth else '') + '\r\n').encode())
    return s


def read_until(s, mark, seconds=20):
    data, end = b'', time.monotonic() + seconds
    while mark not in data:
        s.settimeout(max(.05, end - time.monotonic()))
        try:
            more = s.recv(65536)
        except TimeoutError:
            raise AssertionError(f'stream never sent {mark!r}')
        require(more, f'stream closed before {mark!r}')
        data += more
    return data


def jobs():
    return json.loads(request('/api/jobs')[1])


def finish(job, seconds=40):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        for j in jobs():
            if j['id'] == job and j['state'] != 'running':
                return j
        time.sleep(.1)
    raise AssertionError('job did not finish')


def start(name, action):
    return json.loads(request(f'/api/containers/{name}/{action}', 202, 'POST', body=b'{}')[1])['id']


def test():
    for n in NAMES:
        docker('rm', '-f', n, ok=False)
    try:
        for n in NAMES:
            # Ignores SIGTERM, so a stop takes the full two seconds and overlaps the other one.
            docker('run', '-d', '--name', n, '--network', 'none', '--memory', '32m', '--stop-timeout', '2',
                   'alpine:latest', 'sh', '-c', 'trap "" TERM; while :; do sleep 1; done')
        with c.server('--allow-actions') as p:
            with check('stream needs a session and a known topic'):
                with open_stream('events', auth=False) as s:
                    require(s.recv(99).startswith(b'HTTP/1.1 401'), 'stream open to strangers')
                request('/api/stream?topic=job-999', 404)
                request('/api/stream?topic=events', 405, 'POST', body=b'{}')
            with check('two jobs on different containers run together; a duplicate is refused'):
                with open_stream('events') as s:
                    read_until(s, b'retry: 2000')
                    began = time.monotonic()
                    a, b = start(NAMES[0], 'stop'), start(NAMES[1], 'stop')
                    request(f'/api/containers/{NAMES[0]}/stop', 409, 'POST', body=b'{}')
                    require(time.monotonic() - began < 1, 'the server waited for Docker')
                    request('/health')
                    seen = read_until(s, b'"state":"ok"')
                    require(b'event: job' in seen and b'"state":"running"' in seen, 'missing job events')
                    one, two = finish(a), finish(b)
                    require(one['state'] == two['state'] == 'ok', 'a job failed')
                    require(time.monotonic() - began < 6, 'jobs ran one after the other')
                    for n in NAMES:
                        require(docker('inspect', '-f', '{{.State.Running}}', n) == 'false', 'still running')
            with check('a late reader gets the whole output and its end'):
                job = start(NAMES[0], 'start')
                finish(job)
                with open_stream(f'job-{job}') as s:
                    data = read_until(s, b'event: end')
                    require(b'text/event-stream' in data and b'"code":0' in data, 'wrong replay')
                    require(b'Content-Length' not in data, 'a stream must not state a length')
            with check('each action is in the history exactly once'):
                rows = [e for e in json.loads(request('/api/history')[1]) if e['target'] in NAMES]
                require(sorted((e['action'], e['ok']) for e in rows) == [('start', True), ('stop', True), ('stop', True)], str(len(rows)))
            with check('readers that leave release their descriptors'):
                fds = Path(f'/proc/{p.pid}/fd')
                before = len(list(fds.iterdir()))
                for _ in range(40):
                    with open_stream('events') as s:
                        read_until(s, b'retry')
                time.sleep(1.5)
                require(len(list(fds.iterdir())) == before, 'descriptors leaked')
            with check('an open stream survives a crowd of silent connections'):
                with open_stream('events') as s:
                    read_until(s, b'retry')
                    crowd = [c.connect() for _ in range(150)]
                    try:
                        job = start(NAMES[0], 'restart')
                        read_until(s, b'"state":"ok"')
                    finally:
                        for x in crowd:
                            x.close()
                    finish(job)
            with check('no child is left behind'):
                kids = Path(f'/proc/{p.pid}/task/{p.pid}/children').read_text().split()
                require(not kids, f'{len(kids)} children')
    finally:
        for n in NAMES:
            docker('rm', '-f', n, ok=False)


c.main(test)
