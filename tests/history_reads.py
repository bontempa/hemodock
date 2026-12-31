"""Focused Dock history read regression: populated reads, restricted views, invalidation and corruption."""
import contextlib
import json
import sqlite3
import subprocess
import time

import common as c
from common import check, require

password = 'a long password for a test'


def searchable(e):
    result = 'skipped' if e['kind'].endswith('-skipped') else ('ok done' if e['ok'] else 'failed')
    return f"{e['target']} {e['action']} {e['kind']} {e['source']} {result} {e['at']} {e['seconds']}".lower()


def login(user, pw=password):
    body = json.dumps(dict(name=user, password=pw)).encode()
    h, data = c.request('/login', 202, 'POST', False, body)
    ticket = json.loads(data)
    for _ in range(300):
        time.sleep(.05)
        h, data = c.request('/login', (202, 204), 'POST', False, json.dumps(ticket).encode())
        if not data:
            return ['Cookie: ' + h['set-cookie'].split(';')[0]]
    raise AssertionError('sign-in did not finish')


def test():
    c.sock = c.root/'engine.sock'
    c.state.mkdir(mode=0o700)
    journal = c.state/'history.jsonl'
    events = []
    for i in range(260):
        events.append(dict(
            at=1700000000+i,
            action='deploy' if i % 5 == 0 else 'start',
            kind='stack' if i % 3 == 0 else ('container' if i % 3 == 1 else 'remote-stack'),
            target='alpha' if i % 2 == 0 else 'beta',
            ok=i % 4 != 0,
            seconds=i % 17,
            source='web' if i % 2 else 'terminal',
        ))
    # One malformed nonempty line is rejected during import without hiding valid actions.
    journal.write_text('broken\n' + '\n'.join(json.dumps(e, separators=(',', ':')) for e in events) + '\n')
    journal.chmod(0o600)

    newest = events[::-1][:200]
    restricted = [e for e in newest if e['kind'] == 'stack' and e['target'] == 'alpha']
    deploy_window = [e for e in events[::-1] if 'deploy' in searchable(e)][:200]
    restricted_deploy = [e for e in deploy_window if e['kind'] == 'stack' and e['target'] == 'alpha']

    with check('populated history projections, literal search, table and alert caller'):
        require(json.loads(c.cli('history', '--json').stdout) == newest, 'newest populated window')
        require(json.loads(c.cli('history', '--json', '--search', 'deploy').stdout) == deploy_window, 'literal search window')
        require(json.loads(c.cli('history', '--json', '--search', "%' OR 1=1 --").stdout) == [], 'literal invalid query')
        rows = c.cli('history').stdout.decode().splitlines()
        require(rows and rows[0].startswith('AT ') and len(rows) == 201, 'history table populated')
        require('alpha' in c.cli('history', '--search', 'deploy').stdout.decode(), 'history search table')
        scan = json.loads(c.cli('alert', 'scan', 'false', 'false').stdout)
        require(scan['history'] == newest, 'alert scan reused exact history events')

    with check('restricted history view filters after the newest window'):
        p = subprocess.run(c.command('user', 'add', 'lim', 'viewer', 'alpha'),
                           input=password.encode(), capture_output=True, timeout=60)
        c.safe(p.stdout + p.stderr)
        require(p.returncode == 0, 'limited user creation')
        with c.server():
            cookie = login('lim')
            body = json.dumps(dict(scope='history', query='deploy')).encode()
            got = c.api('history', auth=False, extra=cookie)
            require(got == restricted, 'restricted empty-query view')
            got = json.loads(c.request('/api/search', 200, 'POST', False, body, extra=cookie)[1])
            require(got == restricted_deploy, 'restricted search view')
            require(all(e['kind'] == 'stack' and e['target'] == 'alpha' for e in got), 'restricted leak')
            got = c.api('history', auth=False, extra=cookie)
            require(all(e['kind'] == 'stack' and e['target'] == 'alpha' for e in got), 'restricted view shape')

            # An external SQLite writer changes the exact content; both views must refresh.
            db_path = c.state/'actions.db'
            fresh = dict(at=1700009999, action='deploy', kind='stack', target='alpha', ok=True, seconds=1, source='web')
            hidden = dict(fresh, at=1700010000, target='beta', source='terminal')
            with contextlib.closing(sqlite3.connect(db_path)) as conn:
                conn.execute('INSERT INTO actions(event,terms) VALUES(?,?)',
                             (json.dumps(fresh, separators=(',', ':')), searchable(fresh)))
                conn.execute('UPDATE hemodock_v2 SET total=total+1')
                conn.commit()
            require(c.api('history')[0] == fresh, 'external writer not visible')
            require(json.loads(c.cli('history', '--json').stdout)[0] == fresh, 'CLI stale after external writer')
            got = c.api('history', auth=False, extra=cookie)
            require(got[0] == fresh and all(e['target'] == 'alpha' for e in got), 'restricted fresh view')
            with contextlib.closing(sqlite3.connect(db_path)) as conn:
                conn.execute('INSERT INTO actions(event,terms) VALUES(?,?)',
                             (json.dumps(hidden, separators=(',', ':')), searchable(hidden)))
                conn.execute('UPDATE hemodock_v2 SET total=total+1')
                conn.commit()
            require(c.api('history')[0] == hidden, 'second external writer missing')
            require(c.api('history', auth=False, extra=cookie)[0] == fresh, 'restricted leaked other stack')
            require(got[0] == fresh, 'restricted stale after external writer')

            # Tampered row content with intact counters must fail closed, not return stale output.
            with contextlib.closing(sqlite3.connect(db_path)) as conn:
                seq, original = conn.execute('SELECT seq,event FROM actions ORDER BY seq DESC LIMIT 1').fetchone()
                conn.execute('UPDATE actions SET event=? WHERE seq=?', ('{broken', seq))
                conn.commit()
            try:
                c.cli('history', '--json', code=1)
                c.api('history', 503)
                c.request('/api/history', 503, 'GET', False, extra=cookie)
            finally:
                with contextlib.closing(sqlite3.connect(db_path)) as conn:
                    conn.execute('UPDATE actions SET event=? WHERE seq=?', (original, seq))
                    conn.commit()
            require(c.api('history')[0] == hidden, 'history did not recover after restoring row')

            # Counter/schema validation still rejects mismatched totals.
            with contextlib.closing(sqlite3.connect(db_path)) as conn:
                conn.execute('UPDATE hemodock_v2 SET total=total+1')
                conn.commit()
            try:
                c.cli('history', '--json', code=1)
                c.api('history', 503)
            finally:
                with contextlib.closing(sqlite3.connect(db_path)) as conn:
                    conn.execute('UPDATE hemodock_v2 SET total=total-1')
                    conn.commit()
            require(c.api('history')[0] == hidden, 'history did not recover after restoring total')


c.main(test)
