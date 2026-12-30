"""Run only against an empty disposable private Engine, with qualified fixtures."""
import json
import os
import secrets
import select
import subprocess
import time

import common as c
from common import check, require

A = 'hemodock-e2e-terminal-' + secrets.token_hex(4)
B = A + '-b'


def docker(*args):
    return subprocess.check_output(['docker', *args], timeout=15, text=True)


def processes(name):
    lines = docker('top', name, '-eo', 'pid,args').splitlines()[1:]
    return dict(line.strip().split(maxsplit=1) for line in lines)


def wait_for(test, seconds=8):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if test():
            return
        time.sleep(.15)
    raise AssertionError('fixture process state did not converge')


def bridge(request):
    env = dict(os.environ, HEMODOCK_EXEC=json.dumps(dict(container=A, command=request)))
    return subprocess.Popen(c.command('exec', A, '--bridge'), env=env,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def adapter(name, marker, namespace=None):
    target = docker('inspect', '-f', '{{.Id}}', name).strip()
    if namespace is None:
        namespace = docker('exec', name, 'readlink', '/proc/self/ns/pid').strip()
    return subprocess.Popen(['docker', 'run', '--pull=never', '--rm', '-i', '--network', 'none',
                             '--ipc', 'none', '--cgroupns', 'private', '--read-only', '--cap-drop', 'ALL', '--security-opt',
                             'no-new-privileges', '--pid', 'container:'+target, '--user', '0:0',
                             '-e', 'HD_PID_NS='+namespace, '--entrypoint', '/usr/local/bin/hd-terminal',
                             'hemodock-helper:1', 'HD_SESSION='+marker], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def snapshot(p, marker):
    require(select.select([p.stdout], [], [], 4)[0], 'adapter did not send a snapshot')
    line = p.stdout.readline().rstrip(b'\n').split(b'\t')
    require(len(line) == 2 and line[1] == ('HD_SESSION='+marker).encode(), 'wrong projected ownership')
    require(p.stdout.readline() == b'.\n', 'adapter returned unexpected targets')
    return line[0]


def fixture_waiter(name, marker):
    return subprocess.Popen(['docker', 'exec', '-i', '-e', 'HD_SESSION='+marker, name,
                             '/bin/sh', '-c', 'echo READY; read ignored || true'],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def test():
    # An allowance to run against live Docker must never be inferred from its URI.
    require(os.environ.get('HEMODOCK_PRIVATE_TERMINAL_FIXTURE') == '1', 'isolated Engine fixture only')
    require(not docker('ps', '-aq'), 'expected an empty private Engine')
    created = []
    try:
        for name in (A, B):
            docker('run', '--pull=never', '--network', 'none', '--cap-drop', 'ALL',
                   '--security-opt', 'no-new-privileges', '--label', 'io.hemodock.terminal.cancel=disposable',
                   '-d', '--name', name, 'alpine:latest', 'sleep', '300')
            created.append(name)
        with check('cancel one marked job and preserve unrelated jobs in both namespaces'):
            docker('exec', '-d', '-e', 'HD_SESSION=other', A, 'sleep', '241')
            docker('exec', '-d', '-e', 'HD_SESSION=other', B, 'sleep', '242')
            wait_for(lambda: len(processes(A)) == len(processes(B)) == 2)
            before_a, before_b = processes(A), processes(B)
            with bridge(['/bin/sh', '-c', 'printf "READY\\n"; exec sleep 243']) as p:
                try:
                    require(select.select([p.stdout], [], [], 8)[0], 'terminal not opened')
                    require(p.stdout.readline().strip() == b'READY', 'terminal command did not start')
                    wait_for(lambda: any('243' in cmd for cmd in processes(A).values()))
                    p.stdin.close()
                    require(p.wait(10) == 143, 'cancellation status changed')
                    wait_for(lambda: processes(A) == before_a)
                    require(processes(B) == before_b, 'other namespace changed')
                    require(set(docker('ps', '-aq').split()) == {docker('inspect', '-f', '{{.Id}}', name).strip()[:12]
                                                                for name in (A, B)}, 'helper leaked')
                finally:
                    if p.poll() is None:
                        p.terminate()
                        p.wait(10)
        with check('native adapter rejects a mixed owned and unowned selection before signaling'):
            marker = secrets.token_hex(32)
            docker('exec', '-d', '-e', 'HD_SESSION='+marker, A, 'sleep', '244')
            wait_for(lambda: any('244' in cmd for cmd in processes(A).values()))
            before = processes(A)
            with adapter(A, marker) as p:
                key = snapshot(p, marker)
                p.stdin.write(key+b' 1\n')
                p.stdin.close()
                require(p.wait(7) != 0, 'invalid selection accepted')
            require(processes(A) == before, 'the valid prefix was applied despite invalid ownership')
        with check('native adapter refuses a mismatched PID namespace pin'):
            before = processes(A)
            with adapter(A, secrets.token_hex(32), namespace='pid:[1]') as p:
                out, _ = p.communicate(timeout=7)
                require(p.returncode == 1 and not out, 'foreign namespace produced a snapshot')
            require(processes(A) == before, 'namespace refusal had a side effect')
        with check('a selection held across exit cannot hit a later marked process'):
            marker = secrets.token_hex(32)
            with fixture_waiter(B, marker) as victim:
                require(select.select([victim.stdout], [], [], 4)[0] and victim.stdout.readline() == b'READY\n',
                        'fixture job not ready')
                with adapter(B, marker) as p:
                    key = snapshot(p, marker)
                    # Closing our fixture's own stdin produces a natural exit; no input bytes or signal.
                    victim.stdin.close()
                    require(victim.wait(4) == 0, 'fixture job did not exit naturally')
                    docker('exec', '-d', '-e', 'HD_SESSION='+marker, B, 'sleep', '245')
                    wait_for(lambda: any(cmd == 'sleep 245' for cmd in processes(B).values()))
                    before = {pid: cmd for pid, cmd in processes(B).items() if cmd.startswith('sleep ')}
                    p.stdin.write(key+b'\n')
                    p.stdin.close()
                    require(p.wait(7) == 0, 'held descriptor selection was not read')
            require({pid: cmd for pid, cmd in processes(B).items() if cmd.startswith('sleep ')} == before,
                    'selection escaped the pinned snapshot')
    finally:
        for name in created:
            docker('rm', '-f', name)


if __name__ == '__main__':
    c.main(test)
