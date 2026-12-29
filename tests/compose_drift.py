"""Use real Compose config on fictional files and a read-only fake Docker socket."""
import json
import os
import shutil
import subprocess
import sys
import threading
import time

import common as c
from common import check, require
from hostile import Engine, Fake


def append_project(rows, folder, name, files, labels, env=()):
    for service, digest, oneoff in labels:
        row_id = f'{len(rows) + 1:064x}'
        metadata = dict(project=name, service=service, **{
            'project.working_dir': str(folder), 'project.config_files': ','.join(map(str, files)),
            'config-hash': digest, 'oneoff': str(oneoff),
        })
        if env:
            metadata['project.environment_file'] = ','.join(map(str, env))
        rows.append(dict(Id=row_id, Names=[f'/{name}-{len(rows)}'], Created=1, Image='fixture',
                         ImageID='sha256:'+'f'*64, State='exited', Status='Exited (0)',
                         Labels={f'com.docker.compose.{k}': v for k, v in metadata.items()}))


def args(folder, name, files, env=()):
    return ['compose', '-p', name, '--project-directory', str(folder),
            *(arg for p in env for arg in ('--env-file', str(p))),
            *(arg for p in files for arg in ('-f', str(p))), 'config', '--hash', '*']


class DriftEngine(Engine):
    def handle(self):
        if self.rfile.peek(256).startswith(b'GET /info '):
            self.rfile.readline()
            while self.rfile.readline() not in (b'', b'\r\n'):
                pass
            body = b'{"ServerVersion":"fixture","NCPU":1,"MemTotal":123}'
            self.wfile.write(b'HTTP/1.0 200 OK\r\nContent-Length: '+str(len(body)).encode()+b'\r\n\r\n'+body)
        else:
            super().handle()


def run():
    docker = shutil.which('docker')
    require(docker is not None, 'Compose v2 plugin required')
    c.sock = c.root / 'engine.sock'
    bindir = c.root / 'bin'
    bindir.mkdir()
    ledger = c.root / 'calls'
    guard = bindir / 'docker'
    guard.write_text('#!'+sys.executable+'\n'+f'''
import json, os, sys, time
a = sys.argv[1:]
if (a[:2] != ['compose', '-p'] or a[-3:] != ['config', '--hash', '*']
        or os.environ.get('DOCKER_HOST') != {f'unix://{c.sock}'!r}):
    sys.exit(1)
with open({str(ledger)!r}, 'a') as f:
    f.write(json.dumps([os.getcwd(), a])+'\\n')
if a[2] == 'slow':
    time.sleep(30)
    sys.exit(0)
if a[2] == 'noisy':
    print('app ' + 'f'*64, flush=True)
    print({c.marker!r}, file=sys.stderr)
    print(' '*300000)
    sys.exit(0)
if a[2] == 'failed':
    print('app ' + 'f'*64)
    print({c.marker!r}, file=sys.stderr)
    sys.exit(1)
os.execv({docker!r}, [{docker!r}, *a])
''')
    guard.chmod(0o700)
    os.environ['PATH'] = str(bindir) + os.pathsep + os.environ['PATH']
    os.environ['DOCKER_CONFIG'] = str(c.root/'docker-config')
    env_dir = c.root/'project with space'
    env_dir.mkdir()
    first, last, levels, override = (env_dir/n for n in ('first.env','last.env','base.yml','override.yml'))
    first.write_text('VALUE=initial\n')
    last.write_text(f'VALUE={c.marker}\n')
    (env_dir/'.env').write_text('VALUE=default\n')
    (env_dir/'service.env').write_text('SERVICE_VALUE=local\n')
    levels.write_text('services:\n  app:\n    image: busybox\n    env_file: ./service.env\n    environment:\n      FIELD: ${VALUE:?unset}\n  db:\n    image: postgres\n')
    override.write_text('services:\n  app:\n    command: ["sleep", "30"]\n')
    os.utime(override, (2000000000, 2000000000))
    files, env = [levels, override], [first, last]

    def hashes(name, env_files=env):
        call = subprocess.run([docker, *args(env_dir, name, files, env_files)], cwd=env_dir,
                              capture_output=True, check=True, timeout=5,
                              env=dict(os.environ, DOCKER_HOST=f'unix://{c.sock}'))
        return dict(line.split() for line in call.stdout.decode().splitlines())

    rows = []
    live = hashes('match')
    append_project(rows, env_dir, 'match', files, [('app', live['app'], False),
                  ('app', live['app'], False), ('db', live['db'], False), ('app', '0'*64, True)], env)
    default = hashes('default', [])
    append_project(rows, env_dir, 'default', files, [('app', default['app'], False)])
    before = hashes('changed')
    second_override = env_dir/'second.yml'
    second_override.write_text('services:\n  app:\n    command: ["sleep", "31"]\n')
    os.utime(second_override, (1, 1))
    append_project(rows, env_dir, 'changed', [levels, second_override],
                   [('app', before['app'], False), ('db', before['db'], False)], env)
    append_project(rows, env_dir, 'incomplete', files, [('unknown_service', 'f'*64, False)], env)
    append_project(rows, env_dir, 'replicas', files, [('app', 'a'*64, False), ('app', 'b'*64, False)], env)
    append_project(rows, env_dir, 'labels', files, [('app','a'*64,False)], env)
    append_project(rows, env_dir, 'labels', [levels], [('db','b'*64,False)], env)
    unmanaged = env_dir/'import.yml'
    unmanaged.write_text('include: [https://example.invalid/compose.yml]\nservices: {}\n')
    append_project(rows, env_dir, 'import', [unmanaged], [('app', 'f'*64, False)])
    (env_dir/'outside.env').symlink_to(c.root/'outside.env')
    (c.root/'outside.env').write_text('VALUE=outside\n')
    os.mkfifo(env_dir/'pipe.env')
    refusals = {
        'extends': '    extends: {file: https://example.invalid/compose.yml, service: app}',
        'label': '    label_file: other.labels',
        'dynamic': '    env_file: ${SERVICE_FILE}',
        'outside': '    env_file: outside.env',
        'pipe': '    env_file: pipe.env',
        'invalid': '    env_file: [',
    }
    for name, rule in refusals.items():
        unsafe = env_dir/(name + '.yml')
        unsafe.write_text(f'services:\n  app:\n    image: busybox\n{rule}\n')
        append_project(rows, env_dir, name, [unsafe], [('app', 'f'*64, False)])
    for name in ('slow', 'noisy', 'failed'):
        append_project(rows, env_dir, name, files, [('app', 'f'*64, False)], env)
    expect_calls = {'match','changed','default','incomplete','slow','noisy','failed'}

    def calls():
        return [json.loads(line) for line in ledger.read_text().splitlines()] if ledger.exists() else []

    def states():
        return {row['name']: row['drift'] for row in c.api('overview')['stacks']}

    with Fake(str(c.sock), DriftEngine) as engine:
        engine.rows, engine.seen = rows, []
        thread = threading.Thread(target=engine.serve_forever, daemon=True)
        thread.start()
        try:
            with c.server():
                with check('first overview is fast and metadata checks remain available'):
                    now = time.monotonic()
                    pending = states()
                    require(time.monotonic() - now < 1, 'overview waited for Compose')
                    require(pending['match'] == 'unknown', 'unverified first view claimed a match')
                    require(pending['replicas'] == 'replica configurations differ', 'missed replica drift')
                    require(pending['labels'] == 'conflicting project labels', 'missed label conflict')
                with check('real Compose hashes match touched overrides and detect changed service'):
                    until = time.monotonic() + 12
                    while time.monotonic() < until and not any(a[2] == 'slow' for _, a in calls()):
                        time.sleep(.05)
                    require(time.monotonic() < until, 'slow Compose command was not reached')
                    c.request('/health', auth=False, timeout=.7)
                    while time.monotonic() < until:
                        observed = states()
                        if observed['match'] != 'unknown':
                            break
                        time.sleep(.1)
                    require(observed['match'] == 'none observed', 'matching project was not verified')
                    require(observed['changed'] == 'configuration differs for app', 'changed service was not detected')
                    require(observed['default'] == 'none observed', 'default and service env files not resolved')
                    for name in ('import','incomplete','slow','noisy','failed', *refusals):
                        require(observed[name] == 'unknown', f'{name} claimed a verified result')
                with check('single background scan with exact Compose argv and no daemon mutations'):
                    for _ in range(4):
                        states()
                    actual = calls()
                    require(len(actual) == len(expect_calls) and {a[2] for _, a in actual} == expect_calls,
                            'duplicate process, remote import, or missing hash call')
                    require([cwd for cwd, a in actual if a[2] == 'match' and a == args(env_dir,'match',files,env)] == [str(env_dir)],
                            'wrong cwd, file order, env order or hash mode')
                    require(all(verb == 'GET' for verb, *_ in engine.seen), 'unexpected daemon mutation')
                with check('changed container inventory invalidates an otherwise fresh cache'):
                    engine.rows = [dict(r, Id='e'*64) if r is rows[0] else r for r in rows]
                    require(states()['match'] == 'unknown', 'stale observation applied to new inventory')
                with check('SSH collector does not run Compose against paths from labels'):
                    snapshot = json.loads(c.cli('server','collect').stdout)
                    group = next(g for g in snapshot['stacks'] if g['name'] == 'match')
                    require(group['files'] == [] and group['directory'] is None and group['drift'] == 'unknown',
                            'remote paths were used or exposed')
                    require(len(calls()) == len(expect_calls), 'remote collector ran Compose')
                with check('ambient unlabelled Compose environment paths are unverified'):
                    engine.rows = [r for r in rows if r['Labels']['com.docker.compose.project'] == 'default']
                    os.environ['COMPOSE_ENV_FILES'] = str(c.root/'outside.env')
                    try:
                        require(json.loads(c.cli('server','compose-drift').stdout) == {},
                                'ambient fallback environment path was used')
                    finally:
                        del os.environ['COMPOSE_ENV_FILES']
                    require(len(calls()) == len(expect_calls), 'ambient environment launched Compose')
        finally:
            engine.shutdown()
            thread.join()


if __name__ == '__main__':
    c.main(run)
