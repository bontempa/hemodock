"""Black-box browse handlers with a synthetic Docker CLI; no daemon or network peers."""
import base64
import contextlib
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import tarfile
import threading
from unittest.mock import patch

import browse as b
import common as c
from common import check, require
from hostile import Engine, Fake

VOLUME = 'hemodock-e2e-browse-fixture'
TARGET = 'volume:' + VOLUME
CONTAINER = 'container:fixture-container'
ID = 'a9' * 32
IMAGE = 'sha256:' + 'b8' * 32

SHIM = r'''
import json,os,re,sys
from pathlib import Path
fixture=Path(__file__).parent
args=sys.argv[1:]
id='a9'*32
image='sha256:'+'b8'*32
leases=fixture/'leases'
def label(values,name):
    matches=[x.split('=',1)[1] for x in values if x.startswith('io.hemodock.'+name+'=')]
    assert len(matches)<=1 and all(re.fullmatch('[0-9a-f]{64}',x) for x in matches)
    return matches[0] if matches else None
def lease_files(owner=None,key=None):
    return sorted(leases.glob(f'{owner or "*"}.{key or "*"}'))
if args[:2]==['image','inspect']:
    assert args[-1]=='hemodock-helper:1';print(image)
elif args[:2]==['volume','inspect']:
    assert args[-1]=='hemodock-e2e-browse-fixture';print(args[-1])
elif args[:2]==['container','inspect']:
    assert args[-1] in ('fixture-container',id)
    print(id if args[-2]=='{{.Id}}' else json.dumps({'mounts':[],'specs':[]}))
elif args[0]=='cp':
    name=args[2].split(':',1)[-1]
    file={'/sample':'sample.tar','/dir':'dir.tar','/bad':'bad.tar','/incomplete':'dir.tar'}[name]
    with (fixture/file).open('rb') as src:
        while data:=src.read(65536):sys.stdout.buffer.write(data)
    sys.exit(8 if name=='/incomplete' else 0)
elif args[0]=='ps':
    if any('label=io.hemodock.browse=' in x for x in args):
        filters=[x.removeprefix('label=') for x in args if x.startswith('label=')]
        owner,key=label(filters,'browse'),label(filters,'lease')
        assert owner is not None
        for lease in lease_files(owner,key):print(lease.suffix[1:])
    else:
        assert any(x.startswith('volume=hemodock-e2e-browse-') for x in args)
        print('fixture-user')
elif args[:2]==['rm','-f']:
    assert len(args)==3 and re.fullmatch('[0-9a-f]{64}',args[2]) and args[2]!=id
    for lease in lease_files(key=args[2]):lease.unlink(missing_ok=True)
elif args[0] in ('run','exec'):
    if args[0]=='run':
        assert {'--pull=never','--network=none','--read-only','--cap-drop=ALL',
                '--security-opt=no-new-privileges',image}.issubset(args)
        if '-d' in args:
            assert args[-3:]==['--entrypoint=/bin/sleep',image,'180']
            owner,key=label(args,'browse'),label(args,'lease')
            assert owner is not None and key is not None and key!=id
            leases.mkdir(exist_ok=True)
            (leases/f'{owner}.{key}').touch(exist_ok=False)
            print(key);sys.exit(0)
        assert '-i' in args and args[-3:]==['--workdir=/data','--entrypoint=/usr/local/bin/hd-browse',image]
    else:
        assert len(args)==5 and args[:3]==['exec','-i','--workdir=/data'] and args[-1]=='/usr/local/bin/hd-browse'
        assert re.fullmatch('[0-9a-f]{64}',args[3]) and len(lease_files(key=args[3]))==1
    helper=os.environ['BROWSE_FIXTURE_HELPER']
    os.chdir(fixture/'volume')
    os.execv(helper,[helper])
else:sys.exit(42)
'''


def tar(path, fixtures):
    with tarfile.open(path, 'w') as out:
        for name, data in fixtures:
            actual, *pax = name if isinstance(name, tuple) else (name,)
            entry = tarfile.TarInfo(actual)
            if pax:
                entry.pax_headers = {'path': pax[0]}
            if data is None:
                entry.type = tarfile.DIRTYPE
                out.addfile(entry)
            elif isinstance(data, str):
                entry.type = tarfile.SYMTYPE
                entry.linkname = data
                out.addfile(entry)
            else:
                entry.size = len(data)
                out.addfile(entry, io.BytesIO(data))


@contextlib.contextmanager
def fixture():
    volume = c.root / 'volume'
    volume.mkdir()
    (volume / 'outside-link').symlink_to(c.root)
    (c.root / 'not-volume').write_bytes(b'outside')
    os.mkfifo(volume / 'pipe')
    with open(os.fsencode(volume) + b'/\xff', 'wb') as f:
        f.write(b'odd\n')
    shim = c.root / 'docker'
    python = shutil.which('python3')
    shim.write_text(f'#!{python}\n' + SHIM)
    shim.chmod(0o700)
    c.sock = c.root / 'inventory.sock'
    original_query = b.query
    query = lambda path, source=TARGET, **extra: original_query(path, source, **extra)
    with patch.object(b, 'target', TARGET), patch.object(b, 'query', query), patch.dict(os.environ, PATH=f'{c.root}:' + os.environ['PATH'],
            BROWSE_FIXTURE_HELPER=str(HELPER)), Fake(str(c.sock), Engine) as engine:
        engine.rows = []
        engine.seen = []
        thread = threading.Thread(target=engine.serve_forever, daemon=True)
        thread.start()
        try:
            yield volume
        finally:
            engine.shutdown()
            thread.join()


def exercise():
    with fixture() as volume:
        with check('permission gate, binary names, no-follow, byte-order pagination'):
            many = volume / 'many'
            many.mkdir()
            for i in range(20000):
                (many / f'{i:05}').touch()
            edition = 'unicode-🦀-\u00a0-\u200b-\\'
            stamp = volume / edition
            stamp.write_bytes(b'utf8')
            os.utime(stamp, ns=(-1_250_000_001,-1_250_000_001))
            s = stamp.stat()
            expected = hashlib.sha256(str((s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns,
                                           s.st_mode,s.st_uid,s.st_gid)).encode()).hexdigest()
            with c.server('--allow-actions'):
                b.read('ls', status=403, source=TARGET)
            with c.server(*b.opts):
                rows = b.read('ls', source=TARGET)
                require(rows['writable'] and rows['in_use'], 'missing volume status')
                odd = next(row for row in rows['entries'] if base64.b64decode(row['id']) == b'\xff')
                require(odd['name'] == r'\xff', 'lost raw filename')
                utf8 = next(row for row in rows['entries'] if base64.b64decode(row['id']) == edition.encode())
                require(utf8['name'] == r'unicode-🦀-\xa0-\u200b-\\' and utf8['changed'] == int(s.st_mtime)
                        and utf8['version'] == expected, 'display or snapshot compatibility')
                with b.download(b'/\xff', TARGET) as f:
                    require(f.read() == b'odd\n', 'raw file download')
                for path in ['/pipe', '/outside-link', '/outside-link/not-volume']:
                    b.read('cat', path, 409, TARGET)
                for path in ['/../not-volume', '//many', '/many/./00000', '/null\0byte']:
                    b.read('cat', path, 400, TARGET)
                first = b.read('ls', '/many', source=TARGET)
                last = b.read('ls', '/many', source=TARGET, page=199)
                beyond = b.read('ls', '/many', source=TARGET, page=1000000)
                require(first['total'] == 20000 and first['entries'][0]['name'] == '00000' and
                        last['entries'][-1]['name'] == '19999' and beyond['entries'] == [], 'pagination')
        with check('HTTP jobs and transfers: replacement, versions, rename, confirmed removal, gzip'):
            with c.server(*b.opts):
                require(b.change('mkdir', '/work'), 'mkdir failed')
                require(b.change('put', '/work/empty'), 'empty put failed')
                b.send('/work/file', b'old')
                (volume / 'work' / 'file').chmod(0o604)
                os.setxattr(volume / 'work' / 'file', 'user.fixture', b'metadata')
                old = b.read('cat', '/work/file', source=TARGET)
                b.send('/work/file', b'new', version=old['version'])
                b.send('/work/file', b'stale', 409, version=old['version'])
                current = b.read('cat', '/work/file', source=TARGET)
                require(current['text'] == 'new' and old['version'] != current['version'], 'stale upload published')
                require(not b.change('mv', '/work/file', dest=b.ident('/work/empty'), version=current['version']), 'overwrite rename')
                require(not b.change('mv', '/work/file', dest=b.ident('/other'), version=current['version']), 'cross-directory rename')
                require(b.change('mv', '/work/file', dest=b.ident('/work/moved'), version=current['version']), 'rename')
                moved = volume / 'work' / 'moved'
                require(os.getxattr(moved, 'user.fixture') == b'metadata' and moved.stat().st_mode & 0o777 == 0o604, 'lost metadata')
                (volume / 'work' / 'link').symlink_to(c.root / 'not-volume')
                with b.download('/work', TARGET) as f, tarfile.open(fileobj=io.BytesIO(f.read()), mode='r:gz') as arc:
                    require(arc.extractfile('moved').read() == b'new' and arc.getmember('link').issym(), 'folder export')
                count = b.read('count', '/work', source=TARGET)
                require(count['count'] == 3 and not b.change('rm', '/work', version=count['version']), 'missing confirmation accepted')
                require(b.change('rm', '/work', version=count['version'], confirm='delete') and not moved.exists(), 'confirmed removal')
                require((c.root / 'not-volume').read_bytes() == b'outside', 'followed removed symlink')
        with check('upload refuses privilege, inherited ACL and partial bytes; binary and UTF-8 limits'):
            acl = struct.pack('<I', 2) + b''.join(struct.pack('<HHI', tag, bits, uid) for tag, bits, uid in
                [(1, 7, 0xffffffff), (2, 4, 1234), (4, 0, 0xffffffff), (16, 4, 0xffffffff), (32, 0, 0xffffffff)])
            protected = volume / 'protected'
            protected.write_bytes(b'intact')
            protected.chmod(0o4640)
            (volume / 'default').mkdir()
            os.setxattr(volume / 'default', 'system.posix_acl_default', acl)
            with c.server(*b.opts):
                old = b.read('cat', '/protected', source=TARGET)
                require('setuid' in b.send('/protected', b'x', 409, version=old['version'])['error'], 'setuid accepted')
                require('access controls' in b.send('/default/new', b'x', 409)['error'], 'default ACL accepted')
                require(protected.read_bytes() == b'intact' and not list((volume / 'default').iterdir()), 'refused upload published')
                with c.connect() as sock:
                    url = '/api/transfer/browse' + b.query('/partial', TARGET)
                    sock.sendall((f'POST {url} HTTP/1.1\r\nHost: {c.host}\r\nAuthorization: Bearer {c.token}\r\n'
                                  'X-Hemodock: 1\r\nContent-Type: application/octet-stream\r\nContent-Length: 8000\r\n\r\nx').encode())
                    sock.shutdown(1)
                    b.transfer.response(sock, 400).read()
                b.transfer.settled()
                require(not (volume / 'partial').exists(), 'partial upload published')
                (volume / 'swap').mkdir()
                conn = http.client.HTTPConnection(c.host, timeout=15)
                try:
                    conn.putrequest('POST', '/api/transfer/browse' + b.query('/swap/value', TARGET))
                    for key, value in [('Content-Length','4'), ('Content-Type','application/octet-stream'),
                                       ('Authorization','Bearer '+c.token), ('X-Hemodock','1')]:
                        conn.putheader(key, value)
                    conn.endheaders(); conn.send(b'ab')
                    (volume / 'swap').rename(volume / 'old-swap')
                    (volume / 'swap').symlink_to(c.root)
                    conn.send(b'cd')
                    response = conn.getresponse()
                    require(response.status == 409, 'swap symlink accepted')
                    response.read()
                finally:
                    conn.close()
                b.transfer.settled()
                require(not (c.root / 'value').exists(), 'swap escaped volume')
                payload = b'\x00\xff' * (5 * 1024 * 1024)
                b.send('/binary', payload)
                b.read('cat', '/binary', 409, TARGET)
                with b.download('/binary', TARGET) as f:
                    require(hashlib.sha256(f.read()).digest() == hashlib.sha256(payload).digest(), 'binary transfer differs')
                require(not list(volume.glob('.hemodock-*')), 'scratch file leaked')
        with check('container archive read, filtering and exit status with no extraction'):
            tar(c.root / 'sample.tar', [('sample', b'container text')])
            tar(c.root / 'dir.tar', [('dir', None), (('untrusted-header', 'dir/z'), b'csv'), ('dir/link', '../outside'),
                                   ('dir/sub', None), ('dir/sub/child', b'nested'), ('outside', b'wrong root')])
            tar(c.root / 'bad.tar', [('dir', None), ('dir/../bad', b'traversal')])
            with c.server(*b.opts):
                require(b.read('cat', '/sample', source=CONTAINER)['text'] == 'container text', 'container cat')
                listing = b.read('ls', '/dir', source=CONTAINER)
                require([row['name'] for row in listing['entries']] == ['link', 'sub', 'z'], 'tar listing or sorting')
                b.read('ls', '/incomplete', 409, CONTAINER)
                with b.download('/incomplete', CONTAINER) as f:
                    try:
                        f.read()
                    except http.client.IncompleteRead:
                        pass
                    else:
                        raise AssertionError('failed Engine completed HTTP chunks')
                with b.download('/dir', CONTAINER) as f, tarfile.open(fileobj=io.BytesIO(f.read()), mode='r:gz') as arc:
                    require(set(arc.getnames()) == {'z','link','sub','sub/child'} and
                            arc.extractfile('sub/child').read() == b'nested' and arc.getmember('link').issym(), 'tar forwarding')
            b.cmd('get', CONTAINER, '/bad', ok=False)
            b.cmd('put', CONTAINER, '/sample', stdin=b'no', ok=False)
            require(not (c.root / 'bad').exists() and not (volume / 'sample').exists(), 'container archive wrote to disk')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit(f'usage: {sys.argv[0]} PATH_TO_HEMODOCK PATH_TO_HD_BROWSE')
    HELPER = Path(sys.argv.pop()).resolve(strict=True)
    require(os.access(HELPER, os.X_OK), 'hd-browse is not executable')
    c.main(exercise)
