import json, secrets, subprocess, time
import common as c
from common import api, cli, require, check

PREFIX = 'hemodock-e2e-automation-' + secrets.token_hex(4)
OPTS = ['--allow-actions','--allow-manage']


def until(fn, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        result = fn()
        if result:
            return result
        time.sleep(.15)
    raise AssertionError('timed out')


def finish(j, expected='ok'):
    result = until(lambda: next((v for v in api('jobs') if v['id']==j['id'] and v['state']!='running'), None))
    require(result['state']==expected, 'wrong job outcome')
    return result


def post(action, data=None, status=202):
    return api(AREA+'/'+action, status, 'POST', body=json.dumps(data if data is not None else {}).encode())


def docker(*args):
    return subprocess.run(['docker',*args],check=True,timeout=30,capture_output=True,text=True).stdout.strip()

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

AREA = 'alerts'
messages = []


class Receiver(BaseHTTPRequestHandler):
    available=False
    delivered=[]
    def log_message(self, *args): pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        messages.append((self.path, data['message']))
        if self.path=='/outage' and self.available: self.delivered.append(data['message'])
        self.send_response(503 if self.path=='/outage' and not self.available else 302 if self.path=='/redirect' else 204)
        self.send_header('Location','/forbidden')
        self.end_headers()



# HEMODOCK_TEST_SMTP_CA adds a CA only for a literal 127.0.0.1 mail server.
# curl must still verify the trust chain and IP subject alternative name.
def mail_test():
    import base64, os, socketserver, ssl
    from email import policy
    from email.parser import BytesParser
    from unittest.mock import patch
    key,cert=c.root/'smtp-key',c.root/'smtp-cert'
    subprocess.run(['openssl','req','-x509','-newkey','ec','-pkeyopt','ec_paramgen_curve:P-256',
                    '-nodes','-subj','/CN=loopback','-addext','subjectAltName=IP:127.0.0.1',
                    '-days','1','-keyout',key,'-out',cert],check=True,capture_output=True)
    tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert,key)
    letters=[]
    class Mail(socketserver.BaseRequestHandler):
        def handle(self):
            sock=self.request
            sock.settimeout(8)
            secure=self.server.implicit
            authed=False
            try:
                if secure: sock=tls.wrap_socket(sock,server_side=True)
                stream=sock.makefile('rb')
                sock.sendall(b'220 localhost\r\n')
                while True:
                    line=stream.readline()
                    if not line: return
                    verb=line.split()[0]
                    if verb==b'EHLO':
                        sock.sendall(b'250-localhost\r\n'+(b'250 AUTH PLAIN\r\n' if secure else b'250 STARTTLS\r\n'))
                    elif verb==b'STARTTLS':
                        sock.sendall(b'220 Ready\r\n')
                        stream.close(); sock=tls.wrap_socket(sock,server_side=True)
                        stream=sock.makefile('rb'); secure=True
                    elif verb==b'AUTH' and secure:
                        if len(line.split())<3:
                            sock.sendall(b'334 \r\n'); line=stream.readline()
                        if not base64.b64decode(line.split()[-1]).endswith(b'\0mailer\0'+c.marker.encode()): return
                        authed=True; sock.sendall(b'235 OK\r\n')
                    elif verb==b'DATA' and authed:
                        sock.sendall(b'354 Go\r\n'); raw=b''
                        while len(raw)<65536:
                            line=stream.readline()
                            if not line: return
                            if line==b'.\r\n': break
                            raw+=line
                        letters.append(BytesParser(policy=policy.default).parsebytes(raw))
                        sock.sendall(b'250 OK\r\n')
                    elif verb==b'QUIT': sock.sendall(b'221 Bye\r\n'); return
                    elif verb in (b'MAIL',b'RCPT') and authed: sock.sendall(b'250 OK\r\n')
                    else: return
            except OSError: pass
            finally: sock.close()
    with socketserver.ThreadingTCPServer(('127.0.0.1',0),Mail) as smtp:
        smtp.implicit=True
        Thread(target=smtp.serve_forever,daemon=True).start()
        form=dict(kind='email',name='mail',server='smtps://127.0.0.1',port=smtp.server_address[1],
                  user='mailer',password=c.marker,sender='from@example.test',recipient='to@example.test')
        with c.server(*OPTS):
            post('channel',dict(form,recipient='to@example.test\r\nBcc: bad@example.test'),400)
            finish(post('channel',form))
            cli('alert','test','mail',code=1)
            require(not letters,'untrusted certificate accepted')
        with patch.dict(os.environ,HEMODOCK_TEST_SMTP_CA=str(cert)),c.server(*OPTS):
            for implicit in [True,False]:
                smtp.implicit=implicit
                if not implicit: finish(post('channel',dict(form,server='smtp://127.0.0.1')))
                post('test/mail')
                until(lambda: api('alerts')['channels'][0]['outcome']!='Sending…')
                require(api('alerts')['channels'][0]['outcome']=='Test sent','SMTP test failed')
            require(len(letters)==2,'expected two deliveries')
            for mail in letters:
                require(str(mail['From'])==form['sender'] and str(mail['To'])==form['recipient'],'bad headers')
                require('Hemodock test' in mail.get_body().get_content(),'missing body')
                c.safe(mail.as_bytes())
        smtp.shutdown()


def events_child(proc):
    from pathlib import Path
    children=Path(f'/proc/{proc.pid}/task/{proc.pid}/children').read_text().split()
    found=[]
    for pid in children:
        try: args=Path('/proc',pid,'cmdline').read_bytes().split(b'\0')
        except FileNotFoundError: continue
        if args[0].endswith(b'docker') and args[1:2]==[b'events']: found.append(int(pid))
    require(len(found)<=1,'duplicate listeners')
    return found[0] if found else None


def rotate_ring(url):
    import os,signal
    loop,other=PREFIX+'-loop',PREFIX+'-other'
    created=[]
    def starts():
        path=c.state/'conf/alert-events.json'
        if not path.exists(): return []
        return next((r['starts'] for r in json.loads(path.read_text())['records'] if r['id']==ident),[])
    try:
        with c.server(*OPTS) as p:
            finish(post('channel',dict(name='local',kind='webhook',url=url)))
            finish(post('rule',dict(name='loop',kind='restart',count=2,minutes=1440,containers=[loop])))
            pid=until(lambda:events_child(p))
            for name in [loop,other]:
                cid=docker('run','--pull=never','-d','--name',name,'--network','none','--memory','32m','--stop-timeout','1','alpine:latest','sleep','360')
                if name==loop: ident=cid
                created.append(name)
            docker('restart',loop)
            until(lambda:len(starts())==1)
            # Count live events, not events left in the daemon's replay buffer.
            args=['docker','events','--since','2s','--filter','container='+other,'--format','{{.Action}}']
            with c.tempfile.TemporaryFile() as out:
                monitor=subprocess.Popen(args,stdout=out,stderr=subprocess.DEVNULL)
                try:
                    for _ in range(150): docker('exec',other,'true')
                    time.sleep(.3)
                finally:
                    monitor.terminate(); monitor.wait(timeout=5)
                out.seek(0)
                count=sum(x.startswith(b'exec_') for x in out)
                require(count>400,'expected more than 400 exec events')
                print('Observed unrelated exec events:',count)
            require(starts() and len(starts())==1,'first restart lost to ring eviction')
            os.kill(pid,signal.SIGKILL)
            until(lambda:events_child(p) not in (pid,None))
            until(lambda:'missing' in api('alerts')['warning'])
            docker('restart',loop)
            until(lambda:len(starts())==2)
            until(lambda:len(messages)==1 and not api('alerts')['channels'][0]['waiting'])
        with c.server(*OPTS) as p:
            until(lambda:events_child(p))
            time.sleep(3)
            require(len(messages)==1 and len(starts())==2 and len(api('alerts')['incidents'])==1,'duplicate or lost restart after reconnect')
            finish(post('remove-rule/loop'))
            until(lambda:not events_child(p))
    finally:
        for name in created: docker('rm','-f',name)


def retry_test(url):
    messages.clear()
    sock=c.sock
    c.sock=c.root/'missing.sock'
    try:
        with c.server(*OPTS):
            finish(post('channel',dict(name='local',kind='webhook',url=url+'outage')))
            # Install channels before enabling an incident.
            for name in ['first','second']: finish(post('rule',dict(name=name,kind='docker')))
            until(lambda:len(messages)>=3 and api('alerts')['channels'][0]['waiting']==2,35)
            require(api('alerts')['channels'][0]['waiting']>=1,'lost unsent message')
            path=c.state/'conf/alert-incidents.json'
            until(lambda:json.loads(path.read_text())['pending'][0]['next']>0)
            require(path.stat().st_mode & 0o777==0o600,'outbox not private')
        c.sock=sock
        with c.server(*OPTS):
            until(lambda:all(p['closed'] for p in json.loads(path.read_text())['pending']),28)
            count=len(json.loads(path.read_text())['pending'])
            require(count==2,'outbox did not retain both messages')
            Receiver.available=True
            until(lambda:api('alerts')['channels'][0]['waiting']==0,75)
            require(len(Receiver.delivered)==count and all('Occurred and cleared' in m for m in Receiver.delivered),'stale or missing messages')
        with c.server(*OPTS):
            time.sleep(3)
            require(len(Receiver.delivered)==count,'successful messages replayed')
    finally: c.sock=sock

def test():
    with check('SMTP implicit TLS, required STARTTLS, certificate and header checks'):
        mail_test()
    c.state=c.root/'main'
    with ThreadingHTTPServer(('127.0.0.1',0),Receiver) as receiver:
        Thread(target=receiver.serve_forever,daemon=True).start()
        url = 'http://127.0.0.1:'+str(receiver.server_port)+'/'
        channel = dict(kind='webhook',name='local',url=url+c.marker,token=c.marker)
        with c.server():
            with check('no changes in read-only mode or on remote servers'):
                post('channel',channel,403)
                api('alerts?server=other',409)
        names = [PREFIX+s for s in ['-exit','-health','-stop','-off']]
        created = []
        try:
            with c.server(*OPTS):
                with check('hostile fields refused and channel secrets absent from results'):
                    post('channel',dict(channel,url=url+'x\nurl=file:/bad'),400)
                    post('rule',dict(name='<script>',kind='cpu'),400)
                    finish(post('channel',channel))
                    require(api('alerts')['channels'][0]['token'] is True,'not marked as set')
                    cli('alert','list')
                    cli('alert','test','local')
                    post('test/local')
                    until(lambda: api('alerts')['channels'][0]['outcome']=='Test sent')
                    require(len(messages)==2,'wrong test count')
                with check('redirect not followed; three attempts and actual failure'):
                    finish(post('channel',dict(channel,name='broken',url=url+'redirect')))
                    post('test/broken')
                    until(lambda: api('alerts')['channels'][1]['outcome']=='Delivery failed')
                    require([p for p,m in messages[2:]]==['/redirect']*3,'redirect or retry failure')
                    finish(post('remove-channel/broken'))
                with check('CLI mute and unmute'):
                    cli('alert','mute','10')
                    require(api('alerts')['muted']>time.time(),'not muted')
                    cli('alert','unmute')
                    require(not api('alerts')['muted'],'still muted')
                messages.clear()
                for kind in ['crash','unhealthy']:
                    finish(post('rule',dict(name=kind,kind=kind,containers=names)))
                def create(name,opts,*args):
                    docker('run','--pull=never','-d','--network','none','--memory','32m','--name',name,*opts,'alpine:latest',*args)
                    created.append(name)
                create(names[0],[],'sh','-c','exit 1')
                create(names[1],['--health-cmd=false','--health-retries=1','--health-interval=1s'],'sleep','120')
                create(names[2],['--stop-timeout=1'],'sh','-c','trap "" TERM; sleep 120')
                create(names[3],['--label=hemodock.alerts=off'],'sh','-c','exit 1')
                docker('stop',names[2])
                with check('exit 1 and unhealthy notify; docker stop and label opt-out stay silent'):
                    until(lambda: len(messages)>=2,30)
                    time.sleep(4)
                    require(sorted(m.split(': ')[-1] for _,m in messages)==sorted(names[:2]),'incorrect incident set')
            with c.server(*OPTS):
                with check('restart does not repeat; recovery sends one all-clear'):
                    time.sleep(6)
                    require(len(messages)==2,'repeated notification')
                    finish(api('containers/'+names[1]+'/stop',202,'POST',body=b'{}'))
                    until(lambda: len(messages)>=3,40)
                    require(len(messages)==3 and 'All clear' in messages[-1][1] and names[1] in messages[-1][1],'missing all-clear')
                with check('repeated restarts use the requested time window'):
                    finish(post('rule',dict(name='loop',kind='restart',count=2,minutes=3,containers=[names[2]])))
                    docker('start',names[2])
                    for _ in range(2): docker('restart',names[2])
                    until(lambda: any('Repeated restarts' in m and names[2] in m for _,m in messages))
                finish(post('rule',dict(name='offline',kind='docker')))
            c.sock=c.root/'missing.sock'
            with c.server(*OPTS), check('Docker unavailable, server still responsive'):
                until(lambda: any('Docker is unreachable' in m for _,m in messages))
                require(api('alerts')['warning'],'missing warning')
        finally:
            for name in created:
                docker('rm','-f',name)
        c.sock=c.Path('/var/run/docker.sock')
        c.state=c.root/'ring'
        messages.clear()
        with check('Ring eviction, killed listener, restart and persisted counts'):
            rotate_ring(url)
        c.state=c.root/'outage'
        with check('private queue, restart, combined recovery and successful receipt'):
            retry_test(url)
        receiver.shutdown()


c.main(test)