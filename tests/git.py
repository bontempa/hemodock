"""Git/Compose integration; local file transport is enabled only in this disposable process.
No registry traffic: import a static sleeper with a unique tag; pull --ignore-buildable skips it.
"""
import base64, contextlib, hashlib, hmac, io, json, os, pwd, secrets, socket, ssl, subprocess, tarfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import common as c
from common import api, require, check

name = 'hemodock-e2e-git-' + secrets.token_hex(4)
image = name + ':latest'
opts = ['--allow-actions', '--allow-manage']


def docker(*args, ok=True, data=None):
    p = subprocess.run(['docker', *args], input=data, capture_output=True, timeout=40)
    require(not ok or not p.returncode, 'docker ' + args[0] + ' failed')
    return p.stdout.strip()


def fixture():
    exe = c.root / 'sleeper'
    subprocess.run(['cc', '-static', '-Os', '-x', 'c', '-', '-o', exe], check=True,
                   input=b'#include <unistd.h>\n#include <signal.h>\n#include <stdio.h>\n'
                         b'int main(){ FILE *f=fopen("/data/proof","wx"); if(f){fputs("written inside container",f);fclose(f);}'
                         b'signal(SIGTERM,SIG_IGN);for(;;)pause();}')
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive,mode='w') as t:
        t.add(exe, arcname='sleeper')
    require(not docker('image','inspect',image,ok=False).strip(b'[]\n '), 'tag exists')
    require(not docker('container','inspect',name,ok=False).strip(b'[]\n '), 'container exists')
    docker('import','-',image,data=archive.getvalue())


def post(action, data=None, code=202, target=name):
    return api(f'git/{target}/{action}',code,'POST',body=json.dumps(data or {}).encode())


def wait(job=None, outcome='ok'):
    for _ in range(300):
        for j in api('jobs'):
            if job and j['id'] != job['id']: continue
            if j['state'] == 'running': break
            require(j['state']==outcome, j['action']+' '+j['state']+': '+j['output'][:140])
            return j
        time.sleep(.08)
    raise AssertionError('no job result')


def src():
    return next(r for r in api('git') if r['name']==name)


def hook(header, branch='main', status=202, target=name, delivery='a'):
    data = json.dumps(dict(ref='refs/heads/'+branch,delivery=delivery)).encode()
    sig = hmac.new(c.marker.encode(),data,hashlib.sha256).hexdigest()
    value = {'X-Gitlab-Token':c.marker,'X-Hub-Signature-256':'sha256='+sig,'bad':'fake'}.get(header,sig)
    return c.request('/hooks/git/'+target,status,'POST',False,data,[header+': '+value],omit=('X-Hemodock',))[1]


def children(pid):
    try:
        yield Path(f'/proc/{pid}/cmdline').read_bytes()
        for child in Path(f'/proc/{pid}/task/{pid}/children').read_text().split():
            yield from children(child)
    except FileNotFoundError:
        pass


@contextlib.contextmanager
def tls(repo,pid):
    # HEMODOCK_TEST_GIT_SSL_CAINFO trusts this temporary certificate without disabling verification.
    events = set()
    expected = 'Basic '+base64.b64encode(('oauth2:'+c.marker).encode()).decode()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_GET(self):
            args = list(children(pid))
            if any(b'git-remote-https' in a or b'remote-https' in a for a in args): events.add('observed')
            if any(c.marker.encode() in a for a in args): events.add('leak')
            if self.path.startswith('/repo-redirect/'):
                events.add('redirect')
                self.send_response(302)
                self.send_header('Location',f'https://localhost:{self.server.server_port}/followed/info/refs?service=git-upload-pack')
                self.end_headers();return
            if self.path.startswith('/followed/'): events.add('followed')
            auth = self.headers.get('Authorization')
            if auth != expected:
                events.add('wrong' if auth else 'anonymous')
                self.send_response(401);self.send_header('WWW-Authenticate','Basic realm="test"');self.end_headers();return
            events.add('authorized')
            path,_,query = self.path.partition('?')
            if path not in ('/repo/info/refs','/repo/git-upload-pack'):
                self.send_error(404);return
            size = int(self.headers.get('Content-Length','0'))
            env = dict(os.environ,GIT_PROJECT_ROOT=str(repo.parent),GIT_HTTP_EXPORT_ALL='1',PATH_INFO=path,
                       REQUEST_METHOD=self.command,QUERY_STRING=query,CONTENT_TYPE=self.headers.get('Content-Type',''),
                       CONTENT_LENGTH=str(size),REMOTE_USER='oauth2')
            response = subprocess.check_output(['git','http-backend'],env=env,input=self.rfile.read(size),timeout=10)
            head,body = response.split(b'\r\n\r\n',1)
            self.send_response(200)
            for line in head.decode().splitlines(): self.send_header(*line.split(': ',1))
            self.send_header('Content-Length',str(len(body)))
            self.end_headers();self.wfile.write(body)
        do_POST = do_GET
    with ThreadingHTTPServer(('127.0.0.1',0),Handler) as http:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(c.root/'ca.pem',c.root/'tls.key')
        http.socket = ctx.wrap_socket(http.socket,server_side=True)
        thread = threading.Thread(target=http.serve_forever);thread.start()
        try: yield f'https://127.0.0.1:{http.server_port}/repo', events
        finally: http.shutdown();thread.join()


def ssh_test(repo,running):
    require(os.getuid()!=0,'run SSH fixture as an unprivileged user')
    user = pwd.getpwuid(os.getuid()).pw_name
    port = c.free_port()
    for key in ('client','wrong','host','changed'):
        subprocess.run(['ssh-keygen','-q','-t','ed25519','-N','','-f',c.root/key],check=True)
    (c.root/'authorized').write_text(f'restrict,command="git-upload-pack {repo}" '+(c.root/'client.pub').read_text())
    @contextlib.contextmanager
    def daemon(host):
        config = c.root/'sshd_config'
        config.write_text(f"""ListenAddress 127.0.0.1
Port {port}
HostKey {c.root}/{host}
PidFile {c.root}/sshd.pid
AuthorizedKeysFile {c.root}/authorized
UsePAM no
StrictModes no
PasswordAuthentication no
KbdInteractiveAuthentication no
AuthenticationMethods publickey
AllowUsers {user}
DisableForwarding yes
PermitTTY no
""")
        p = subprocess.Popen(['/usr/bin/sshd','-D','-e','-f',config],stderr=subprocess.PIPE)
        try:
            for _ in range(80):
                require(p.poll() is None,'sshd did not start')
                try:
                    socket.create_connection(('127.0.0.1',port),.2).close();break
                except OSError: time.sleep(.05)
            else: raise AssertionError('sshd not listening')
            yield
        finally:
            p.terminate();p.wait(timeout=4)
            c.safe(p.stderr.read())
    with daemon('host'):
        url = f'ssh://{user}@127.0.0.1:{port}{repo}'
        fresh = name+'-ssh'
        wait(post('add',dict(url=url,key=str(c.root/'client'),branch='stable'),target=fresh))
        wait(post('check',target=fresh))
        require(api('git/'+fresh+'/diff')['head']==src()['deployed'],'SSH clone failed')
        wait(post('remove',target=fresh))
        wait(post('edit',dict(url=url,key=str(c.root/'client'))))
        wait(post('deploy')); running(2)
        known = c.state/'git'/'known_hosts'
        initial = known.read_bytes()
        require((c.root/'host.pub').read_bytes().split()[1] in initial,'no pinned host')
        wait(post('edit',dict(key=str(c.root/'wrong'))))
        wait(post('check'),'failed')
        wait(post('edit',dict(key=str(c.root/'client'))))
        wait(post('check'))
    with daemon('changed'):
        wait(post('check'),'failed')
        require(known.read_bytes()==initial,'changed host accepted')
        running(2)


def test():
    repo = c.root / 'repo'
    app = repo/'app'
    app.mkdir(parents=True)
    env = c.root/'deploy.env'
    env.write_text('DEMO=local\n')
    def git(*args):
        return subprocess.check_output(['git','-c','core.hooksPath=/dev/null','-c','user.email=test@example.org','-c','user.name=Test',*args],cwd=repo).decode().strip()
    git('init','-q','-b','main')
    def commit(v, message='change'):
        (app/'compose.yaml').write_text(v)
        git('add','.')
        git('commit','-qm',message)
        return git('rev-parse','HEAD')
    def manifest(v):
        return f'''services:
  demo:
    container_name: {name}
    build: .
    image: {image}
    pull_policy: never
    network_mode: none
    stop_grace_period: 1s
    command: [/sleeper]
    volumes: ["./data:/data"]
    labels:
      revision: "{v}-${{DEMO:?missing}}"
'''
    (app/'.gitignore').write_text('data/\n')
    first = commit(manifest(1),'<img src=x onerror=alert(1)>')
    mount = []
    def running(v):
        folder = Path(docker('inspect','--format','{{(index .Mounts 0).Source}}',name).decode())
        require(folder.name=='data' and folder.parent.parent.name=='current','not a stable checkout')
        proof = folder/'proof'
        for _ in range(40):
            if proof.is_file(): break
            time.sleep(.05)
        if not mount:
            require(proof.read_text()=='written inside container','no container write')
            mount.append((folder,proof.stat().st_ino))
            (folder/'survivor').write_text('do not overwrite')
        require(mount[0]==(folder,proof.stat().st_ino) and (folder/'survivor').read_text()=='do not overwrite','bind data lost')
        actual = docker('inspect','--format','{{.State.Running}}:{{index .Config.Labels "revision"}}',name)
        require(actual==f'true:{v}-local'.encode(), 'wrong running revision')
    os.environ.pop('HEMODOCK_TEST_GIT_PROTOCOLS',None)
    with check('file transport off by default; permission and remote checks'), c.server():
        c.cli('git','add',name,repo.as_uri(),code=1)
        post('add',{'url':repo.as_uri()},403)
        api('git?server=other',409)
        api('git',401,auth=False)
    os.environ['HEMODOCK_TEST_GIT_PROTOCOLS']='file'
    cert = c.root/'ca.pem'
    subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1','-subj','/CN=127.0.0.1',
                    '-addext','subjectAltName=IP:127.0.0.1,DNS:localhost','-keyout',c.root/'tls.key','-out',cert],capture_output=True,check=True)
    os.environ['HEMODOCK_TEST_GIT_SSL_CAINFO']=str(cert)
    with c.server(*opts) as server:
        with check('reject hostile input and avoid disclosing secrets'):
            for change in [dict(url='-x'),dict(url='ext::evil'),dict(url='https://user:token@host/repo'),dict(branch='-x'),dict(branch='a\nb'),dict(file='/etc/passwd'),dict(folder='../etc'),dict(minutes=-1)]:
                post('add',{'url':repo.as_uri(),**change},400)
            wait(post('add',dict(url='https://example.org/demo',token=c.marker),target=name+'-private'))
            require(api('git')[0]['credential'],'missing credential indicator')
            wait(post('remove',target=name+'-private'))
        with check('create, fetch, show commits and changed paths'):
            wait(post('add',dict(url=repo.as_uri(),folder='app',env=str(env),secret=c.marker,auto=True)))
            store = c.state/'conf'
            require(c.marker not in (store/'git.json').read_text(),'secret in catalog')
            require(any(c.marker in f.read_text() and f.stat().st_mode & 0o777 == 0o600 for f in store.glob('git-key-*')), 'not private')
            post('deploy',{'commit':'--help'},400)
            wait(post('check'))
            r = api('git/'+name+'/diff')
            require(r['head']==first and 'compose.yaml' in r['files'] and '<img' in r['commits'], 'bad preview')
            require(first.encode() in c.cli('git','diff',name).stdout,'CLI diff')
        with check('signed hooks, unknown names, ignored branches'):
            require(hook('bad',status=403)==hook('bad',status=403,target='missing'),'name oracle')
            before = api('jobs')
            for h in ['X-Gitlab-Token','X-Gitea-Signature','X-Forgejo-Signature','X-Hub-Signature-256']:
                hook(h,branch='other')
            require(api('jobs')==before,'ignored branch ran')
        fixture()
        try:
            with check('foreign Compose project requires an explicit per-deploy confirmation'):
                other = name+'-foreign'
                foreign = c.root/'foreign.yaml'
                foreign.write_text(manifest(0).replace('container_name: '+name,'container_name: '+other)
                                   .replace('    volumes: ["./data:/data"]\n',''))
                docker('compose','-p',name,'--env-file',str(env),'-f',str(foreign),'up','-d','--no-build','--pull','never')
                try:
                    original = docker('inspect','--format','{{.Id}}',other)
                    wait(post('deploy'),'failed')
                    require(original==docker('inspect','--format','{{.Id}}',other),'foreign project replaced')
                    require(src()['conflict'] and 'Confirm replacement' in src()['error'],'no conflict warning')
                    require(docker('inspect','--format','{{.State.Running}}',other)==b'true','foreign project touched')
                    post('deploy',dict(confirm_replace='yes'),400)
                    next((c.state/'git'/name).glob('*/current/app')).joinpath('data').mkdir()
                    wait(post('deploy',dict(confirm_replace=True)))
                    running(1)
                finally:
                    docker('rm','-f',other,ok=False)
            with check('deploy chosen revision, folder-only change detection'):
                second = commit(manifest(2))
                previous = docker('inspect','--format','{{.Id}}',name)
                wait(post('deploy',dict(commit=first)))
                require(previous==docker('inspect','--format','{{.Id}}',name),'unchanged bind forced a recreate')
                running(1)
                require(src()['behind']==1,'missing pending change')
                hook('X-Hub-Signature-256')
                hook('X-Hub-Signature-256')
                hook('X-Gitlab-Token',delivery='b',status=429)
                wait(); running(2)
                require(src()['deployed']==second and len([j for j in api('jobs') if j['action']=='hook'])==1,'duplicate delivery')
                (repo/'README').write_text('outside')
                git('add','.');git('commit','-qm','outside')
                c.cli('git','check',name)
                require(not src()['files'] and not src()['behind'],'outside folder')
            with check('local edits, ignored and untracked data block checkout before Compose'):
                tree = mount[0][0].parent.parent
                local = tree/'app'/'compose.yaml'
                original = local.read_text()
                local.write_text('local change')
                commit(manifest(3))
                wait(post('deploy'),'failed')
                require('Files changed on this machine' in src()['error'] and local.read_text()=='local change','local edit lost')
                local.write_text(original)
                for rel in ['app/data/survivor','app/private']:
                    local_file = tree/rel
                    if not local_file.exists(): local_file.write_text('do not overwrite')
                    upstream = repo/rel
                    upstream.parent.mkdir(exist_ok=True)
                    upstream.write_text('upstream')
                    git('add','-f',rel);git('commit','-qm','collision')
                    wait(post('deploy'),'failed')
                    require('Files changed on this machine' in src()['error'] and local_file.read_text()=='do not overwrite','untracked data lost')
                    upstream.unlink();git('add','-u');git('commit','-qm','removed')
                running(2)
            with check('a link cannot select a Compose file on the host'):
                link = app/'link.yaml'
                link.symlink_to(env)
                git('add','.');git('commit','-qm','external link')
                wait(post('edit',dict(file='link.yaml')))
                wait(post('deploy'),'failed')
                require('regular Compose file' in src()['error'],'link reached Compose')
                running(2)
                wait(post('edit',dict(file='compose.yaml')))
            with check('failed deployment keeps good record; local rollback without remote'):
                commit(manifest(4).replace('network_mode: none','networks: [missing]')+
                       f'networks:\n  missing:\n    external: true\n    name: {name}-missing\n')
                failed = wait(post('deploy'),'failed')
                require('Starting containers' in failed['output'] and 'Restored checkout' in src()['error'],'up failure not restored')
                running(2)
                commit('not a compose document')
                wait(post('deploy'),'failed')
                require(src()['failed'] and src()['deployed']==second,'lost good deployment')
                require('Restored checkout' in src()['error'] and subprocess.check_output(['git','rev-parse','HEAD'],cwd=tree).decode().strip()==second,'checkout not restored')
                running(2)
                wait(post('edit',dict(file='moved.yaml')))
                repo.rename(c.root/'offline')
                wait(post('rollback')); running(2)
                c.cli('git','rollback',name,first); running(1)
                require(src()['deployed']==first,'rollback missing')
            with check('remove keeps stack running'):
                wait(post('remove')); running(1)
                require(not api('git'),'source left')
                (c.root/'offline').rename(repo)
                conflict = wait(post('add',dict(url=(c.root/'other').as_uri())),'failed')
                require(str(c.state/'git'/name) in conflict['output'],'missing existing folder warning')
                wait(post('add',dict(url=repo.as_uri(),folder='app',env=str(env))))
                wait(post('deploy',dict(commit=second))); running(2)
                git('branch','stable',second)
                wait(post('edit',dict(branch='stable')))
                wait(post('deploy')); running(2)
            with check('authenticated Git HTTPS and redirects'), tls(repo,server.pid) as (url,events):
                wait(post('edit',dict(url=url)))
                wait(post('check'),'failed')
                require('anonymous' in events,'no HTTP challenge')
                wait(post('edit',dict(token=c.marker+'wrong')))
                wait(post('check'),'failed')
                require('wrong' in events,'wrong credential not tested')
                fresh = name+'-https'
                wait(post('add',dict(url=url,token=c.marker,branch='stable'),target=fresh))
                wait(post('check',target=fresh))
                require(api('git/'+fresh+'/diff')['head']==second,'HTTPS clone failed')
                wait(post('remove',target=fresh))
                wait(post('edit',dict(token=c.marker)))
                wait(post('deploy')); running(2)
                require('authorized' in events and 'observed' in events and 'leak' not in events,'HTTPS auth or argument exposure')
                wait(post('edit',dict(url=url+'-redirect',token=c.marker)))
                wait(post('check'),'failed')
                require('redirect' in events and 'followed' not in events,'redirect followed')
                api('jobs');api('history');c.cli('history-export');c.cli('git','list')
            with check('real SSH deploy, wrong identity and changed host key'):
                ssh_test(repo,running)
            wait(post('edit',dict(url=repo.as_uri())))
            wait(post('remove'))
            repo.rename(c.root/'offline')
        finally:
            docker('rm','-f',name,ok=False)
            docker('image','rm',image)
    with check('edit and deploy permission gates'), c.server('--allow-actions'):
        post('add',dict(url=repo.as_uri()),403)
        post('edit',dict(secret=c.marker),403)
    with check('CLI and scheduled check on unavailable repository'):
        c.cli('git','add',name,repo.as_uri())
        c.cli('git','edit',name,repo.as_uri(),'main','app')
        with c.server('--allow-actions'):
            post('deploy',dict(confirm_replace=True),403)
            post('rollback',dict(confirm_replace=True),403)
        with c.server(*opts):
            wait(post('edit',dict(minutes=1)))
            for _ in range(210):
                if src()['error']: break
                time.sleep(.1)
            require(src()['checked'] and src()['error'],'poll did not run')
        c.cli('git','remove',name)
        require(not json.loads(c.cli('git','list').stdout),'CLI remove')


if __name__=='__main__': c.main(test)
