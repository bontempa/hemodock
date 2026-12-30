"""Exercise framing and handle lifetime on the shipping Linux browse helper."""
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory


def request(*args):
    return json.dumps(args, separators=(',', ':')).encode() + b'\n'


def unpack(output):
    while output:
        assert len(output) >= 5, 'truncated frame header'
        tag, n = struct.unpack('>cI', output[:5])
        assert len(output) >= 5 + n, 'truncated frame data'
        data, output = output[5:5+n], output[5+n:]
        assert tag in (b'J', b'B', b'E')
        assert n <= (65536 if tag == b'B' else 16 * 1024 * 1024)
        yield tag, json.loads(data) if tag == b'J' else data


def test(helper, cwd):
    def run(data, ok):
        p = subprocess.run([helper], cwd=cwd, input=data, capture_output=True, timeout=10)
        assert (p.returncode == 0) == ok, (p.returncode, p.stderr)
        return list(unpack(p.stdout))

    path = cwd / 'bytes'
    path.write_bytes(os.urandom(70001))
    raw = path.read_bytes()
    name = path.name.encode().hex()
    (cwd / 'loop').symlink_to('loop')
    os.mkfifo(cwd / 'fifo')
    snapshot = path.stat()
    expected = hashlib.sha256(str((snapshot.st_dev, snapshot.st_ino, snapshot.st_size,
                                  snapshot.st_mtime_ns, snapshot.st_ctime_ns, snapshot.st_mode,
                                  snapshot.st_uid, snapshot.st_gid)).encode()).hexdigest()
    good = run(request('version') + request('root') + request('stat', 3, name)
               + request('file', 3, name, expected) + request('read', 4, 70000), True)
    assert good[:2] == [(b'J', 1), (b'J', 3)]
    assert good[2][1]['tag'] == expected and good[3] == (b'J', 4)
    assert b''.join(x for tag, x in good[4:-1] if tag == b'B') == raw[:70000]
    assert good[-1] == (b'J', None)
    assert run(request('root') + request('stat', 3, '6d697373'), True)[-1] == (b'J', None)

    many = request('root') + b''.join(request('file', 3, name, expected) + request('close', i)
                                    for i in range(4, 532))
    result = run(many + request('stream', 4), False)
    assert result[-3:] == [(b'J', 531), (b'J', None), (b'E', b'path')]
    assert run(request('root') + request('dir', 3, '2e2e'), False)[-1] == (b'E', b'path')
    assert run(request('root') + request('dir', 3, b'loop'.hex()), False)[-1] == (b'E', b'path')
    assert run(request('root') + request('file', 3, b'fifo'.hex(), expected), False)[-1] == (b'E', b'changed')
    assert run(request('root') + request('temp', 3, 384) + request('write', 4, 4) + b'bad', False)[-1] == (b'E', b'short')
    assert sorted(x.name for x in cwd.iterdir()) == ['bytes', 'fifo', 'loop']
    assert run(b'["root"', False) == [(b'E', b'failed')]
    assert run(b'[' + b' ' * 65535, False) == [(b'E', b'failed')]
    assert run(b'not JSON\n', False) == [(b'E', b'failed')]

    with subprocess.Popen([helper], cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p:
        # Deliberately send one JSON request in several writes, then close its
        # response pipe. The helper must stop rather than claiming success.
        p.stdin.write(b'["ver'); p.stdin.flush()
        p.stdout.close()
        p.stdin.write(b'sion"]\n'); p.stdin.close()
        assert p.wait(timeout=5) != 0


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit(f'usage: {sys.argv[0]} PATH_TO_HD_BROWSE')
    with TemporaryDirectory() as folder:
        test(Path(sys.argv[1]).resolve(strict=True), Path(folder))
    print('Browse helper: framing, pinned bytes and opaque handles verified')
