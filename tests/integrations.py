"""Native binary + disposable journal, independent SQLite reader and fake Engine only."""
import concurrent.futures
import contextlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import threading
import time
import hashlib
import base64
import resource
import signal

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
    journal, db = c.state/'history.jsonl', c.state/'actions.db'
    deploy = dict(at=1, action='deploy', target='archive', kind='stack', source='web', ok=False, seconds=42)
    events = [deploy, deploy] + [dict(deploy, at=i, target='routine', ok=True) for i in range(2, 210)]
    original = ('broken\n' + '\n'.join(json.dumps(e) for e in events)).encode()
    journal.touch(mode=0o600)
    journal.write_bytes(original)

    with check('unsafe source, staged files, links and foreign databases refused'):
        state = c.state
        try:
            c.state = c.root/'unsafe'
            c.state.mkdir(mode=0o700)
            source = c.state/'history.jsonl'
            source.symlink_to(journal)
            c.cli('history',code=1)
            source.unlink()
            os.link(journal,source)
            c.cli('history',code=1)
            source.unlink()
            os.mkfifo(source,0o600)
            c.cli('history',code=1,timeout=3)
            source.unlink()
            source.touch(mode=0o600)
            source.chmod(0o644)
            c.cli('history',code=1)
            source.chmod(0o600)
            source.write_bytes(b'\xff')
            c.cli('history',code=1)
            source.write_bytes(original)
            staged = c.state/'actions.import'
            staged.symlink_to(journal)
            c.cli('history',code=1)
            staged.unlink()
            require(not (c.state/'actions.db').exists(), 'published unsafe migration')
            other = c.state/'actions.db'
            other.touch(mode=0o600)
            with contextlib.closing(sqlite3.connect(other)) as conn:
                conn.execute('create table unrelated(value text)')
            original_db = other.read_bytes()
            c.cli('history',code=1)
            (c.state/'actions.sealed').touch(mode=0o600)
            c.cli('history',code=1)
            require(other.read_bytes()==original_db, 'foreign DB modified')
        finally:
            c.state = state

    with check('write failure during first migration never publishes or edits source'):
        state = c.state
        def quota():
            signal.signal(signal.SIGXFSZ,signal.SIG_IGN)
            resource.setrlimit(resource.RLIMIT_FSIZE,(1024,1024))
        try:
            c.state = c.root/'quota'
            c.state.mkdir(mode=0o700)
            source = c.state/'history.jsonl'
            source.touch(mode=0o600)
            source.write_bytes(original)
            result = subprocess.run(c.command('history'),capture_output=True,preexec_fn=quota,timeout=15)
            require(result.returncode==1 and source.read_bytes()==original, 'migration failure not reported')
            require(not (c.state/'actions.db').exists() and not (c.state/'actions.sealed').exists(), 'partial cutover')
        finally:
            c.state = state

    with check('concurrent first access, obsolete index never opened'):
        old = c.state/'history.db'
        old.write_bytes(b'not authoritative')
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            results = list(pool.map(c.listing,['history']*4))
        require(all(r == events[:-201:-1] for r in results), 'first migration race')
        require(old.read_bytes()==b'not authoritative', 'modified legacy projection')

    def count(n):
        with contextlib.closing(sqlite3.connect(db.as_uri()+'?mode=ro', uri=True)) as conn:
            require(conn.execute('pragma integrity_check').fetchone() == ('ok',), 'SQLite integrity')
            require(conn.execute('select count(*) from actions').fetchone() == (n,), 'wrong imported count')
            digest = base64.b64encode(hashlib.sha256(original).digest()).decode()
            require(conn.execute('select * from hemodock_v2').fetchall() == [(len(original),digest,len(events),1,n,0)], 'checkpoint')
            require(db.stat().st_mode & 0o777 == 0o600, 'database permissions')

    with check('reopen, duplicate records, invalid lines, bounded results and deep literal search'):
        require(c.listing('history') == events[:-201:-1], 'wrong window')
        count(len(events))
        require(json.loads(c.cli('history','--json','--search','ARCHIVE').stdout) == [deploy]*2, 'old actions missing')
        require(json.loads(c.cli('history','--json','--search',"%' OR 1=1 --").stdout) == [], 'query not literal')
        require(journal.read_bytes() == original, 'journal mutated')
        count(len(events))
        c.cli('ps','--search','a',code=2)
        c.cli('history','--search','a'*129,code=2)

    class Gate(Engine):
        def handle(self):
            if self.server.mode == 'gate' and self.rfile.peek(4).startswith(b'POST'):
                self.server.entered.set()
                self.server.resume.wait(5)
            super().handle()

    with Fake(str(c.sock),Gate) as engine:
        engine.seen = []
        engine.images = [dict(Id='sha256:'+cid, RepoTags=['registry/blue-whale:latest'], Created=123, Size=100)]
        engine.rows = [dict(Id=cid, Names=['/'+name], Image='fixture', ImageID='sha256:'+cid,
                            State='running', Status='Up (unhealthy)', Created=123, Ports=[], Mounts=[],
                            NetworkSettings={'Networks': {}}, Labels={'com.docker.compose.project':'lighthouse',
                            'com.docker.compose.service':'probe'})]
        thread = threading.Thread(target=engine.serve_forever, daemon=True)
        thread.start()
        try:
            with c.server('--allow-actions'):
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
                with check('locked database fails closed for CLI, API and mutations'):
                    with contextlib.closing(sqlite3.connect(db)) as conn:
                        conn.execute('begin exclusive')
                        before = list(engine.seen)
                        c.cli('start',name,code=1)
                        require(before == engine.seen, 'action before durable reservation')
                        c.api('history',503)
                        search('history','archive',503)
                        conn.rollback()
                with check('concurrent CLI and web writers and readers'):
                    with concurrent.futures.ThreadPoolExecutor(6) as pool:
                        futures = [pool.submit(c.cli,'start',name) for _ in range(8)]
                        futures += [pool.submit(c.listing,'history') for _ in range(4)]
                        c.api('containers/'+name+'/start',202,'POST',True,b'{}')
                        for future in futures:
                            future.result()
                    for _ in range(100):
                        if c.api('job')['state'] != 'running':
                            break
                        time.sleep(.03)
                    require(c.api('job')['state'] == 'ok', 'web child')
                    require(len(search('history','terminal')) == 8, 'lost CLI appends')
                    require(len([e for e in search('history',name) if e['source']=='web']) == 1, 'lost web append')
                    count(len(events)+9)
                    require(journal.read_bytes()==original, 'old journal mutated')
                    require(not c.cli('history-pending').stdout, 'orphan reservation')
                with check('rollback export includes post-cutover events; unchanged source, no replay'):
                    exported = c.cli('history-export').stdout
                    all_rows = [json.loads(line) for line in exported.splitlines()]
                    require(all_rows[:len(events)] == events and len(all_rows) == len(events)+9, 'export')
                    require(c.api('history') == all_rows[:-201:-1], 'export order')
                    require(len([v for v in engine.seen if v[0]=='POST']) == 9, 'replayed actions')
                    state = c.state
                    try:
                        c.state = c.root/'restore'
                        c.state.mkdir(mode=0o700)
                        restored = c.state/'history.jsonl'
                        restored.touch(mode=0o600)
                        restored.write_bytes(exported)
                        require(c.cli('history-export').stdout == exported, 'rollback roundtrip')
                    finally:
                        c.state = state
            with check('restart: never refresh from a changed source or fall back to it'):
                with c.server():
                    journal.write_bytes(original.replace(b'archive',b'changed'))
                    require(search('history','archive') == [deploy]*2, 'legacy file became authoritative')
                    journal.unlink()
                    require(c.api('history') == all_rows[:-201:-1], 'source dependency')
                    journal.touch(mode=0o600)
                    journal.write_bytes(original)
                    saved = db.read_bytes()
                    with contextlib.closing(sqlite3.connect(db)) as conn:
                        conn.execute('delete from actions')
                        conn.commit()
                    c.api('history',503)
                    db.unlink()
                    c.api('history',503)
                    require(not db.exists(), 'silent reinitialization')
                    db.touch(mode=0o600)
                    db.write_bytes(b'corrupt')
                    c.api('history',503)
                    db.write_bytes(saved)
                    db.chmod(0o644)
                    c.api('history',503)
                    db.chmod(0o600)
                    c.state.chmod(0o755)
                    c.api('history',503)
                    c.state.chmod(0o700)
                    for suffix in ('-journal','-wal','-shm'):
                        side = Path(str(db)+suffix)
                        side.symlink_to(journal)
                        c.api('history',503)
                        side.unlink()
                    require(c.api('history') == all_rows[:-201:-1] and journal.read_bytes()==original, 'restored state')
            with check('failed completion, active lease, explicit recovery, no duplicate Docker action'):
                engine.mode = 'gate'
                engine.entered = threading.Event()
                engine.resume = threading.Event()
                with c.server('--allow-actions'):
                    c.api('containers/'+name+'/start',202,'POST',True,b'{}')
                    require(engine.entered.wait(3), 'worker did not reach Docker')
                    ticket = c.cli('history-pending').stdout.split()[0].decode()
                    c.cli('history-resolve',ticket,'failed',code=1)
                    c.cli('history-export',code=1)
                    with contextlib.closing(sqlite3.connect(db)) as conn:
                        conn.execute('begin exclusive')
                        engine.resume.set()
                        for _ in range(100):
                            job = c.api('job')
                            if job['state'] != 'running': break
                            time.sleep(.03)
                        require(job['state']=='failed' and 'commit uncertain' in job['output'], 'false success')
                        conn.rollback()
                engine.mode = ''
                with c.server('--allow-actions'):
                    c.api('containers/'+name+'/start',409,'POST',True,b'{}')
                    c.cli('history-resolve',ticket,'ok')
                    c.cli('history-resolve',ticket,'ok',code=1)
                    require(not c.cli('history-pending').stdout and c.api('history')[0]['ok'], 'resolution')
                    require(len([v for v in engine.seen if v[0]=='POST']) == 10, 'replayed action')
            with check('detached worker survives server exit and prevents a second web action'):
                engine.mode = 'gate'
                engine.entered.clear()
                engine.resume.clear()
                with c.server('--allow-actions'):
                    c.api('containers/'+name+'/start',202,'POST',True,b'{}')
                    require(engine.entered.wait(3), 'detached child missing')
                with c.server('--allow-actions'):
                    c.api('containers/'+name+'/start',409,'POST',True,b'{}')
                    engine.resume.set()
                    for _ in range(100):
                        if not c.cli('history-pending').stdout: break
                        time.sleep(.04)
                    require(not c.cli('history-pending').stdout, 'detached result not committed')
                    require(len([v for v in engine.seen if v[0]=='POST']) == 11, 'duplicate action')
                    count(len(events)+11)
                engine.mode = ''
            with check('journal write denied after Docker; recover without replay'):
                engine.mode = 'gate'
                engine.entered.clear()
                engine.resume.clear()
                with subprocess.Popen(c.command('start',name),stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                      restore_signals=False,cwd=c.root) as proc:
                    require(engine.entered.wait(3), 'action never reached fixture')
                    ticket = c.cli('history-pending').stdout.split()[0].decode()
                    resource.prlimit(proc.pid,resource.RLIMIT_FSIZE,(0,0))
                    engine.resume.set()
                    out,err = proc.communicate(timeout=10)
                    require(proc.returncode==1 and b'commit uncertain' in err, 'commit failure concealed')
                engine.mode = ''
                require(ticket.encode() in c.cli('history-pending').stdout, 'lost reservation')
                c.cli('history-resolve',ticket,'ok')
                require(len([v for v in engine.seen if v[0]=='POST']) == 12, 'Docker retried')
                count(len(events)+12)
            with check('failed action recorded only once'):
                c.cli('start','missing',code=1)
                require(not c.listing('history')[0]['ok'], 'failure not recorded')
                count(len(events)+13)
        finally:
            engine.shutdown()
            thread.join()


if __name__ == '__main__':
    c.main(test)
