"""Black-box selection tests for hd-terminal; run as PID 1 in an isolated fixture.

From checkout (Linux):
  timeout --kill-after=3s 120s unshare --keep-caps --map-user=1001 --map-group=1001 \
    --mount --pid --fork --kill-child --mount-proc --net \
    setpriv --bounding-set=-all --inh-caps=-all --ambient-caps=-all --no-new-privs \
    env -i PATH=/usr/bin python3 -B tests/terminal_helper_native.py /abs/hd-terminal
"""
import os
import secrets
import select
import subprocess
import sys
from contextlib import ExitStack, contextmanager
from pathlib import Path


@contextmanager
def fixture(marker):
    with subprocess.Popen(['/usr/bin/sh', '-c', 'printf "READY\\n"; read unused || :'],
                          env={'HD_SESSION': marker}, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as job:
        try:
            assert select.select([job.stdout], [], [], 4)[0] and job.stdout.readline() == b'READY\n'
            yield job
        finally:
            if not job.stdin.closed:
                job.stdin.close()
            job.wait(4)


def run_helper(binary, marker, targets, reply, namespace=None, snapshot=True):
    key = 'HD_SESSION=' + marker
    env = {'HD_PID_NS': os.readlink('/proc/self/ns/pid') if namespace is None else namespace}
    with subprocess.Popen([binary, key], env=env, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as helper:
        if not snapshot:
            assert helper.communicate(timeout=7) == (b'', b'')
            return helper.returncode
        assert select.select([helper.stdout], [], [], 4)[0], 'missing snapshot'
        projected = set()
        for _ in targets:
            row = helper.stdout.readline()
            pid, sep, label = row.partition(b'\t')
            assert sep and label == key.encode() + b'\n', row
            projected.add(pid)
        assert projected == set(targets)
        assert helper.stdout.readline() == b'.\n'
        for part in reply:
            helper.stdin.write(part)
            helper.stdin.flush()
        helper.stdin.close()
        return helper.wait(7)


def test(binary):
    status = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines()
                  if ':' in line)
    if os.getpid() != 1 or status['NSpid'].split() != ['1'] or not __debug__:
        raise SystemExit('private fixture PID namespace and assertions required')
    assert os.getuid() == os.geteuid() == os.getgid() == os.getegid() == 1001
    assert status['NoNewPrivs'].strip() == '1'
    assert all(int(status[field], 16) == 0 for field in ('CapEff', 'CapPrm', 'CapBnd'))
    assert len(Path('/proc/self/uid_map').read_text().splitlines()) == 1

    marker = secrets.token_hex(32)
    with fixture(marker) as one, fixture(marker) as two, fixture(secrets.token_hex(32)) as unrelated:
        a, b, outsider = [str(p.pid).encode() for p in (one, two, unrelated)]
        targets = (a, b)
        malformed = {
            'missing newline': a,
            'empty selection': b'\n',
            'leading zero': b'0' + a + b'\n',
            'leading plus': b'+' + a + b'\n',
            'leading space': b' ' + a + b'\n',
            'trailing space': a + b' \n',
            'double separator': a + b'  ' + b + b'\n',
            'tab separator': a + b'\t' + b + b'\n',
            'carriage return': a + b'\r\n',
            'embedded NUL': a + b'\x00\n',
            'trailing frame bytes': a + b'\nx',
            'overflow after valid prefix': a + b' 2147483648\n',
            'PID 1 after valid prefix': a + b' 1\n',
            'unknown PID after valid prefix': a + b' ' + outsider + b'\n',
            'duplicate after valid prefix': a + b' ' + a + b'\n',
        }
        for name, frame in malformed.items():
            assert run_helper(binary, marker, targets, [frame]) == 1, name
            assert all(p.poll() is None for p in (one, two, unrelated)), name
            print('PASS:', name)
        assert run_helper(binary, marker, targets, [], namespace='pid:[1]', snapshot=False) == 1
        assert all(p.poll() is None for p in (one, two, unrelated))
        print('PASS: mismatched namespace')
        assert run_helper(binary, marker, targets, [b, b' ' + a + b'\n']) == 0
        assert one.wait(4) == two.wait(4) == -9
        assert unrelated.poll() is None
        print('PASS: two selected fixture targets only')
    assert unrelated.returncode == 0

    with ExitStack() as cleanup:
        gone = cleanup.enter_context(fixture(marker))
        pid = str(gone.pid).encode()
        late = []

        def stale_frame():
            # Called after the complete snapshot; the fixture child exits
            # naturally before replying. No process outside this test is used.
            gone.stdin.close()
            assert gone.wait(4) == 0
            late.append(cleanup.enter_context(fixture(marker)))
            yield pid + b'\n'

        assert run_helper(binary, marker, [pid], stale_frame()) == 0
        assert gone.poll() == 0 and late[0].poll() is None
    assert late[0].returncode == 0
    print('PASS: exited snapshot target did not signal the newcomer')


if __name__ == '__main__':
    test(sys.argv[1])
