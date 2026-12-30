"""Terminal Engine transport regression using only a disposable Unix socket."""
import contextlib
import json
import os
import re
import select
import socket
import socketserver
import struct
import subprocess
import threading

import common as c
from common import check, require

CID = 'be' * 32
PEER = 'ef' * 32
HELPER = 'cd' * 32
IMAGE = 'sha256:' + 'ab' * 32
NAME = 'fixture-terminal'
USER = '1001'
UPGRADE = b'HTTP/1.1 101 UPGRADED\r\nConnection: Upgrade\r\nUpgrade: tcp\r\n\r\n'


def frame(payload):
    return struct.pack('>BxxxI', 1, len(payload)) + payload


class Engine(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def __init__(self, path, mode, default_shell=None):
        super().__init__(str(path), Handler)
        self.calls = {}
        self.errors = []
        self.done = threading.Event()
        self.started = threading.Event()
        self.mode = mode
        self.default_shell = default_shell
        self.projected = b''
        self.selection = b''
        self.marker = b''
        self.created = False
        self.creates = 0
        self.inspect_count = 0
        self.probes = 0


class Handler(socketserver.StreamRequestHandler):
    def reply(self, code, obj=None):
        body = b'' if obj is None else json.dumps(obj).encode()
        self.wfile.write(f'HTTP/1.0 {code} Reply\r\nContent-Length: {len(body)}\r\n\r\n'.encode() + body)

    def handle(self):
        try:
            self.handle_request()
        except Exception as e:
            self.server.errors.append(str(e))
            self.server.done.set()

    def handle_request(self):
        engine = self.server
        method, path, _ = self.rfile.readline().decode().split()
        headers = {}
        while (line := self.rfile.readline()) not in (b'\r\n', b''):
            k, v = line.decode().split(':', 1)
            headers[k.lower()] = v.strip()
        body = self.rfile.read(int(headers.get('content-length', 0)))
        if method == 'GET':
            if path in ('/containers/json?all=1', '/containers/json'):
                rows = [{'Id': CID, 'Names': ['/' + NAME], 'State': 'running', 'Status': 'Up',
                         'Image': 'fixture', 'ImageID': 'sha256:' + CID, 'Created': 1}]
                if path == '/containers/json' and (engine.mode == 'incoming-share' or
                                                   (engine.mode == 'late-share' and engine.created)):
                    rows.append({'Id': PEER})
                return self.reply(200, rows)
            if path == f'/containers/{CID}/json':
                engine.inspect_count += 1
                pid = {'host': 'host', 'shared': 'container:'+PEER}.get(engine.mode, '')
                started = 'after' if engine.mode == 'restart' and engine.inspect_count > 2 else 'before'
                labels = {} if engine.mode == 'unmarked' else {'io.hemodock.terminal.cancel': 'disposable'}
                return self.reply(200, dict(Id=CID, HostConfig=dict(PidMode=pid, Privileged=False),
                                            State=dict(Running=True, Status='running', StartedAt=started),
                                            Config=dict(Labels=labels)))
            if path == f'/containers/{PEER}/json':
                return self.reply(200, dict(Id=PEER, HostConfig=dict(PidMode='container:'+CID), Config={}))
            if path == '/images/hemodock-helper:1/json':
                if engine.mode == 'missing-image':
                    return self.reply(404)
                return self.reply(200, dict(Os='linux', Id=IMAGE, Config=dict(Volumes=None)))
            raise AssertionError('unexpected inspection: '+path)
        if method == 'DELETE':
            require(path == f'/containers/{HELPER}' and engine.created, 'unsafe helper cleanup')
            engine.created = False
            engine.done.set()
            return self.reply(204)
        require(method == 'POST', 'unexpected Engine method')
        data = json.loads(body) if body else {}
        if path == '/containers/create':
            require(data['Image'] == IMAGE and data['User'] == '1001:1002', 'mutable image or wrong user')
            require(data['Entrypoint'] == ['/usr/local/bin/hd-terminal'] and data['Cmd'] == [engine.marker.decode()], 'bad entry')
            require(data['Env'] == ['HD_PID_NS=pid:[12345]'], 'missing namespace pin')
            require(data['OpenStdin'] and data['StdinOnce'] and not data['Tty'], 'invalid helper transport')
            host = data['HostConfig']
            require(host['PidMode'] == 'container:'+CID and host['NetworkMode'] == 'none' and host['IpcMode'] == 'none', 'excessive sharing')
            require(host['CgroupnsMode'] == 'private', 'shared cgroup namespace')
            require(host['CapDrop'] == ['ALL'] and host['SecurityOpt'] == ['no-new-privileges'] and host['ReadonlyRootfs'] and host['AutoRemove'], 'unsafe sandbox')
            require(not any(host.get(k) for k in ('Privileged', 'CapAdd', 'Binds', 'VolumesFrom', 'Mounts', 'Devices')), 'helper not isolated')
            engine.created = True
            engine.creates += 1
            return self.reply(201, {'Id': HELPER})
        if path == f'/containers/{HELPER}/start':
            require(engine.created, 'starting unknown helper')
            engine.started.set()
            return self.reply(204)
        if path == f'/containers/{HELPER}/attach?stream=1&stdin=1&stdout=1&stderr=0':
            require(engine.created, 'attaching unknown helper')
            self.wfile.write(UPGRADE)
            require(engine.started.wait(6), 'helper not started')
            if engine.mode in ('no-pidfd', 'foreign-proc', 'uid-denied'):
                return
            marker = engine.marker
            engine.projected = b'21\t' + marker + b'\n25\t' + marker + b'\n.\n'
            wire = engine.projected
            if engine.mode == 'foreign-rows':
                wire = b'1\t'+marker+b'\n021\t'+marker+b'\n22\tHD_SESSION=other\n'+wire
            payload = frame(wire[:5]) + frame(wire[5:])
            self.wfile.write(payload[:-1] if engine.mode == 'truncated' else payload)
            if engine.mode != 'truncated':
                self.connection.settimeout(6)
                engine.selection = self.rfile.readline()
            return
        if path == f'/containers/{CID}/exec':
            require(data['User'] == USER, 'target exec did not preserve selected user')
            id_ = f'{len(engine.calls) + 1:064x}'
            engine.calls[id_] = data
            return self.reply(201, {'Id': id_})
        match = re.fullmatch(r'/exec/([0-9a-f]{64})/start', path)
        require(match is not None, 'unexpected Engine path '+path)
        command = engine.calls[match[1]]
        args = command['Cmd']
        if command['Tty']:
            expected = ['sleep', '120'] if engine.default_shell is None else [engine.default_shell]
            require(args == expected and command['AttachStdin'] and not data['Detach'], 'unexpected terminal exec')
            marker = engine.marker = next(s.encode() for s in command['Env'] if s.startswith('HD_SESSION='))
            require(re.fullmatch(rb'HD_SESSION=[0-9a-f]{64}', marker), 'invalid session marker')
            self.wfile.write(UPGRADE + b'READY\n')
            self.connection.settimeout(12)
            require(not self.connection.recv(4096), 'cancellation injected terminal input')
        else:
            require(command['AttachStdout'] and not command['AttachStdin'] and not command['AttachStderr'] and not data['Detach'], 'capture widened stdio')
            if args == ['/bin/sh', '-c', 'command -v bash']:
                require(engine.default_shell is not None, 'unexpected shell probe')
                output = frame(b'/fixture/bin/bash\n') if engine.default_shell == 'bash' else b''
            else:
                require(args == ['/bin/sh', '-c', 'id -u && id -g && readlink /proc/self/ns/pid'], 'unexpected target command')
                engine.probes += 1
                output = frame(b'1001\n1002\npid:[12345]\n')
            self.wfile.write(UPGRADE + output)


@contextlib.contextmanager
def fixture(mode, default_shell=None):
    c.sock = c.root / f'engine-{mode}-{default_shell}.sock'
    with Engine(c.sock, mode, default_shell) as engine:
        thread = threading.Thread(target=engine.serve_forever)
        thread.start()
        try:
            yield engine
        finally:
            engine.shutdown()
            thread.join()


def cancel(engine):
    opt = dict(container=NAME, user=USER)
    if engine.default_shell is None:
        opt['command'] = ['sleep', '120']
    env = dict(os.environ, HEMODOCK_EXEC=json.dumps(opt))
    with subprocess.Popen(c.command('exec', NAME, '--bridge'), cwd=c.root, env=env,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
        try:
            require(select.select([p.stdout], [], [], 8)[0], 'no terminal output')
            require(p.stdout.readline() == b'READY\n', 'terminal did not open: ' + '; '.join(engine.errors))
            p.stdin.close()
            require(p.wait(12) == 143, 'terminal cancellation exit changed')
            c.safe(p.stdout.read() + p.stderr.read())
        finally:
            p.stdin.close()
    require(not engine.errors, '; '.join(engine.errors))
    require(not engine.created, 'known helper leaked')


def test():
    for mode in ('normal', 'foreign-rows'):
        with check('select only canonical ownership rows: '+mode), fixture(mode) as engine:
            cancel(engine)
            require(engine.selection == b'21 25\n' and engine.creates == 1, 'wrong ownership selection')
    with check('truncated Docker stdout does not trigger a selection'), fixture('truncated') as engine:
        cancel(engine)
        require(engine.projected and not engine.selection, 'acted on a partial snapshot')
    with check('a new namespace peer discovered after projection prevents selection'), fixture('late-share') as engine:
        cancel(engine)
        require(engine.projected and not engine.selection and engine.creates == 1, 'acted after the namespace changed')
    for mode in ('unmarked', 'host', 'shared', 'incoming-share', 'restart', 'missing-image'):
        with check('fail closed before helper create: '+mode), fixture(mode) as engine:
            cancel(engine)
            require(not engine.creates and not engine.projected, 'unsafe launch or provisioning')
            if mode in ('unmarked', 'host', 'shared'):
                require(not engine.probes, 'probed unsupported namespace')
    for mode in ('no-pidfd', 'foreign-proc', 'uid-denied'):
        with check('fail closed with dead adapter: '+mode), fixture(mode) as engine:
            cancel(engine)
            require(engine.creates == 1 and not engine.selection, 'unsafe fallback')
    for shell in ('bash', 'sh'):
        with check('default shell selection: '+shell), fixture('normal', shell) as engine:
            cancel(engine)
            require(len(engine.calls) == 3 and engine.selection == b'21 25\n', 'wrong default-shell flow')


if __name__ == '__main__':
    c.main(test)
