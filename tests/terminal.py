"""Real Engine, scoped disposable containers, and a real pseudo-terminal."""
import base64, contextlib, fcntl, json, os, pty, re, secrets, select, struct, subprocess, termios, time
import common as c
from common import check, require

A = 'hemodock-e2e-terminal-' + secrets.token_hex(4)
B = A + '-b'


def docker(*args):
    return subprocess.check_output(['docker', *args], timeout=30, text=True)


def post(path, status=200, **body):
    return c.api('terminal/'+path, status, 'POST', body=json.dumps(body).encode())


def keys(s, n, text, status=200):
    post(s['id']+'/input', status, seq=n, data=base64.b64encode(text.encode()).decode())


@contextlib.contextmanager
def stream(session):
    with c.connect(10) as conn:
        conn.sendall((f'GET /api/stream?topic={session["topic"]} HTTP/1.1\r\nHost: {c.host}\r\n'
                      'Authorization: Bearer '+c.token+'\r\n\r\n').encode())
        with conn.makefile('rb') as f:
            require(b'200 OK' in f.readline(), 'stream refused')
            def until(marker):
                data = b''
                end = time.monotonic()+12
                while time.monotonic()<end:
                    line = f.readline()
                    require(line, 'stream disconnected')
                    if line.startswith(b'data: '):
                        if line[6:7] == b'{':
                            require(marker == b'end', 'unexpected stream end')
                            return json.loads(line[6:])
                        data += base64.b64decode(line[6:])
                        if marker in data:
                            return data
                raise AssertionError('missing output')
            yield until


def gone(timeout=6):
    end = time.monotonic()+timeout
    while time.monotonic()<end:
        if len(docker('top', A, '-eo','pid').splitlines())==2:
            return
        time.sleep(.25)
    raise AssertionError('exec still running')


def cli_tty():
    master, slave = pty.openpty()
    before = termios.tcgetattr(slave)
    def size(r,c):
        fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack('HHHH',r,c,0,0))
    def wait(mark):
        end=time.monotonic()+8
        data=b''
        while mark not in data:
            require(select.select([master],[],[],max(0,end-time.monotonic()))[0], 'missing CLI output')
            data+=os.read(master,4096)
    try:
        for signal in (False, True):
            termios.tcflush(master,termios.TCIFLUSH)
            size(24,80)
            p=subprocess.Popen(c.command('exec',A,'--user','0','sh'),stdin=slave,stdout=slave,stderr=slave)
            try:
                wait(b'# ')
                require(termios.tcgetattr(slave)!=before,'not raw')
                size(25,91)
                time.sleep(.55)
                os.write(master,b'stty size\r')
                wait(b'25 91')
                if signal:
                    p.terminate()
                else:
                    os.write(master,b'exit 37\r')
                require(p.wait(8)==(143 if signal else 37),'wrong exit status')
                require(termios.tcgetattr(slave)==before,'raw mode left enabled')
            finally:
                if p.poll() is None:
                    p.terminate(); p.wait(8)
    finally:
        os.close(master);os.close(slave)


def coalesced():
    # One pipe write per prompt removes any dependence on HTTP and browser timing.
    env = dict(os.environ, HEMODOCK_EXEC=json.dumps(dict(container=A, shell='/bin/sh')))
    p = subprocess.Popen(c.command('exec', A, '--bridge'), stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, env=env)

    def until(mark):
        data = b''
        while mark not in data:
            require(select.select([p.stdout], [], [], 8)[0], 'no terminal response')
            part = os.read(p.stdout.fileno(), 8192)
            require(part, 'bridge ended unexpectedly')
            data += part
        return data

    def frames(*items):
        p.stdin.write(b''.join(b'K'+base64.b64encode(x)+b'\n' for x in items))
        p.stdin.flush()

    try:
        until(b'\x1b[6n')
        digits = b''.join(b'%03d' % i for i in range(200))
        frames(b'\x1b[1;5R', b'printf %s '+digits+b' >/home/digits\r')
        until(b'\x1b[6n')
        require(docker('exec', A, 'cat', '/home/digits').encode() == digits, 'shell dropped digits')
        frames(b'\x1b[2;5R', b'vi /etc/hosts\r')
        until(b'localhost')
        frames(b'i', b'\x1b', b':q!\r')
        until(b'\x1b[6n')
        frames(b'\x1b[3;5R', b'exit 17\r')
        require(p.wait(8) == 17, 'did not get back to the shell')
    finally:
        p.stdin.close()
        p.wait(8)
        p.stdout.close()


def test():
    created=[]
    try:
        for name in [A,B]:
            docker('run','--pull=never','-d','--name',name,'--network','none','--stop-timeout','1',
                   'alpine:latest','sh','-c',r'printf "<img>\033]52;evil\007 BOOT\n"; exec sleep 300')
            created.append(name)
        with c.server('--allow-actions'):
            with check('console opt-in, read-only multi-container follow and restart'):
                post('open',403,container=A)
                s=post('follow',containers=[A,B],timestamps=True,tail=5)
                with stream(s) as read:
                    data=read(b'BOOT')
                    if data.count(b'BOOT')<2:data+=read(b'BOOT')
                    require(A.encode() in data and B.encode() in data and b'\x1b' not in data,'unsafe or missing logs')
                    docker('restart',A)
                    time.sleep(1)
                    docker('exec',A,'sh','-c','echo AFTER >/proc/1/fd/1')
                    again=read(b'AFTER')
                    require(again.count(b'BOOT')==1,'lost or duplicated logs on restart')
            with check('process list and stats stream'):
                with stream(post('processes',containers=[A])) as read:
                    row=json.loads(read(b'sleep').splitlines()[0])
                    require(row['processes'] and 'incoming' in row and 'written' in row,'incomplete stats')
        with c.server('--allow-actions','--allow-shell'):
            with check('hostile and malformed requests refused'):
                post('open',400,container='../bad')
                post('open',400,container=A,rows=0)
                post('open',400,container=A,user='--help')
                post('follow',400,containers=['-n'])
                post('open',400,container=A,command=['sh\0'])
                post('x/input',403)
                c.request('/api/terminal/open',405)
                c.request('/api/terminal/open',401,'POST',auth=False,body=b'{}')
            with check('failed exec ends the stream'):
                with stream(post('open',container=A+'-missing')) as read:
                    require(read(b'end')['code']!=0,'unexpected success')
            with check('shell, ordered bytes, resizing, private history, close'):
                s=post('open',container=A,cols=88,rows=26)
                require(re.fullmatch('[a-f0-9]{32}',s['id']) and s['topic']=='term-'+s['id'],'bad topic')
                with stream(s) as read:
                    read(b'# ')
                    keys(s,2,'oops',409)
                    post(s['id']+'/input',400,seq=1,data='%%%')
                    keys(s,1,'x'*65537,400)
                    keys(s,1,'stty size\r')
                    read(b'26 88')
                    keys(s,1,'oops',409)
                    post(s['id']+'/resize',cols=94,rows=33)
                    keys(s,2,'echo '+c.marker+'; stty size\r')
                    read(b'33 94')
                    rows=[r for r in c.api('history') if r['target']==A]
                    require(len(rows)==1 and rows[0]['action']=='open-shell' and rows[0]['ok'],'wrong history')
                    post(s['id']+'/close')
                    read(b'end')
                gone()
            with check('abandoned command is killed inside the container'):
                post('open',container=A,command=['sleep','120'])
                time.sleep(1)
                require(len(docker('top',A,'-eo','pid').splitlines())>2,'missing exec')
                gone(17)
            with check('eight active terminals, then refusal and cleanup on shutdown'):
                sessions=[]
                with contextlib.ExitStack() as readers:
                    for _ in range(8):
                        s=post('open',container=A,shell='/bin/sh')
                        sessions.append(s['topic'])
                        readers.enter_context(stream(s))(b'# ')
                    require(len(set(sessions))==8,'session identifiers reused')
                    post('open',429,container=A)
        with check('server shutdown leaves no exec running'):
            gone(12)
        with check('adjacent bridge frames: ash cursor reply and vi Escape'):
            coalesced();gone()
        with check('CLI pseudo-terminal, resize, status and signal restore'):
            cli_tty();gone()
        with check('CLI arguments stay literal and follow cleans control bytes'):
            result=c.cli('exec',A,'printf','%s','$(echo injected)')
            require(b'$(echo injected)' in result.stdout,'argument evaluated')
            c.cli('follow',A,'--tail','bad',code=2)
            p=subprocess.Popen(c.command('follow',A,B,'--tail','5'),stdout=subprocess.PIPE)
            try:
                require(select.select([p.stdout],[],[],8)[0],'no logs')
                line=p.stdout.readline()
                require(A.encode() in line and b'\x1b' not in line,'bad CLI output')
            finally:
                p.terminate();p.wait(5)
    finally:
        for name in created:docker('rm','-f',name)


c.main(test)
