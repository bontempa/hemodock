"""Independent tar oracle for the shipping archive adapter, not a runtime dependency."""
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory

from browse_helper import request


def tar(fmt, members):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w', format=fmt) as f:
        for name, typ, data, link, headers in members:
            t = tarfile.TarInfo(os.fsdecode(name))
            t.type, t.linkname, t.pax_headers = typ, os.fsdecode(link), headers
            t.size, t.mtime, t.uid, t.gid, t.mode = len(data), -2.125, 12345, 23456, 0o641
            f.addfile(t, io.BytesIO(data))
    return out.getvalue()


class Codec:
    def __init__(self, helper, cwd, data):
        self.proc = subprocess.Popen([helper], cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.data = io.BytesIO(data)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.proc.stdin.close()
        self.proc.stdout.close()
        try:
            self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()

    def call(self, *cmd, error=False):
        p = self.proc
        p.stdin.write(request(*cmd)); p.stdin.flush()
        out = bytearray()
        while True:
            tag, n = struct.unpack('>cI', p.stdout.read(5))
            assert n <= 16 * 1024 * 1024
            payload = p.stdout.read(n)
            assert len(payload) == n
            if tag == b'I':
                want, = struct.unpack('>I', payload)
                assert 0 < want <= 65536
                data = self.data.read(min(want, 7001))
                p.stdin.write(struct.pack('>I', len(data)) + data); p.stdin.flush()
            elif tag == b'B':
                assert n <= 65536
                out.extend(payload)
            elif tag == b'E':
                assert error, (cmd, payload)
                return None, bytes(out)
            else:
                assert tag == b'J' and not error, (cmd, tag, payload)
                return json.loads(payload), bytes(out)


def test(helper, cwd):
    body = b'x\0y\xff' * 20001
    name = b'root/' + (b'long-segment-' * 15) + '\u00e9'.encode()
    link, target = b'root/\xff', b'../raw-\xff'
    data = tar(tarfile.PAX_FORMAT, [
        (b'placeholder', tarfile.REGTYPE, body, b'', {'path': name.decode()}),
        (link, tarfile.SYMTYPE, b'', target, {}),
        (b'root/hard', tarfile.LNKTYPE, b'', name, {}),
    ])
    with Codec(helper, cwd, data) as c:
        c.call('tar-in'); c.call('tar-out')
        current, _ = c.call('tar-next')
        assert bytes.fromhex(current['path']) == name and current['size'] == len(body)
        assert (current['kind'], current['mode'], current['uid'], current['gid'], current['changed']) == ('file', 0o641, 12345, 23456, -2)
        chunks = bytearray(c.call('tar-copy', name[5:].hex())[1])
        current, _ = c.call('tar-next')
        assert current['kind'] == 'link' and current['name'] == r'\xff' and current['link'] == r'../raw-\xff'
        chunks += c.call('tar-copy', link[5:].hex())[1]
        current, _ = c.call('tar-next')
        assert current['kind'] == 'special'
        assert c.call('tar-next')[0] is None
        chunks += c.call('tar-end')[1]
    assert c.proc.returncode == 0
    with tarfile.open(fileobj=io.BytesIO(chunks), mode='r:gz') as result:
        f, l = result.getmembers()
        assert (os.fsencode(f.name), f.uid, f.gid, f.mode) == (name[5:],12345,23456,0o641)
        assert f.mtime == -2.125 and result.extractfile(f).read() == body, f.mtime
        assert l.issym() and os.fsencode(l.name) == link[5:] and os.fsencode(l.linkname) == target

    # Engine PAX headers can contain opaque filesystem bytes without the
    # BINARY attribute. Construct them without Python's automatic charset tag.
    opaque = tar(tarfile.PAX_FORMAT, [
        (b'placeholder', tarfile.REGTYPE, b'bytes', b'', {'path': '/data/BYTE'}),
        (b'link', tarfile.SYMTYPE, b'', b'target', {'linkpath': '/data/BYTE'}),
        (b'pax-only', tarfile.SYMTYPE, b'', b'', {'linkpath': '/data/BYTE'}),
    ]).replace(b'/data/BYTE', b'/data/BYT\xff')
    with Codec(helper, cwd, opaque) as c:
        c.call('tar-in'); c.call('tar-out')
        row = c.call('tar-next')[0]
        assert bytes.fromhex(row['path']) == b'/data/BYT\xff' and row['name'] == r'BYT\xff'
        row = c.call('tar-next')[0]
        assert row['kind'] == 'link' and row['link'] == r'/data/BYT\xff'
        row = c.call('tar-next')[0]
        assert row['name'] == 'pax-only' and row['kind'] == 'link' and row['link'] == r'/data/BYT\xff'
        copied = c.call('tar-copy', b'copied-link'.hex())[1]
        assert c.call('tar-next')[0] is None
        copied += c.call('tar-end')[1]
    assert c.proc.returncode == 0
    with tarfile.open(fileobj=io.BytesIO(copied), mode='r:gz') as out:
        member, = out.getmembers()
        assert member.name == 'copied-link' and member.issym() and os.fsencode(member.linkname) == b'/data/BYT\xff'

    gnu_name = name + b'-\xff'
    gnu = tar(tarfile.GNU_FORMAT, [(gnu_name, tarfile.REGTYPE, body, b'', {})])
    with Codec(helper, cwd, gnu) as c:
        c.call('tar-in')
        assert bytes.fromhex(c.call('tar-next')[0]['path']) == gnu_name
        c.call('tar-file')
        assert c.call('read', -1, 1093)[1] + c.call('stream', -1)[1] == body
        assert c.call('tar-next')[0] is None
    assert c.proc.returncode == 0

    truncated = tar(tarfile.GNU_FORMAT, [(b'file', tarfile.REGTYPE, body, b'', {})])[:700]
    with Codec(helper, cwd, truncated) as c:
        c.call('tar-in'); c.call('tar-next'); c.call('tar-file')
        c.call('stream', -1, error=True)
    assert c.proc.returncode != 0

    # Over the 2 MiB header budget even with a full prefetched input block.
    oversized = tar(tarfile.PAX_FORMAT, [(b'file', tarfile.REGTYPE, b'', b'', {'internal.fixture': 'a'*(3*1024*1024)})])
    with Codec(helper, cwd, oversized) as c:
        c.call('tar-in'); c.call('tar-next', error=True)
    assert c.proc.returncode != 0


def signed_zero(helper, cwd):
    # Cross the bounded reader's lookback boundary, use short input frames,
    # and keep adjacent positive entries with the identical fraction as controls.
    padding = b'13 mtime=-0.5\n' + b'a' * (3 * 1024 * 1024)
    cases = [
        (b'skipped', tarfile.REGTYPE, padding, b'', {'mtime': '-0.125'}),
        (b'override', tarfile.REGTYPE, b'bytes\x00\xff', b'',
         {'path': 'parent/'+'long-'*40+'é', 'mtime': '-0.125'}),
        (b'positive', tarfile.REGTYPE, b'13 mtime=-0.5\n', b'', {'mtime': '0.125'}),
        (b'folder/', tarfile.DIRTYPE, b'', b'', {'mtime': '-0.999999999'}),
        (b'link-\xff', tarfile.SYMTYPE, b'', b'../target-\xff', {'mtime': '-0.000000001'}),
        (b'zero', tarfile.REGTYPE, b'', b'', {'mtime': '0'}),
    ]
    data = tar(tarfile.PAX_FORMAT, cases)
    with Codec(helper, cwd, data) as c:
        c.call('tar-in'); c.call('tar-out')
        assert c.call('tar-next')[0]['name'] == 'skipped'
        chunks = bytearray()
        for i in range(1,len(cases)):
            row = c.call('tar-next')[0]
            assert row['changed'] == 0
            chunks += c.call('tar-copy', f'renamed-{i}'.encode().hex())[1]
        assert c.call('tar-next')[0] is None
        chunks += c.call('tar-end')[1]
    assert c.proc.returncode == 0
    with tarfile.open(fileobj=io.BytesIO(chunks), mode='r:gz') as out:
        members = out.getmembers()
        assert [m.name for m in members] == [f'renamed-{i}' for i in range(1,len(cases))]
        assert [m.mtime for m in members] == [-0.125, 0.125, -0.999999999, -0.000000001, 0]
        assert [m.pax_headers.get('mtime') for m in members if m.mtime<0] == ['-0.125','-0.999999999','-0.000000001']
        assert out.extractfile(members[0]).read() == cases[1][2]
        assert out.extractfile(members[1]).read() == cases[2][2]
        assert members[2].isdir() and members[3].issym() and os.fsencode(members[3].linkname) == cases[4][3]


def listing_batches(helper, cwd):
    children = [(f'root/direct-{i:02}'.encode(), tarfile.REGTYPE, b'payload', b'', {}) for i in range(65)]
    nested = [(f'root/deep/nested-{i:02}'.encode(),tarfile.REGTYPE,b'payload',b'',{}) for i in range(70)]
    other = [
        (b'rooted/foreign', tarfile.REGTYPE, b'x', b'', {}),
        (b'root/..', tarfile.DIRTYPE, b'', b'', {}),
        (b'root/.', tarfile.DIRTYPE, b'', b'', {}),
        (b'root/dir/', tarfile.DIRTYPE, b'', b'', {}),
        (b'root/\xff', tarfile.SYMTYPE, b'', b'../target-\xff', {}),
    ]
    data = tar(tarfile.PAX_FORMAT, nested + children + other)
    expected_paths = [row[0].rstrip(b'/').hex() for row in children + other[-2:]]
    with Codec(helper, cwd, data) as c:
        assert c.call('version')[0] == 1
        assert c.call('version', 'tar-list')[0] == 2
        c.call('tar-in')
        legacy = []
        while (row := c.call('tar-next')[0]) is not None:
            if row['path'] in expected_paths:
                legacy.append(row)
    assert [row['path'] for row in legacy] == expected_paths
    with Codec(helper, cwd, data) as c:
        c.call('tar-in')
        listed = []
        for i in range(6):
            batch = c.call('tar-list', b'root/'.hex())[0]
            assert len(batch['rows']) <= 32
            if i < 2:
                assert not batch['rows'] and not batch['done']
            listed.extend(batch['rows'])
            if batch['done']:
                break
        assert batch['done'] and listed == legacy
    assert c.proc.returncode == 0

    # A skipped descendant must still go through the same link-size check.
    invalid = tar(tarfile.PAX_FORMAT, [
        (b'root/deep/nested',tarfile.SYMTYPE,b'',b'',{'linkpath':'a' * 16385}),
    ])
    for cmd in [('tar-next',), ('tar-list',b'root/'.hex())]:
        with Codec(helper, cwd, invalid) as c:
            c.call('tar-in')
            c.call(*cmd, error=True)
        assert c.proc.returncode == 1


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit(f'usage: {sys.argv[0]} PATH_TO_HD_BROWSE')
    with TemporaryDirectory() as folder:
        helper = Path(sys.argv[1]).resolve(strict=True)
        test(helper, Path(folder))
        signed_zero(helper, Path(folder))
        listing_batches(helper, Path(folder))
    print('Archive adapter: PAX/GNU bytes, signed fractional mtimes, hardlink policy, bounded headers, truncated data and batched listing parity verified')
