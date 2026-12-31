"""python3 tests/servers_collect.py PATH_TO_BINARY — compiled collector against a fake threaded Unix engine."""
import json, os, socket, socketserver, subprocess, sys, threading, time
from pathlib import Path
import common as c
from common import check, require


def stats_request_id(path):
    return path.split('/')[2]


class Handler(socketserver.StreamRequestHandler):
    def send_response(self, status, data):
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        try:
            self.wfile.write(f'HTTP/1.0 {status} Reply\r\nContent-Length: {len(raw)}\r\nConnection: close\r\n\r\n'.encode() + raw)
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_WR)
            return True
        except OSError:
            return False

    def wait_closed(self):
        try:
            self.connection.settimeout(4)
            while True:
                if not self.connection.recv(4096):
                    return True
        except OSError:
            return False

    def handle(self):
        f = self.server
        is_stats = False
        sent = False
        closed = False
        try:
            line = self.rfile.readline().decode()
            if not line:
                return
            verb, path, _ = line.split()
            while self.rfile.readline() not in (b'', b'\r\n'):
                pass
            with f.lock:
                f.requests += 1
            is_stats = path.startswith('/containers/') and '/stats?' in path
            if is_stats:
                id = stats_request_id(path)
                with f.lock:
                    f.stats_total += 1
                    f.active += 1
                    if f.active > f.max_active:
                        f.max_active = f.active
                    f.stats_started.append(path)
                    delay = f.delays.get(id, 0.1)
                    failed = id == f.fail_id
                time.sleep(delay)
                if failed:
                    with f.lock:
                        f.stats_failed += 1
                        f.active -= 1
                    sent = self.send_response(500, {'message': 'fixture stats failed'})
                else:
                    i = f.index[id]
                    data = {'cpu_stats': {'cpu_usage': {'total_usage': (i + 1) * 1000}},
                            'memory_stats': {'usage': 9000, 'limit': 16384, 'stats': {'inactive_file': 1000}}}
                    with f.lock:
                        f.completion_order.append(f.names[id])
                        f.active -= 1
                    sent = self.send_response(200, data)
                if sent:
                    closed = self.wait_closed()
            else:
                if path == '/containers/json?all=1':
                    f.list_started.set()
                    if f.list_delay:
                        time.sleep(f.list_delay)
                    data = f.rows
                elif path == '/info':
                    data = {'ServerVersion': 'fixture', 'NCPU': 2, 'MemTotal': 4096}
                elif path == '/images/json':
                    data = []
                elif path == '/volumes':
                    data = {'Volumes': []}
                elif path == '/networks':
                    data = []
                else:
                    sent = self.send_response(404, {'message': 'unexpected path'})
                    closed = self.wait_closed()
                    return
                sent = self.send_response(200, data)
                if sent:
                    closed = self.wait_closed()
        except (ValueError, OSError):
            pass
        finally:
            with f.lock:
                if is_stats:
                    f.stats_connections += 1
                    if closed:
                        f.stats_closed += 1
                if closed:
                    f.closed += 1


class Fake(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


def make_fixture():
    rows, names, delays, index = [], {}, {}, {}
    for i in range(8):
        cid = f'{i + 1:064x}'
        name = f'app-{i:02d}'
        rows.append(dict(Id=cid, Names=['/' + name], Image='fixture', ImageID='sha256:' + '0' * 64,
                         State='running', Status='Up', Created=1, Mounts=[], NetworkSettings={'Networks': {}}))
        names[cid] = name
        delays[cid] = .10 + (7 - i) * .04
        index[cid] = i
    fail = f'{9:064x}'
    rows.append(dict(Id=fail, Names=['/app-fail'], Image='fixture', ImageID='sha256:' + '0' * 64,
                     State='running', Status='Up', Created=1, Mounts=[], NetworkSettings={'Networks': {}}))
    names[fail] = 'app-fail'
    delays[fail] = .12
    off = f'{10:064x}'
    rows.append(dict(Id=off, Names=['/app-off'], Image='fixture', ImageID='sha256:' + '0' * 64,
                     State='exited', Status='Exited', Created=1, Mounts=[], NetworkSettings={'Networks': {}}))
    names[off] = 'app-off'
    return rows, names, delays, index, fail


def reset(server):
    # Let handlers from the previous command finish closing before zeroing counters.
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        with server.lock:
            if getattr(server, "closed", 0) >= getattr(server, "requests", 0):
                break
        time.sleep(.01)
    with server.lock:
        server.requests = 0
        server.closed = 0
        server.stats_total = 0
        server.stats_connections = 0
        server.stats_closed = 0
        server.stats_failed = 0
        server.active = 0
        server.max_active = 0
        server.stats_started = []
        server.completion_order = []
    server.list_started.clear()


def thread_count(pid):
    try:
        return len(os.listdir(f'/proc/{pid}/task'))
    except FileNotFoundError:
        return 0


def test():
    rows, names, delays, index, fail = make_fixture()
    sock = c.root / 'collect.sock'
    server = Fake(str(sock), Handler)
    server.lock = threading.Lock()
    server.rows, server.names, server.delays, server.index, server.fail_id = rows, names, delays, index, fail
    server.list_delay = 0
    server.list_started = threading.Event()
    reset(server)
    worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .02}, daemon=True)
    worker.start()
    try:
        with check('non-collector command stays single-threaded'):
            reset(server)
            server.list_delay = .45
            p = subprocess.Popen([str(c.binary), '--state', str(c.state), '--socket', str(sock), 'ps', '--json'],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                require(server.list_started.wait(3), 'ps did not reach the fake engine')
                time.sleep(.05)
                n = thread_count(p.pid)
                require(n == 1, f'non-collector command spawned {n} threads')
                out, err = p.communicate(timeout=5)
            finally:
                if p.poll() is None:
                    p.kill(); p.wait()
            require(p.returncode == 0, 'ps command failed')
            require(isinstance(json.loads(out), list) and len(json.loads(out)) == len(rows), 'bad ps output')

        with check('compiled server collect bounds stats, preserves order, drops failures and closes sockets'):
            reset(server)
            server.list_delay = .45
            p = subprocess.Popen([str(c.binary), '--state', str(c.state), '--socket', str(sock), 'server', 'collect'],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                require(server.list_started.wait(3), 'collect did not reach the fake engine')
                time.sleep(.05)
                before = thread_count(p.pid)
                require(before == 1, f'PoolTasks spawned {before} threads before stats fork')
                deadline = time.monotonic() + 3
                started = 0
                while time.monotonic() < deadline and p.poll() is None:
                    with server.lock:
                        started = len(server.stats_started)
                    if started:
                        break
                    time.sleep(.005)
                require(started > 0, 'no stats request reached the fake engine')
                peak_threads, saw_stats = 0, False
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline and p.poll() is None:
                    n = thread_count(p.pid)
                    if n > peak_threads:
                        peak_threads = n
                    with server.lock:
                        active = server.active
                    if active > 0:
                        saw_stats = True
                    elif saw_stats:
                        break
                    time.sleep(.01)
                out, err = p.communicate(timeout=10)
            finally:
                if p.poll() is None:
                    p.kill(); p.wait()
            require(p.returncode == 0, 'collect command failed')
            require(peak_threads > 1, 'stats collection did not use worker threads')
            snap = json.loads(out)
            got = snap['counters']
            require([x['name'] for x in got] == [f'app-{i:02d}' for i in range(8)], 'stats order changed')
            require([x['usec'] for x in got] == list(range(1, 9)), 'wrong stats values')
            with server.lock:
                max_active = server.max_active
                total = server.stats_total
                failed = server.stats_failed
                order = list(server.completion_order)
                reqs = server.requests
                closed = server.closed
                stats_closed = server.stats_closed
                stats_conns = server.stats_connections
            print(f'observed stats max_active={max_active} total={total} peak_threads={peak_threads}')
            require(1 < max_active <= 4, f'expected >1 and <=4 concurrent stats requests, saw {max_active}')
            require(total == 9, f'expected 9 running stats requests, saw {total}')
            require(failed == 1, 'failure request was not observed')
            require(order and order[0] != 'app-00', 'stats completed in input order; ordering test is weak')
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                with server.lock:
                    if server.closed >= server.requests:
                        break
                time.sleep(.01)
            with server.lock:
                require(reqs == 14, f'expected 14 engine requests, saw {reqs}')
                require(stats_conns == 9 and stats_closed == 9, f'stats connections leaked: {stats_closed}/{stats_conns}')
                require(closed == reqs, f'client left connections open: {closed}/{reqs}')
    finally:
        server.shutdown()
        worker.join(timeout=5)
        try:
            sock.unlink()
        except FileNotFoundError:
            pass


if __name__ == '__main__':
    c.main(test)
