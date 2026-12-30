"""Finding regressions with a synthetic Unix Engine and a fail-closed Docker shim."""
import json
import os
from pathlib import Path
import socketserver
import subprocess
import threading
import time

import common as c
from common import check, require
from hostile import Fake

REF, SIDE_REF = 'fixture/probe:stable', 'fixture/side:stable'
OLD, NEW, SIDE = ('sha256:' + ch * 64 for ch in 'abc')
FIRST, SECOND, THIRD, NEXT, CHILD = (ch * 64 for ch in '12345')


def row(name, cid, image, stack=False):
    labels = {'com.docker.compose.project': 'fixture', 'com.docker.compose.service': name} if stack else {}
    return dict(Id=cid, Names=['/' + name], Image=SIDE_REF if name == 'side' else REF, ImageID=image,
                State='running', Status='Up (healthy)', Created=123, Ports=[], Mounts=[],
                NetworkSettings={'Networks': {}}, Labels=labels)


class Fixture(socketserver.StreamRequestHandler):
    def handle(self):
        request = self.rfile.readline()
        if not request:  # Readiness probe closes without sending HTTP.
            return
        verb, path, version = request.decode().split()
        while self.rfile.readline() not in (b'', b'\r\n'):
            pass
        f = self.server
        f.seen.append((verb, path, version))
        status, data = 200, []
        if path == '/containers/json?all=1':
            if (c.root/'replace').exists():
                replacement = row('alpha', NEXT, OLD)
                replacement['Status'] = 'Replacement running'
                f.rows = [replacement, *f.rows[1:]]
            data = f.rows
        elif path == '/version':
            data = {'Version': '26.1.0'}
        elif path == '/volumes':
            data = {'Volumes': None}
        elif path.startswith('/images/sha256:'):
            iid = path.split('/')[2]
            refs = {r['Image'].split(':')[0] for r in f.rows if r['ImageID'] == iid}
            data = {'Config': {}, 'RepoDigests': [ref + '@' + iid for ref in sorted(refs)]}
        elif path.startswith('/containers/'):
            cid = path.split('/')[2]
            if path.endswith('/start') and verb == 'POST':
                if cid == FIRST:
                    until = time.monotonic() + 12
                    while not (c.root/'release').exists() and time.monotonic() < until:
                        time.sleep(.025)
                    status, data = (204, b'') if (c.root/'release').exists() else (500, {})
                else:
                    status, data = 500, {'message': 'fixture refusal'}
            elif path.endswith('/restart') and verb == 'POST' and cid == NEXT:
                status, data = 204, b''
            elif path.endswith('/json'):
                item = next((r for r in f.rows if r['Id'] == cid), None)
                if item is None:
                    status, data = 404, {}
                else:
                    data = dict(Id=cid, Image=item['ImageID'], Config={'Image': item['Image'], 'Cmd': []},
                                HostConfig={'RestartPolicy': {'Name': 'no'}}, RestartCount=0,
                                State=dict(Status='running', StartedAt='', FinishedAt='', ExitCode=0,
                                           Health={'Status': 'healthy'}), NetworkSettings={'Networks': {}})
            elif '/logs?' in path:
                data = b''
            else:
                status, data = 404, {}
        elif path not in ('/networks', '/images/json'):
            status, data = 404, {}
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        try:
            self.wfile.write(f'HTTP/1.0 {status} Fixture\r\nContent-Length: {len(raw)}\r\n\r\n'.encode() + raw)
        except (BrokenPipeError, ConnectionResetError):
            pass


def recovery(engine):
    receipt = c.state/'conf'/'updates.json'
    receipt.parent.mkdir(mode=0o700, exist_ok=True)
    receipt.touch(mode=0o600)
    version = lambda cid, img: dict(name='alpha', target='fixture', service='alpha', stack=True,
                                    image=REF, id=img, container=cid, old=img,
                                    dependents=[dict(name='side', service='side', id=SIDE, image=SIDE_REF, container=CHILD)])
    before, after = version(FIRST, OLD), version(FIRST, NEW)
    prior = dict(before=version(NEXT, OLD), after=after, at=1, result='Updated')
    for image, identity, tag, stage, expected in [
        (NEW, FIRST, NEW, 'Rolling back', 'Rollback not completed'),
        (OLD, NEXT, NEW, 'Rolling back', 'Rolled back'),
        (NEW, NEXT, OLD, 'Checking health', 'Updated'),
        (OLD, NEXT, OLD, 'Rollback failed', 'Needs attention'),
    ]:
        with check(f'update recovery: {stage} → {expected}'):
            dependant = THIRD if stage == 'Checking health' else CHILD
            engine.rows = [row('alpha', identity, image, True),
                           row('side', dependant, NEW if expected == 'Needs attention' else SIDE, True)]
            engine.seen.clear()
            (c.root/'tag').write_text(tag)
            (c.root/'calls').write_text('')
            receipt.write_text(json.dumps(dict(rows=[after], pending='alpha', history=[prior,
                dict(before=before, after=after, at=2, result=stage)])))
            result = c.cli('update', 'resolve')
            book = json.loads(receipt.read_text())
            require(expected.encode() in result.stdout and book['history'][-1]['result'] == expected, result.stdout)
            require(not book['pending'] and book['history'][0]['result'] == 'Updated', 'wrong durable receipt')
            require(all(verb == 'GET' for verb, *_ in engine.seen), 'resolver mutated containers')
            require((c.root/'tag').read_text() == image, 'tag not verified against running image')
            if expected != 'Updated':
                calls = (c.root/'calls').read_text()
                result = c.cli('update', 'rollback', 'alpha', code=1)
                require(b'Restart:' not in result.stdout and (c.root/'calls').read_text() == calls,
                        'false new rollback source')
    with check('an identical-image receipt is not a rollback source'):
        receipt.write_text(json.dumps(dict(rows=[after], history=[dict(before=after, after=after, at=1, result='Updated')])))
        result = c.cli('update', 'rollback', 'alpha', code=1)
        require(b'No eligible update or rollback' in result.stderr and b'Restart:' not in result.stdout, result.stderr)


def test():
    c.sock = c.root/'fake.sock'
    c.state.mkdir(mode=0o700)
    os.environ['PATH'] = str(c.root) + os.pathsep + os.environ['PATH']
    os.environ.pop('HEMODOCK_HEALTH_URL', None)
    shim = c.root/'docker'
    shim.write_text('''#!/usr/bin/env python3
from pathlib import Path
import os, sys
root = Path(__file__).parent
assert os.environ['DOCKER_HOST'] == 'unix://' + str(root/'fake.sock')
a = sys.argv[1:]
with (root/'calls').open('a') as out:
    print(' '.join(a), file=out)
if a[:4] == ['image','ls','--quiet','--no-trunc'] and len(a) == 5:
    print((root/'tag').read_text())
elif a[:1] == ['tag'] and len(a) == 3 and a[2] == 'fixture/probe:stable':
    (root/'tag').write_text(a[1])
elif len(a) == 4 and a[:3] == ['container','stop','--']:
    sys.exit({'1'*64: 0, '4'*64: 0, '2'*64: 1}.get(a[-1], 97))
else:
    sys.exit(98)
''')
    shim.chmod(0o700)
    with Fake(str(c.sock), Fixture) as engine:
        engine.seen = []
        engine.rows = [row(n, ident, NEW) for n, ident in zip(['alpha', 'bravo', 'charlie'], [FIRST, SECOND, THIRD])]
        worker = threading.Thread(target=engine.serve_forever, daemon=True)
        worker.start()
        try:
            with check('batch durable history: completed, failed, skipped; only first two dispatched'):
                p = c.cli('container', 'stop', 'alpha', 'bravo', 'charlie', code=1)
                require(b'alpha: stop succeeded\nbravo: stop failed\ncharlie: skipped\n' == p.stdout, p.stdout)
                require((c.root/'calls').read_text().splitlines() == [f'container stop -- {FIRST}', f'container stop -- {SECOND}'], 'wrong execution trace')
                rows = c.listing('history')
                require([(e['target'], e['kind'], e['ok']) for e in rows] == [
                    ('charlie', 'container-skipped', False), ('bravo','container',False), ('alpha','container',True)], rows)
                require(json.loads(c.cli('history', '--json', '--search', 'skipped').stdout) == rows[:1], 'skipped search')
                require(len(c.cli('history-export').stdout.splitlines()) == 3, 'outcomes not exportable')
                require(not c.cli('history-pending').stdout, 'ticket still pending')
            if os.environ.get('HEMODOCK_TEST_BROWSER'):
                with check('Chromium: exact job IDs, stale search, replacement details, cross-port theme'):
                    with c.server('--allow-actions'):
                        c.request('/', auth=False)
                        c.api('job?id=1', 401, auth=False)
                        subprocess.run(['node', Path(__file__).with_suffix('.cjs'), c.host, c.root],
                                       input=c.token.encode(), check=True, timeout=100)
                (c.root/'replace').unlink(missing_ok=True)
            recovery(engine)
        finally:
            engine.shutdown()
            worker.join()


if __name__ == '__main__':
    c.main(test)
