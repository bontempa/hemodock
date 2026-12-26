"""Native binary + disposable journal, independent SQLite reader and fake Engine only."""
import concurrent.futures
import contextlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import threading

import common as c
from common import check, require
from hostile import Fake, Engine, cid, name


def search(scope, query, status=200, auth=True):
    body = json.dumps(dict(scope=scope, query=query)).encode()
    return c.api('search', status, 'POST', auth, body)


def test():
    os.environ.pop('HEMODOCK_HEALTH_URL', None)
    c.sock = c.root/'fake.sock'
    c.state.mkdir(mode=0o700)
    journal, db = c.state/'history.jsonl', c.state/'history.db'
    deploy = dict(at=1, action='deploy', target='archive', kind='stack', source='web', ok=False, seconds=42)
    events = [deploy, deploy] + [dict(deploy, at=i, target='routine', ok=True) for i in range(2, 210)]
    original = ('broken\n' + ''.join(json.dumps(e)+'\n' for e in events)).encode()
    journal.touch(mode=0o600)
    journal.write_bytes(original)

    def count(n):
        with contextlib.closing(sqlite3.connect(db.as_uri()+'?mode=ro', uri=True)) as conn:
            require(conn.execute('pragma integrity_check').fetchone() == ('ok',), 'SQLite integrity')
            require(conn.execute('select count(*) from actions').fetchone() == (n,), 'wrong imported count')
            require(conn.execute('select n,total from hemodock_checkpoint_v1').fetchall() == [(journal.stat().st_size,n)], 'checkpoint')

    with check('reopen, duplicate records, invalid lines, bounded results and deep literal search'):
        require(c.listing('history') == events[:-201:-1], 'wrong window')
        count(len(events))
        require(json.loads(c.cli('history','--json','--search','ARCHIVE').stdout) == [deploy]*2, 'old actions missing')
        require(json.loads(c.cli('history','--json','--search',"%' OR 1=1 --").stdout) == [], 'query not literal')
        require(journal.read_bytes() == original, 'journal mutated')
        count(len(events))
        c.cli('ps','--search','a',code=2)
        c.cli('history','--search','a'*129,code=2)

    with Fake(str(c.sock),Engine) as engine:
        engine.seen = []
        engine.images = [dict(Id='sha256:'+cid, RepoTags=['registry/blue-whale:latest'], Created=123, Size=100)]
        engine.rows = [dict(Id=cid, Names=['/'+name], Image='fixture', ImageID='sha256:'+cid,
                            State='running', Status='Up (unhealthy)', Created=123, Ports=[], Mounts=[],
                            NetworkSettings={'Networks': {}}, Labels={'com.docker.compose.project':'lighthouse',
                            'com.docker.compose.service':'probe'})]
        thread = threading.Thread(target=engine.serve_forever, daemon=True)
        thread.start()
        try:
            with c.server():
                with check('access control, malformed requests and inventory fuzzy matches'):
                    c.api('metrics',401,auth=False)
                    c.api('metrics',405,'POST')
                    c.api('search',405)
                    search('containers','hmdpr',401,False)
                    search('volumes','a',400)
                    search('history','z'*129,400)
                    require(search('containers','hmdpr') == [name], 'container search')
                    require(search('images','blwhl') == ['sha256:'+cid], 'image search')
                    require(search('stacks','lghhs') == ['lighthouse'], 'stack search')
                    require(search('history','failed') == [deploy]*2, 'history search')
                with check('Prometheus scrape, absent samples and removed container'):
                    h, body = c.request('/api/metrics')
                    require('version=0.0.4' in h['content-type'], 'wrong exposition type')
                    for gauge in ('running','unhealthy'):
                        require(('hemodock_container_'+gauge+'{container="'+name+'"} 1').encode() in body, gauge)
                    require(b'cpu_cores{' not in body and cid.encode() not in body, 'fabricated CPU or ID leak')
                    rows, engine.rows = engine.rows, []
                    require(name.encode() not in c.request('/api/metrics')[1], 'stale labels')
                    engine.rows = rows
                if os.getenv('HEMODOCK_TEST_BROWSER'):
                    with check('browser filters through real API'):
                        subprocess.run(['node',Path(__file__).with_name('search.cjs'),c.host],input=c.token.encode(),check=True,timeout=40)
                with check('locked projection: CLI appends and HTTP reads still work'):
                    with contextlib.closing(sqlite3.connect(db)) as conn:
                        conn.execute('begin exclusive')
                        c.cli('start',name)
                        require(c.api('history')[0]['target'] == name, 'busy fallback')
                        require(search('history','archive') == [deploy]*2, 'busy search fallback')
                        conn.rollback()
                with check('concurrent CLI writers and readers, then convergence'):
                    with concurrent.futures.ThreadPoolExecutor(6) as pool:
                        futures = [pool.submit(c.cli,'start',name) for _ in range(8)]
                        futures += [pool.submit(c.listing,'history') for _ in range(4)]
                        for future in futures:
                            future.result()
                    require(len(search('history','terminal')) == 9, 'lost appends')
                    count(len(events)+9)
                    require(journal.read_bytes().startswith(original), 'old journal lost')
            with check('restart, same-size replacement, incomplete tail, rebuild and fallback'):
                with c.server():
                    require(len(search('history','terminal')) == 9, 'restart')
                    with contextlib.closing(sqlite3.connect(db)) as conn:
                        require(conn.execute('pragma journal_mode=wal').fetchone() == ('wal',), 'fixture WAL')
                        conn.execute('begin immediate')
                        conn.execute('delete from actions')
                        require(len(search('history','terminal')) == 9, 'uncommitted WAL visible')
                        conn.rollback()
                        conn.execute('delete from actions')
                        conn.commit()
                    require(len(search('history','terminal')) == 9, 'missing WAL rows not rebuilt')
                    count(len(events)+9)
                    with contextlib.closing(sqlite3.connect(db)) as conn:
                        conn.execute('pragma journal_mode=delete')
                    journal.write_bytes(original)
                    require(c.api('history') == events[:-201:-1], 'truncate')
                    journal.write_bytes(original.replace(b'archive',b'changed'))
                    require(search('history','changed') == [dict(deploy,target='changed')]*2, 'same-size replacement')
                    journal.write_text(json.dumps(deploy)[:-1])
                    require(not c.api('history'), 'partial record')
                    with journal.open('a') as f:
                        f.write('}\n')
                    require(c.api('history') == [deploy], 'completed tail')
                    count(1)
                    db.unlink()
                    require(c.api('history') == [deploy], 'missing database')
                    count(1)
                    with contextlib.closing(sqlite3.connect(db)) as conn:
                        conn.execute('delete from actions')
                        conn.commit()
                    require(c.api('history') == [deploy], 'checkpoint with missing rows')
                    count(1)
                    journal.write_text('x' * 2097153 + '\n' + json.dumps(deploy) + '\n')
                    require(search('history','archive') == [deploy], 'oversized journal scan')
                    journal.write_text(json.dumps(deploy)+'\n')
                    db.write_bytes(b'bad database')
                    require(search('history','failed') == [deploy], 'corrupt fallback')
                    db.unlink()
                    with contextlib.closing(sqlite3.connect(db)) as conn:
                        conn.execute('create table actions(other text)')
                        conn.execute("insert into actions values('unrelated')")
                        conn.commit()
                        require(c.api('history') == [deploy], 'foreign DB fallback')
                        require(conn.execute('select * from actions').fetchall() == [('unrelated',)], 'foreign DB changed')
                    db.unlink()
                    c.state.chmod(0o755)
                    require(c.api('history') == [deploy] and not db.exists(), 'shared directory')
                    c.state.chmod(0o700)
                    db.symlink_to(journal)
                    require(c.api('history') == [deploy] and journal.read_text() == json.dumps(deploy)+'\n', 'unsafe link')
        finally:
            engine.shutdown()
            thread.join()


if __name__ == '__main__':
    c.main(test)
