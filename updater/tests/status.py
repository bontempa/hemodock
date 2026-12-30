#!/usr/bin/env python3
"""Read-only status acceptance: no Docker, registry or allowlist."""
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def test(binary):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        state = root / 'state'
        state.mkdir(mode=0o700)
        engine = root / 'docker'
        called = root / 'engine-called'
        engine.write_text(f'#!/bin/sh\ntouch "{called}"\nexit 99\n')
        engine.chmod(0o700)
        cmd = [binary, 'status', '--json', state]
        env = {'PATH': f'{root}:/usr/bin:/bin', 'HOME': str(root), 'DOCKER_HOST': str(root/'bad.sock')}

        def call(rc=0, command=cmd):
            result = subprocess.run(command, capture_output=True, text=True, timeout=4, env=env)
            assert result.returncode == rc, result
            assert not called.exists()
            if rc:
                assert not result.stdout and result.stderr, result
                return
            return json.loads(result.stdout)

        assert call() == {'pending': False, 'receipts': []}
        assert not list(state.iterdir())

        def receipt(n, *rows):
            file = state / f'session-100-{n:09d}-123.jsonl'
            file.write_bytes(b''.join(rows))
            file.chmod(0o600)
            return file

        def row(event, **extra):
            return (json.dumps(dict(at=100, event=event, **extra)) + '\n').encode()

        complete = receipt(1, row('dry-run'), row('eligible', target='demo/svc'), row('completed'))
        held = receipt(2, row('apply'), row('replacing'), row('rollback-failed'), row('failed'))
        torn = receipt(3, row('apply'), row('completed')[:-1])
        broken = receipt(4, row('apply'), b'{nope}\n', row('completed'))
        wrong_end = receipt(5, row('apply'), row('completed', target='demo/svc'))
        empty = receipt(6)
        marker = state / 'pending'
        marker.hardlink_to(held)
        (state / 'notes.txt').write_text('ignored')

        def snapshot():
            return {p.name: (p.read_bytes(), p.stat().st_ino, p.stat().st_mode, p.stat().st_mtime_ns,
                             p.stat().st_nlink, p.stat().st_ctime_ns) for p in state.iterdir()}

        def expected(p, status):
            return {'name': p.name, 'status': status}

        incomplete = [expected(p, 'incomplete') for p in (torn, broken, wrong_end, empty)]
        before = snapshot()
        atimes = {p: p.stat().st_atime_ns for p in [state, *state.iterdir()]}
        assert call() == {'pending': True, 'receipts': [
            expected(complete, 'completed'), expected(held, 'pending'), *incomplete]}
        assert all(p.stat().st_atime_ns == atime for p, atime in atimes.items())
        assert snapshot() == before

        marker.unlink()
        marker.hardlink_to(complete)
        assert call()['receipts'][0] == expected(complete, 'pending')

        # A legacy marker still blocks, but cannot be attributed to a session.
        marker.unlink()
        marker.touch(mode=0o600)
        assert call() == {'pending': True, 'receipts': [
            expected(complete, 'completed'), expected(held, 'incomplete'), *incomplete]}
        marker.unlink()
        assert not call()['pending']

        # Non-receipt data is never followed, and a writer cannot be observed mid-append.
        decoy = state / 'session-100-000000007-123.jsonl'
        decoy.symlink_to(complete)
        call(2)
        decoy.unlink()
        fd = os.open(state, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            before = snapshot()
            call(2)
            assert snapshot() == before
        finally:
            os.close(fd)
        state.chmod(0o755)
        call(2)
        state.chmod(0o700)
        alias = root/'symlink'
        alias.symlink_to(state, target_is_directory=True)
        call(2, [binary, 'status', '--json', alias])
        call(2, [binary, 'status', '--json', f'{alias}/'])
        call(2, [binary, 'status', '--json', root/'missing'])
        call(2, [*cmd, engine])
        print('status: read-only classification, malformed receipts, legacy marker, locking and Engine isolation passed')


if __name__ == '__main__':
    test(Path(sys.argv[1]).resolve())