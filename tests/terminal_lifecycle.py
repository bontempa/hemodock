#!/usr/bin/env python3
"""Deterministic shutdown-lifecycle regression for the real HemoDock bridge/CLI entry.

This test never talks to a real Docker Engine, never executes hd-terminal/hd-browse,
and never signals a real target process. It runs only the supplied HemoDock binary
with `--socket <private fake Unix socket>` and a fake Engine that projects synthetic
PID rows. Use only on a local test binary:

    python3 tests/terminal_lifecycle.py /path/to/hemodock

The timing gates are explicit events/select gates in the fake Engine; durations are
only used to cross the fixed HemoDock deadlines with margin.
"""
import contextlib
import json
import os
import re
import select
import signal
import socket
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

CID = 'be' * 32
IMAGE = 'sha256:' + 'ab' * 32
STALL_PEER_ID = 'd1' * 32
NEW_PEER_ID = 'e2' * 32
NAME = 'fixture-terminal'
USER = '1001'
UPGRADE = b'HTTP/1.1 101 UPGRADED\r\nConnection: Upgrade\r\nUpgrade: tcp\r\n\r\n'
MARKER = re.compile(r'^HD_SESSION=([0-9a-f]{64})$')


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def frame(payload):
    return struct.pack('>BxxxI', 1, len(payload)) + payload


class Helper:
    def __init__(self, hid, name, marker, pids, index, cleanup=''):
        self.id = hid
        self.name = name
        self.marker = marker
        self.pids = pids
        self.index = index
        self.cleanup = cleanup
        self.started = threading.Event()
        self.completed = threading.Event()
        self.deleted = False
        self.selection = None


class Engine(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def __init__(self, path, config):
        super().__init__(str(path), Handler)
        self.config = config
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.helpers = {}
        self.by_name = {}
        self.creates = 0
        self.deletes = []
        self.delete_requests = []
        self.selections = {}
        self.selection_lines = []
        self.target_execs = {}
        self.start_release_at = None
        self.list_calls = 0
        self.stall_hits = 0
        self.stall_peer_removed = False
        self.new_peer_present = False
        self.errors = []
        self.markers = []

    def helper(self, key):
        with self.lock:
            if key in self.helpers:
                return self.helpers[key]
            return self.by_name.get(key)

    def reply_error(self, message):
        with self.lock:
            self.errors.append(message)


class Config:
    def __init__(self, start_delay=0.0, create_response_delay=0.0, final_list_delay=0.0,
                 cleanup_delay=0.0, candidate_mode='', include_helpers=False,
                 peer_stall_delay=0.0, peer_stall_vanish=False,
                 peer_stall_vanish_on_reconcile=False, peer_stall_new_join=False,
                 peer_stall_after_creates=1, fresh_mode='', binding_swap_after_stall=False):
        self.start_delay = start_delay
        self.create_response_delay = create_response_delay
        self.final_list_delay = final_list_delay
        self.cleanup_delay = cleanup_delay
        self.candidate_mode = candidate_mode
        self.include_helpers = include_helpers
        self.peer_stall_delay = peer_stall_delay
        self.peer_stall_vanish = peer_stall_vanish
        self.peer_stall_vanish_on_reconcile = peer_stall_vanish_on_reconcile
        self.peer_stall_new_join = peer_stall_new_join
        self.peer_stall_after_creates = peer_stall_after_creates
        self.fresh_mode = fresh_mode
        self.binding_swap_after_stall = binding_swap_after_stall


class Handler(socketserver.StreamRequestHandler):
    def reply(self, code, obj=None):
        body = b'' if obj is None else json.dumps(obj).encode()
        try:
            self.wfile.write(f'HTTP/1.0 {code} Reply\r\nContent-Length: {len(body)}\r\n\r\n'.encode() + body)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def wait_until_or_closed(self, deadline):
        """Wait for a monotonic deadline; return False when the client closes early."""
        sock = self.connection
        while not self.server.stop.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return True
            try:
                readable, _, _ = select.select([sock], [], [], min(remaining, 0.05))
            except (OSError, ValueError):
                return False
            if not readable:
                continue
            try:
                data = sock.recv(1, socket.MSG_PEEK)
            except (BlockingIOError, InterruptedError):
                continue
            except OSError:
                return False
            if not data:
                return False
        return False

    def wait_event_or_closed(self, event, timeout):
        deadline = time.monotonic() + timeout
        while not self.server.stop.is_set():
            if event.is_set():
                return True
            if time.monotonic() >= deadline:
                return False
            if not self.wait_until_or_closed(time.monotonic() + 0.05):
                return False
        return False

    def wait_selection(self, helper, timeout):
        deadline = time.monotonic() + timeout
        while not self.server.stop.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            try:
                readable, _, _ = select.select([self.connection], [], [], remaining)
            except (OSError, ValueError):
                return None
            if not readable:
                return None
            try:
                data = self.connection.recv(65536, socket.MSG_PEEK)
            except OSError:
                return None
            if not data:
                return None
            try:
                line = self.rfile.readline()
            except OSError:
                return None
            return line if line else None
        return None

    def handle(self):
        try:
            self.handle_request()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # keep fixture failures visible to the test
            self.server.reply_error(f'{type(exc).__name__}: {exc}')
            helper = getattr(self, 'helper', None)
            if helper is not None:
                helper.completed.set()

    def handle_request(self):
        engine = self.server
        first = self.rfile.readline()
        if not first:
            return
        method, raw_path, _ = first.decode().split()
        headers = {}
        while True:
            line = self.rfile.readline()
            if line in (b'\r\n', b'', b'\n'):
                break
            k, v = line.decode().split(':', 1)
            headers[k.lower()] = v.strip()
        body = self.rfile.read(int(headers.get('content-length', 0)))
        parsed = urllib.parse.urlsplit(raw_path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        if method == 'GET':
            return self.get(path, query)
        if method == 'DELETE':
            return self.delete(path, query)
        require(method == 'POST', 'unexpected Engine method ' + method)
        return self.post(path, query, body)

    def get(self, path, query):
        engine = self.server
        if path == '/containers/json':
            filters = query.get('filters', [])
            if query.get('all') == ['1'] and filters:
                parsed_filters = json.loads(filters[0])
                labels = parsed_filters.get('label', [])
                token = ''
                for item in labels:
                    prefix = 'io.hemodock.terminal.cleanup='
                    if item.startswith(prefix):
                        token = item[len(prefix):]
                rows = []
                if token:
                    with engine.lock:
                        rows = [{'Id': h.id} for h in engine.helpers.values()
                                if h.cleanup == token and not h.deleted]
                return self.reply(200, rows)
            if query.get('all') == ['1']:
                rows = [{'Id': CID, 'Names': ['/' + NAME], 'State': 'running', 'Status': 'Up',
                         'Image': 'fixture', 'ImageID': 'sha256:' + CID, 'Created': 1}]
                return self.reply(200, rows)
            with engine.lock:
                engine.list_calls += 1
                call = engine.list_calls
                # Model actual Docker: the running list always includes the
                # target and every live helper (including the requester's own).
                helper_rows = [{'Id': h.id} for h in engine.helpers.values() if not h.deleted]
                stall_visible = (engine.config.peer_stall_delay > 0 and
                                 engine.creates >= engine.config.peer_stall_after_creates and
                                 not engine.stall_peer_removed and
                                 not (engine.config.peer_stall_vanish_on_reconcile and engine.stall_hits > 0))
                new_visible = engine.new_peer_present
            if engine.config.final_list_delay and call >= 2:
                if not self.wait_until_or_closed(time.monotonic() + engine.config.final_list_delay):
                    return
            rows = [{'Id': CID, 'Names': ['/' + NAME], 'State': 'running', 'Status': 'Up',
                     'Image': 'fixture', 'ImageID': 'sha256:' + CID, 'Created': 1}]
            rows.extend(helper_rows)
            if stall_visible:
                rows.append({'Id': STALL_PEER_ID})
            if new_visible:
                rows.append({'Id': NEW_PEER_ID})
            if engine.config.fresh_mode and engine.stall_hits > 0:
                mode = engine.config.fresh_mode
                if mode == 'empty':
                    rows = []
                elif mode == 'missing-target':
                    rows = [row for row in rows if row['Id'] != CID]
                elif mode == 'missing-own':
                    helper_ids = set(engine.helpers)
                    rows = [row for row in rows if row['Id'] not in helper_ids]
                elif mode == 'duplicate-target':
                    rows.append({'Id': CID})
                elif mode == 'duplicate-own':
                    if helper_rows:
                        rows.append({'Id': helper_rows[0]['Id']})
                else:
                    raise AssertionError('unknown fresh_mode ' + mode)
            return self.reply(200, rows)
        if path == f'/containers/{CID}/json':
            with engine.lock:
                swap = engine.config.binding_swap_after_stall and engine.stall_hits > 0
            return self.reply(200, dict(
                Id=CID,
                HostConfig=dict(PidMode='', UsernsMode='', Privileged=False),
                State=dict(Running=True, Status='running', StartedAt='after' if swap else 'before'),
                Config=dict(Labels={'io.hemodock.terminal.cancel': 'disposable'})))
        match = re.fullmatch(r'/containers/([^/]+)/json', path)
        if match:
            key = urllib.parse.unquote(match.group(1))
            if key == STALL_PEER_ID and engine.config.peer_stall_delay > 0:
                with engine.lock:
                    engine.stall_hits += 1
                    if engine.config.peer_stall_new_join:
                        engine.stall_peer_removed = True
                        engine.new_peer_present = True
                    elif engine.config.peer_stall_vanish_on_reconcile:
                        engine.stall_peer_removed = True
                completed = self.wait_until_or_closed(time.monotonic() + engine.config.peer_stall_delay)
                if engine.config.peer_stall_vanish and not engine.config.peer_stall_vanish_on_reconcile:
                    with engine.lock:
                        engine.stall_peer_removed = True
                if not completed:
                    return
                if engine.config.peer_stall_vanish or engine.config.peer_stall_new_join:
                    return self.reply(404, {'message': f'No such container: {key}'})
                return self.reply(200, dict(
                    Id=STALL_PEER_ID, Image=IMAGE,
                    HostConfig=dict(PidMode='private', NetworkMode='none', IpcMode='none',
                                    CgroupnsMode='private', AutoRemove=True, Privileged=False,
                                    ReadonlyRootfs=True, CapDrop=['ALL'], SecurityOpt=['no-new-privileges']),
                    Config=dict(User='1001:1002', Entrypoint=['/usr/local/bin/hd-terminal'],
                        Cmd=['HD_SESSION=' + '0' * 64], Env=['HD_PID_NS=pid:[12345]'],
                        Labels={'io.hemodock.terminal.adapter': '1'})))
            helper = engine.helper(key)
            if helper is None or helper.deleted:
                return self.reply(404, {'message': f'No such container: {key}'})
            payload = dict(
                Id=helper.id, Image=IMAGE,
                State=dict(Running=False, Status='created'),
                HostConfig=dict(PidMode='container:' + CID, NetworkMode='none', IpcMode='none',
                                CgroupnsMode='private', AutoRemove=True, Privileged=False,
                                ReadonlyRootfs=True, CapDrop=['ALL'], SecurityOpt=['no-new-privileges']),
                Config=dict(User='1001:1002', Entrypoint=['/usr/local/bin/hd-terminal'],
                    Cmd=['HD_SESSION=' + helper.marker], Env=['HD_PID_NS=pid:[12345]'],
                    Labels={'io.hemodock.terminal.adapter': '1',
                            'io.hemodock.terminal.cleanup': helper.cleanup}))
            if engine.config.candidate_mode == 'wrong-id':
                payload['Id'] = 'cd' * 32
            elif engine.config.candidate_mode == 'wrong-owner':
                payload['Config']['Labels']['io.hemodock.terminal.adapter'] = '0'
            return self.reply(200, payload)
        if path == '/images/hemodock-helper:1/json':
            return self.reply(200, dict(Os='linux', Id=IMAGE, Config=dict(Volumes=None)))
        return self.reply(404, {'message': 'unexpected inspection: ' + path})

    def delete(self, path, query):
        engine = self.server
        match = re.fullmatch(r'/containers/([^/]+)', path)
        require(match is not None, 'unexpected DELETE path ' + path)
        key = urllib.parse.unquote(match.group(1))
        force_values = query.get('force', [])
        forced = any(v.lower() not in ('0', 'false') for v in force_values)
        with engine.lock:
            engine.delete_requests.append((key, forced))
        if engine.config.cleanup_delay:
            if not self.wait_until_or_closed(time.monotonic() + engine.config.cleanup_delay):
                return
        with engine.lock:
            engine.deletes.append((key, forced))
            helper = engine.helpers.get(key) or engine.by_name.get(key)
            if helper is None or helper.deleted:
                return self.reply(404, {'message': f'No such container: {key}'})
            helper.deleted = True
        return self.reply(204)

    def post(self, path, query, body):
        engine = self.server
        data = json.loads(body) if body else {}
        if path == '/containers/create':
            require(data.get('Image') == IMAGE and data.get('User') == '1001:1002', 'mutable image or wrong user')
            require(data.get('Entrypoint') == ['/usr/local/bin/hd-terminal'], 'bad helper entrypoint')
            require(isinstance(data.get('Cmd'), list) and len(data['Cmd']) == 1 and MARKER.fullmatch(data['Cmd'][0]),
                    'bad helper marker')
            marker = MARKER.fullmatch(data['Cmd'][0]).group(1)
            require(data.get('Env') == ['HD_PID_NS=pid:[12345]'], 'missing namespace pin')
            require(data.get('OpenStdin') and data.get('StdinOnce') and not data.get('Tty'), 'invalid helper transport')
            host = data.get('HostConfig', {})
            require(host.get('PidMode') == 'container:' + CID and host.get('NetworkMode') == 'none' and
                    host.get('IpcMode') == 'none' and host.get('CgroupnsMode') == 'private', 'excessive sharing')
            require(host.get('CapDrop') == ['ALL'] and host.get('SecurityOpt') == ['no-new-privileges'] and
                    host.get('ReadonlyRootfs') and host.get('AutoRemove'), 'unsafe sandbox')
            require(not any(host.get(k) for k in ('Privileged', 'CapAdd', 'Binds', 'VolumesFrom', 'Mounts', 'Devices')),
                    'helper not isolated')
            labels = data.get('Labels', {})
            require(labels.get('io.hemodock.terminal.adapter') == '1', 'missing adapter ownership label')
            cleanup = labels.get('io.hemodock.terminal.cleanup', '')
            require(not cleanup or re.fullmatch(r'[0-9a-f]{64}', cleanup), 'bad cleanup ownership label')
            name = query.get('name', [None])[0]
            with engine.lock:
                engine.creates += 1
                idx = engine.creates
                hid = f'{idx:064x}'
                pids = [2100 + idx * 10, 2101 + idx * 10]
                helper = Helper(hid, name or hid, marker, pids, idx, cleanup)
                engine.helpers[hid] = helper
                engine.by_name[name or hid] = helper
                engine.markers.append(marker)
                self.helper = helper
            if engine.config.create_response_delay:
                # Container exists already; response is late. The client must either
                # learn the ID or recover only a uniquely labelled candidate whose
                # immutable ID and ownership envelope independently verify before
                # deleting by immutable ID.
                if not self.wait_until_or_closed(time.monotonic() + engine.config.create_response_delay):
                    return
            return self.reply(201, {'Id': hid})
        if path == f'/containers/{CID}/exec':
            require(data.get('User') == USER, 'target exec did not preserve selected user')
            with engine.lock:
                eid = f'{len(engine.target_execs) + 1:064x}'
                engine.target_execs[eid] = data
            return self.reply(201, {'Id': eid})
        match = re.fullmatch(r'/containers/([^/]+)/attach', path)
        if match:
            require(query.get('stream') == ['1'] and query.get('stdin') == ['1'] and
                    query.get('stdout') == ['1'] and query.get('stderr') == ['0'],
                    'unexpected attach options')
            key = urllib.parse.unquote(match.group(1))
            helper = engine.helper(key)
            if helper is None or helper.deleted:
                return self.reply(404, {'message': 'No such container: ' + key})
            self.helper = helper
            self.wfile.write(UPGRADE)
            self.wfile.flush()
            if not self.wait_event_or_closed(helper.started, 30):
                helper.completed.set()
                return
            rows = ''.join(f'{pid}\tHD_SESSION={helper.marker}\n' for pid in helper.pids).encode() + b'.\n'
            payload = frame(rows[:5]) + frame(rows[5:])
            try:
                self.wfile.write(payload)
                self.wfile.flush()
            except OSError:
                helper.completed.set()
                return
            helper.selection = self.wait_selection(helper, 5.0)
            with engine.lock:
                if helper.selection:
                    engine.selections[helper.marker] = helper.selection
                    engine.selection_lines.append((helper.marker, helper.selection))
            helper.completed.set()
            return
        match = re.fullmatch(r'/containers/([^/]+)/start', path)
        if match:
            key = urllib.parse.unquote(match.group(1))
            helper = engine.helper(key)
            if helper is None or helper.deleted:
                return self.reply(404, {'message': 'No such container: ' + key})
            self.helper = helper
            with engine.lock:
                if engine.config.start_delay:
                    if engine.start_release_at is None:
                        engine.start_release_at = time.monotonic() + engine.config.start_delay
                    release = engine.start_release_at
                else:
                    release = time.monotonic()
            if not self.wait_until_or_closed(release):
                return
            if helper.deleted:
                return self.reply(404, {'message': 'No such container: ' + key})
            helper.started.set()
            return self.reply(204)
        match = re.fullmatch(r'/exec/([0-9a-f]{64})/start', path)
        if match:
            eid = match.group(1)
            with engine.lock:
                command = engine.target_execs.get(eid)
            require(command is not None, 'unknown target exec ' + eid)
            if command.get('Tty'):
                require(command.get('Cmd') == ['sleep', '120'], 'unexpected terminal exec command')
                require(command.get('AttachStdin') and not data.get('Detach'), 'unexpected terminal attach')
                self.wfile.write(UPGRADE + b'READY\n')
                self.wfile.flush()
                # Wait for the bridge to close the terminal connection; this is EOF only.
                while not engine.stop.is_set():
                    try:
                        readable, _, _ = select.select([self.connection], [], [], 0.1)
                    except (OSError, ValueError):
                        return
                    if readable:
                        try:
                            data = self.connection.recv(4096, socket.MSG_PEEK)
                        except OSError:
                            return
                        if not data:
                            return
                        engine.reply_error('cancellation injected terminal input')
                        return
                return
            args = command.get('Cmd')
            require(args == ['/bin/sh', '-c', 'id -u && id -g && readlink /proc/self/ns/pid'],
                    'unexpected target probe command')
            self.wfile.write(UPGRADE + frame(b'1001\n1002\npid:[12345]\n'))
            self.wfile.flush()
            return
        return self.reply(404, {'message': 'unexpected POST ' + path})


def launch(binary, root, state, sock):
    opt = dict(container=NAME, user=USER, command=['sleep', '120'])
    env = dict(os.environ, HEMODOCK_EXEC=json.dumps(opt))
    return subprocess.Popen([str(binary), '--state', str(state), '--socket', str(sock),
                             'exec', NAME, '--bridge'],
                            cwd=root, env=env, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def ready(p):
    require(select.select([p.stdout], [], [], 8)[0], 'terminal did not output READY')
    line = p.stdout.readline()
    require(line == b'READY\n', 'unexpected bridge output: ' + repr(line))


def wait_bridge(p, timeout):
    code = p.wait(timeout)
    require(code == 143, f'bridge exit {code}, expected 143')
    try:
        p.stdin.close()
    except OSError:
        pass


@contextlib.contextmanager
def fixture(binary, config):
    with tempfile.TemporaryDirectory(prefix='hd-ptyreg-') as d:
        root = Path(d)
        state = root / 'state'
        sock = root / 'engine.sock'
        engine = Engine(sock, config)
        thread = threading.Thread(target=engine.serve_forever, daemon=True)
        thread.start()
        try:
            yield engine, root, state, sock
        finally:
            engine.stop.set()
            engine.shutdown()
            engine.server_close()
            thread.join(5)
            if sock.exists():
                sock.unlink()
            errors = list(engine.errors)
            require(not errors, 'Engine fixture errors: ' + '; '.join(errors))


def marker_selection(engine, helper):
    with engine.lock:
        line = engine.selections.get(helper.marker)
    return line


def test_delayed_start(binary):
    with fixture(binary, Config(start_delay=5.4)) as (engine, root, state, sock):
        p = launch(binary, root, state, sock)
        try:
            ready(p)
            p.stdin.close()
            wait_bridge(p, 12)
            require(len(engine.markers) == 1, 'expected one helper create')
            helper = engine.helpers[f'{1:064x}']
            helper.completed.wait(3)
            line = marker_selection(engine, helper)
            expected = (' '.join(str(pid) for pid in helper.pids) + '\n').encode()
            require(line == expected, 'selection missing or wrong after delayed start: ' + repr(line))
            require(helper.deleted, 'helper was not deleted')
            require(all(not forced for _, forced in engine.deletes), 'force DELETE used')
        finally:
            if p.poll() is None:
                p.terminate()
                p.wait(5)


def test_concurrent_delayed_starts(binary):
    count = 8
    with fixture(binary, Config(start_delay=5.4)) as (engine, root, state, sock):
        bridges = [launch(binary, root, state, sock) for _ in range(count)]
        try:
            for p in bridges:
                ready(p)
            for p in bridges:
                p.stdin.close()
            for p in bridges:
                wait_bridge(p, 12)
            require(len(engine.markers) == count, 'expected all eight helper creates')
            by_marker = {h.marker: h for h in engine.helpers.values()}
            require(len(by_marker) == count, 'duplicate helper markers')
            for helper in by_marker.values():
                helper.completed.wait(3)
                line = marker_selection(engine, helper)
                expected = (' '.join(str(pid) for pid in helper.pids) + '\n').encode()
                require(line == expected, f'concurrent selection wrong for helper {helper.index}: ' + repr(line))
                require(helper.deleted, f'concurrent helper {helper.index} leaked')
            selected_pids = set()
            for line in engine.selections.values():
                selected_pids.update(int(x) for x in line.split())
            own_pids = {pid for h in by_marker.values() for pid in h.pids}
            require(selected_pids == own_pids, 'selection crossed marker ownership')
            require(all(not forced for _, forced in engine.deletes), 'force DELETE used')
        finally:
            for p in bridges:
                if p.poll() is None:
                    p.terminate()
                    p.wait(5)


def test_over_budget_fails_closed(binary):
    with fixture(binary, Config(start_delay=30.0)) as (engine, root, state, sock):
        p = launch(binary, root, state, sock)
        try:
            ready(p)
            started = time.monotonic()
            p.stdin.close()
            wait_bridge(p, 12)
            require(time.monotonic() - started <= 11.9, 'cleanup exceeded bounded exit window')
            require(not engine.selections, 'selection escaped an over-budget launch')
            require(engine.deletes, 'no helper cleanup attempted')
            require(all(not forced for _, forced in engine.deletes), 'force DELETE used')
        finally:
            if p.poll() is None:
                p.terminate()
                p.wait(5)


def test_final_inspection_timeout_fails_closed(binary):
    with fixture(binary, Config(final_list_delay=15.0)) as (engine, root, state, sock):
        p = launch(binary, root, state, sock)
        try:
            ready(p)
            started = time.monotonic()
            p.stdin.close()
            wait_bridge(p, 12)
            require(time.monotonic() - started <= 11.9, 'cleanup exceeded bounded exit window')
            require(not engine.selections, 'selection sent after final identity/peer inspection timed out')
            require(engine.deletes, 'no helper cleanup attempted')
            require(all(not forced for _, forced in engine.deletes), 'force DELETE used')
        finally:
            if p.poll() is None:
                p.terminate()
                p.wait(5)


def test_observed_autoremove_stall_eight(binary):
    count = 8
    with fixture(binary, Config(include_helpers=True, peer_stall_delay=1.674,
                                peer_stall_vanish=True, peer_stall_after_creates=count)) as (engine, root, state, sock):
        bridges = [launch(binary, root, state, sock) for _ in range(count)]
        try:
            for p in bridges:
                ready(p)
            started = time.monotonic()
            for p in bridges:
                p.stdin.close()
            for p in bridges:
                wait_bridge(p, 12)
            require(time.monotonic() - started <= 11.9, 'stalled-peer shutdown exceeded bridge window')
            require(len(engine.markers) == count, 'expected all eight helper creates')
            require(engine.stall_hits >= 1, 'observed 1.674 s peer stall was not exercised')
            require(len(engine.selection_lines) == count, 'duplicate or missing selections after stalled peer')
            by_marker = {h.marker: h for h in engine.helpers.values()}
            require(len(by_marker) == count, 'duplicate helper markers')
            selected_pids = set()
            for marker, line in engine.selection_lines:
                helper = by_marker.get(marker)
                require(helper is not None, 'selection for unknown helper marker')
                expected = (' '.join(str(pid) for pid in helper.pids) + '\n').encode()
                require(line == expected, 'selection crossed helper ownership after stall')
                selected_pids.update(int(x) for x in line.split())
            require(selected_pids == {pid for h in by_marker.values() for pid in h.pids},
                    'duplicate or missing pid in selections')
            for helper in by_marker.values():
                helper.completed.wait(3)
                require(helper.deleted, f'helper {helper.index} leaked after stalled peer')
            require(all(not forced for _, forced in engine.deletes), 'force DELETE used')
        finally:
            for p in bridges:
                if p.poll() is None:
                    p.terminate()
                    p.wait(5)


def test_reconcile_vanished_peer_succeeds(binary):
    with fixture(binary, Config(peer_stall_delay=5.0, peer_stall_vanish=True,
                                peer_stall_vanish_on_reconcile=True)) as (engine, root, state, sock):
        p = launch(binary, root, state, sock)
        try:
            ready(p)
            started = time.monotonic()
            p.stdin.close()
            wait_bridge(p, 12)
            require(time.monotonic() - started <= 7.9, 'reconciled cleanup exceeded 8 s bound')
            require(engine.stall_hits >= 1, 'stalled peer inspect was not exercised')
            helper = engine.helpers[f'{1:064x}']
            helper.completed.wait(3)
            line = marker_selection(engine, helper)
            expected = (' '.join(str(pid) for pid in helper.pids) + '\n').encode()
            require(line == expected, 'selection missing after proven vanished peer: ' + repr(line))
            require(len(engine.selection_lines) == 1, 'duplicate selection after reconciliation')
            require(helper.deleted, 'helper leaked after reconciled cleanup')
            require(all(not forced for _, forced in engine.deletes), 'force DELETE used')
        finally:
            if p.poll() is None:
                p.terminate()
                p.wait(5)


def test_invalid_fresh_lists_fail_closed(binary):
    for mode in ('empty', 'missing-target', 'missing-own', 'duplicate-target', 'duplicate-own'):
        with fixture(binary, Config(peer_stall_delay=5.0, peer_stall_vanish=True,
                                    peer_stall_vanish_on_reconcile=True,
                                    fresh_mode=mode)) as (engine, root, state, sock):
            p = launch(binary, root, state, sock)
            try:
                ready(p)
                started = time.monotonic()
                p.stdin.close()
                wait_bridge(p, 12)
                require(time.monotonic() - started <= 11.9, f'{mode}: cleanup exceeded bridge window')
                require(engine.stall_hits >= 1, f'{mode}: stalled peer inspect was not exercised')
                require(not engine.selections and not engine.selection_lines,
                        f'{mode}: selection sent with invalid fresh running-peer list')
                require(engine.deletes, f'{mode}: no bounded helper cleanup attempted')
                require(all(not forced for _, forced in engine.deletes), f'{mode}: force DELETE used')
            finally:
                if p.poll() is None:
                    p.terminate()
                    p.wait(5)


def test_swapped_binding_after_reconcile_fails_closed(binary):
    with fixture(binary, Config(peer_stall_delay=5.0, peer_stall_vanish=True,
                                peer_stall_vanish_on_reconcile=True,
                                binding_swap_after_stall=True)) as (engine, root, state, sock):
        p = launch(binary, root, state, sock)
        try:
            ready(p)
            started = time.monotonic()
            p.stdin.close()
            wait_bridge(p, 12)
            require(time.monotonic() - started <= 11.9, 'binding-swap cleanup exceeded bridge window')
            require(engine.stall_hits >= 1, 'stalled peer inspect was not exercised')
            require(engine.list_calls >= 3, 'fresh reconciliation list was not exercised')
            require(not engine.selections and not engine.selection_lines,
                    'selection sent after target binding changed during reconciliation')
            require(engine.deletes, 'no bounded helper cleanup attempted')
            require(all(not forced for _, forced in engine.deletes), 'force DELETE used')
        finally:
            if p.poll() is None:
                p.terminate()
                p.wait(5)


def test_hostile_slow_peer_still_listed_fails_closed(binary):
    with fixture(binary, Config(peer_stall_delay=5.0, peer_stall_vanish=False)) as (engine, root, state, sock):
        p = launch(binary, root, state, sock)
        try:
            ready(p)
            started = time.monotonic()
            p.stdin.close()
            wait_bridge(p, 12)
            require(time.monotonic() - started <= 11.9, 'hostile peer cleanup exceeded bridge window')
            require(engine.stall_hits >= 1, 'hostile slow peer was not exercised')
            require(not engine.selections and not engine.selection_lines,
                    'selection sent while slow peer remained listed')
            require(engine.deletes, 'no bounded helper cleanup attempted')
            require(all(not forced for _, forced in engine.deletes), 'force DELETE used')
        finally:
            if p.poll() is None:
                p.terminate()
                p.wait(5)


def test_new_join_during_reconcile_fails_closed(binary):
    with fixture(binary, Config(peer_stall_delay=5.0, peer_stall_new_join=True)) as (engine, root, state, sock):
        p = launch(binary, root, state, sock)
        try:
            ready(p)
            started = time.monotonic()
            p.stdin.close()
            wait_bridge(p, 12)
            require(time.monotonic() - started <= 11.9, 'new-join cleanup exceeded bridge window')
            require(engine.stall_hits >= 1, 'new-join stall was not exercised')
            require(engine.new_peer_present, 'new running peer was not introduced')
            require(not engine.selections and not engine.selection_lines,
                    'selection sent after a new peer joined during reconciliation')
            require(engine.deletes, 'no bounded helper cleanup attempted')
            require(all(not forced for _, forced in engine.deletes), 'force DELETE used')
        finally:
            if p.poll() is None:
                p.terminate()
                p.wait(5)


def test_cli_incomplete_outcome(binary):
    with fixture(binary, Config(start_delay=30.0)) as (engine, root, state, sock):
        p = subprocess.Popen([str(binary), '--state', str(state), '--socket', str(sock),
                              'exec', NAME, '--user', USER, '--', 'sleep', '120'],
                             cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE)
        try:
            ready(p)
            started = time.monotonic()
            p.send_signal(signal.SIGTERM)
            code = p.wait(8)
            err = p.stderr.read()
            require(code == 143, f'CLI exit {code}, expected 143')
            require(time.monotonic() - started <= 7.9, 'CLI cleanup exceeded 8 s bounded window')
            require(b'terminal cleanup incomplete' in err, 'missing explicit incomplete outcome: ' + repr(err))
            require(all(m.encode() not in err for m in engine.markers), 'marker exposed in diagnostic')
            require(not engine.selections, 'selection escaped over-budget CLI cleanup')
            require(all(not forced for _, forced in engine.deletes), 'force DELETE used')
        finally:
            if p.poll() is None:
                p.terminate()
                p.wait(5)


def test_cli_combined_delays(binary):
    with fixture(binary, Config(start_delay=5.4, final_list_delay=5.0, cleanup_delay=5.0)) as (engine, root, state, sock):
        p = subprocess.Popen([str(binary), '--state', str(state), '--socket', str(sock),
                              'exec', NAME, '--user', USER, '--', 'sleep', '120'],
                             cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE)
        try:
            ready(p)
            started = time.monotonic()
            p.send_signal(signal.SIGTERM)
            code = p.wait(8)
            err = p.stderr.read()
            require(code == 143, f'CLI exit {code}, expected 143')
            require(time.monotonic() - started <= 7.9, 'combined delayed CLI exceeded 8 s')
            require(b'terminal cleanup incomplete' in err, 'missing incomplete outcome: ' + repr(err))
            require(all(m.encode() not in err for m in engine.markers), 'marker exposed in diagnostic')
            require(not engine.selections, 'selection escaped combined delayed CLI cleanup')
            require(engine.delete_requests, 'no bounded helper cleanup attempted')
            require(all(not forced for _, forced in engine.delete_requests), 'force DELETE used')
        finally:
            if p.poll() is None:
                p.terminate()
                p.wait(5)


def test_bridge_combined_delays(binary):
    with fixture(binary, Config(start_delay=5.4, final_list_delay=5.0, cleanup_delay=5.0)) as (engine, root, state, sock):
        p = launch(binary, root, state, sock)
        try:
            ready(p)
            started = time.monotonic()
            p.stdin.close()
            wait_bridge(p, 12)
            require(time.monotonic() - started <= 11.9, 'combined delayed bridge exceeded 12 s')
            require(not engine.selections, 'selection escaped combined delayed bridge cleanup')
            require(engine.delete_requests, 'no bounded helper cleanup attempted')
            require(all(not forced for _, forced in engine.delete_requests), 'force DELETE used')
        finally:
            if p.poll() is None:
                p.terminate()
                p.wait(5)


def test_candidate_verification_rejects(binary):
    for mode in ('wrong-id', 'wrong-owner'):
        with fixture(binary, Config(create_response_delay=20.0, candidate_mode=mode)) as (engine, root, state, sock):
            p = launch(binary, root, state, sock)
            try:
                ready(p)
                started = time.monotonic()
                p.stdin.close()
                wait_bridge(p, 12)
                require(time.monotonic() - started <= 11.9, f'{mode} cleanup exceeded 12 s bridge window')
                require(engine.creates == 1, 'helper create was not issued')
                require(not engine.delete_requests, f'{mode}: DELETE attempted for unverified candidate')
                require(not engine.deletes, f'{mode}: DELETE completed for unverified candidate')
                helper = next(iter(engine.helpers.values()))
                require(not helper.deleted, f'{mode}: helper was deleted despite failed verification')
            finally:
                if p.poll() is None:
                    p.terminate()
                    p.wait(5)


def test_create_response_timeout_has_no_orphan(binary):
    with fixture(binary, Config(create_response_delay=20.0)) as (engine, root, state, sock):
        p = launch(binary, root, state, sock)
        try:
            ready(p)
            p.stdin.close()
            wait_bridge(p, 12)
            require(engine.creates == 1, 'helper create was not issued')
            leaked = [h.name for h in engine.helpers.values() if not h.deleted]
            require(not leaked, 'created helper leaked after create response timeout: ' + repr(leaked))
            require(engine.deletes, 'no exact helper cleanup attempted')
            helper = next(iter(engine.helpers.values()))
            require([(helper.id, False)] == engine.deletes,
                    'unknown create cleanup did not use verified immutable ID only: ' + repr(engine.deletes))
        finally:
            if p.poll() is None:
                p.terminate()
                p.wait(5)


def main():
    if len(sys.argv) != 2:
        sys.exit('usage: python3 tests/terminal_lifecycle.py PATH_TO_HEMODOCK')
    binary = Path(sys.argv[1]).resolve(strict=True)
    if not binary.is_file() or not os.access(binary, os.X_OK):
        sys.exit('expected executable HemoDock binary')
    cases = [
        ('delayed helper start still selects within bounded lifecycle', test_delayed_start),
        ('eight concurrent delayed starts each select only their own marked PIDs', test_concurrent_delayed_starts),
        ('over-budget helper launch fails closed within bounded cleanup', test_over_budget_fails_closed),
        ('timeout in final identity/peer inspection sends no selection', test_final_inspection_timeout_fails_closed),
        ('eight shutdowns survive observed 1.674 s peer inspect stall without duplicate signals', test_observed_autoremove_stall_eight),
        ('stalled peer inspect reconciles only after immutable peer vanished', test_reconcile_vanished_peer_succeeds),
        ('fresh reconciliation rejects empty, missing and duplicate target/own ids', test_invalid_fresh_lists_fail_closed),
        ('target binding change after reconciliation blocks selection', test_swapped_binding_after_reconcile_fails_closed),
        ('hostile slow peer still listed fails closed', test_hostile_slow_peer_still_listed_fails_closed),
        ('newly joined peer during reconciliation fails closed', test_new_join_during_reconcile_fails_closed),
        ('CLI reports an explicit incomplete outcome without exposing the marker', test_cli_incomplete_outcome),
        ('combined start/final-inspection delay and slow cleanup fit 8 s CLI', test_cli_combined_delays),
        ('combined start/final-inspection delay and slow cleanup fit 12 s bridge', test_bridge_combined_delays),
        ('wrong immutable ID or ownership candidate never receives DELETE', test_candidate_verification_rejects),
        ('create response timeout leaves no orphaned created helper', test_create_response_timeout_has_no_orphan),
    ]
    failed = 0
    for label, test in cases:
        try:
            test(binary)
        except Exception as exc:
            failed += 1
            print('FAIL', label, '-', str(exc), flush=True)
        else:
            print('PASS', label, flush=True)
    print(f'{len(cases) - failed} passed, {failed} failed')
    sys.exit(int(bool(failed)))


if __name__ == '__main__':
    main()
