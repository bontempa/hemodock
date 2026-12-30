"""Compare the previous and candidate executables on an old native history store."""
import contextlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading

from hostile import Engine, Fake, cid, name


class Gated(Engine):
    def handle(self):
        if self.rfile.peek(4).startswith(b'POST'):
            self.server.entered.set()
            self.server.release.wait(10)
            return  # This fake never executes the pending action.
        super().handle()


def test(old, new, root):
    state, restored, sock = (root/p for p in ('old', 'restored', 'engine.sock'))
    state.mkdir(mode=0o700)
    env = {k: os.environ[k] for k in ('PATH', 'TMPDIR') if k in os.environ}
    env['HOME'] = str(root)

    def command(binary, store, *args):
        return [binary, '--state', store, '--socket', sock, *args]

    def call(binary, store, *args, code=0):
        p = subprocess.run(command(binary, store, *args), capture_output=True, cwd=root, env=env, timeout=15)
        assert p.returncode == code, (args, p.returncode, p.stderr)
        return p.stdout

    source = state/'history.jsonl'
    row = dict(at=100, action='deploy', target='old-stack', kind='stack', source='web', ok=True, seconds=3)
    source.touch(mode=0o600)
    source.write_text(json.dumps(row)+'\n')
    completed = call(old, state, 'history-export')
    source.unlink()  # A fallback reader cannot satisfy the comparison.
    with Fake(str(sock), Gated) as engine:
        engine.entered, engine.release = threading.Event(), threading.Event()
        engine.seen = []
        engine.rows = [dict(Id=cid, Names=['/'+name], Image='fixture', ImageID='sha256:'+cid,
                            State='running', Status='Up (unhealthy)', Created=123, Ports=[], Mounts=[],
                            NetworkSettings={'Networks': {}}, Labels={'com.docker.compose.project':'lighthouse',
                            'com.docker.compose.service':'probe'})]
        worker = threading.Thread(target=engine.serve_forever, daemon=True)
        worker.start()
        try:
            with subprocess.Popen(command(old, state, 'start', name), cwd=root, env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) as interrupted:
                try:
                    if not engine.entered.wait(4):
                        error = interrupted.communicate()[1] if interrupted.poll() is not None else b''
                        raise AssertionError(('old writer did not reach fake Engine', engine.seen, error))
                    pending = call(old, state, 'history-pending')
                    assert b'claimed=1' in pending and name.encode() in pending, pending
                finally:
                    interrupted.kill()
                    interrupted.communicate(timeout=10)
                    engine.release.set()
        finally:
            engine.shutdown()
            worker.join()

    def catalog(directory):
        db = directory/'actions.db'
        with contextlib.closing(sqlite3.connect(db.as_uri()+'?mode=ro', uri=True)) as conn:
            assert conn.execute('pragma integrity_check').fetchall() == [('ok',)]
            return [conn.execute(sql).fetchall() for sql in (
                'select * from actions order by seq', 'select * from hemodock_v2',
                'select * from reservations order by rowid')]

    before = catalog(state)
    shutil.copytree(state, restored)
    assert call(new, restored, 'history-pending') == pending
    assert call(new, restored, 'history', '--json') == call(old, state, 'history', '--json')
    call(new, restored, 'history-export', code=1)
    assert catalog(restored) == before
    ticket = pending.split()[0].decode()
    call(new, restored, 'history-resolve', ticket, 'failed')
    assert not call(new, restored, 'history-pending')
    updated = call(new, restored, 'history-export')
    assert updated.startswith(completed) and len(updated.splitlines()) == 2
    assert json.loads(updated.splitlines()[-1])['ok'] is False
    assert catalog(state) == before and call(old, state, 'history-pending') == pending
    print('history upgrade: old DB and pending ticket reopened, independent SQLite catalog unchanged, restored copy resolved')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit('usage: history_upgrade.py OLD_BINARY NEW_BINARY')
    with tempfile.TemporaryDirectory() as tmp:
        test(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True), Path(tmp))