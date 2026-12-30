"""Recording Docker CLI and fake Engine. No daemon, user config or registry access."""
import json, os, socketserver, subprocess, threading, time
import common as c
from common import check, require
from hostile import Fake

stack='hemodock-e2e-variables-env'
app=stack+'-app'
manifest=b'services:\n  app:\n    image: fixture:latest\n'

# A fixture image has two generations. The fake CLI communicates tag and
# container changes to the fake Engine through files in the private test root.
recorder=r"""#!/usr/bin/env python3
import base64,json,os,sys
from pathlib import Path
root=Path(os.environ['FIXTURE'])
a=sys.argv[1:]; env=os.environ
secret=env['GROUND_VALUE']
record=dict(args=a,config=env.get('DOCKER_CONFIG'),host=env.get('DOCKER_HOST'),
            context='DOCKER_CONTEXT' in env,ticket='HEMODOCK_TICKET' in env,
            value=env.get('GROUND_STACK')==secret,shadow=env.get('GROUND_STACK')=='shadowed',leaked=any(secret in v for v in a))
with (root/'calls').open('a') as f:print(json.dumps(record),file=f)
old='sha256:'+'a'*64;new='sha256:'+'b'*64
if a[0]=='compose':
    # People see why their own stack action failed, so only that output is shown.
    # With the hook injected, stack_mask must hide the value there as well.
    shown=a[2]==env['GROUND_PROJECT'] and not {'config','--policy','--force-recreate'}&set(a)
    print('fixture output' if shown and 'GROUND_INJECTED' not in env else secret,file=sys.stderr)
    if shown and record['value']:
        print(secret[:12],secret[12:],sep='\n',file=sys.stderr)
        print(base64.b64encode(secret.encode()).decode(),file=sys.stderr)
    if '--resolve-image-digests' in a:print(json.dumps(dict(services=dict(probe=dict(image='fixture@'+new)))))
    elif 'config' in a:print(json.dumps(dict(services=dict(app=dict(image='fixture:latest')))))
    elif '--force-recreate' in a:(root/'live').write_text((root/'tag').read_text())
    elif '--policy' in a:(root/'tag').write_text(new)
elif a[0]=='tag':(root/('backup' if 'hemodock-previous-' in a[2] else 'tag')).write_text(a[1])
elif a[:2]==['image','ls']:
    f=root/('backup' if 'hemodock-previous-' in a[-1] else 'tag')
    if f.exists():print(f.read_text())
elif a[:2]==['image','inspect']:print(json.dumps(dict(Id=new,Config={},RepoDigests=['fixture@'+new])))
elif a[0]=='build':sys.stdin.buffer.read()
"""


class Engine(socketserver.StreamRequestHandler):
    def handle(self):
        _,path,_=self.rfile.readline().decode().split()
        while self.rfile.readline() not in (b'\r\n',b''):pass
        live=c.root/'live';image=live.read_text() if live.exists() else 'sha256:'+'a'*64
        ident=image[-1]*64
        labels={'com.docker.compose.'+k:v for k,v in [('project',stack),('service','app'),
                ('project.working_dir',str(c.root)),('project.config_files',str(c.root/'compose.yaml'))]}
        labels['com.docker.compose.project.environment_file']=str(c.root/'overrides.env')
        if path=='/containers/json?all=1':
            value=[dict(Id=ident,Names=['/'+app],Image='fixture:latest',ImageID=image,State='running',Status='Up',
                        Created=123,Ports=None,Mounts=None,NetworkSettings={'Networks':None},Labels=labels)]
        elif path.startswith('/containers/'):value=dict(Id=ident,Config=dict(Image='fixture:latest'),Image=image,HostConfig={},State=dict(Status='running'))
        elif path.startswith('/images/'):value=dict(Id=image,Config={},RepoDigests=['fixture@'+image])
        elif path=='/volumes':value=dict(Volumes=[])
        else:value={}
        data=json.dumps(value).encode()
        self.wfile.write(f'HTTP/1.0 200 OK\r\nContent-Length: {len(data)}\r\n\r\n'.encode()+data)


def calls():return [json.loads(line) for line in (c.root/'calls').read_text().splitlines()]


def cli(*args,data=b''):
    p=subprocess.run(c.command(*args),input=data,cwd=c.root,capture_output=True,timeout=30)
    c.safe(p.stdout+p.stderr)
    require(not p.returncode,' '.join(args[:2])+': '+p.stderr.decode()[:140])
    return p.stdout


def exercise():
    c.state.mkdir(mode=0o700)
    config=c.state/'docker';config.mkdir(mode=0o700)
    # Exercise v4's unmodified output path before supplying any stack override.
    os.environ.pop('GROUND_INJECTED',None)
    require(b'fixture output' in cli('stack','start',stack),'lost ordinary Compose output')
    # The real settings worker supplies the secret, overriding the service environment.
    os.environ['GROUND_INJECTED']='1'
    cli('variable','set','GROUND_STACK','--secret','--stack',stack,'--stack',stack+'-git',
        '--stack',stack+'-files',data=c.marker.encode())
    with check('custom --env-file and inherited service collisions are reported'):
        warnings=json.loads(cli('variable','list'))['warnings']
        for where in ('environment file','service environment'):
            require(any(stack+': GROUND_STACK' in w and where in w for w in warnings),'missing '+where+' warning')
    with check('no override without private config; invalid or unreadable config fails closed'):
        c.cli('image','pull','fixture');require(calls()[-1]['config'] is None,'invented DOCKER_CONFIG')
        os.environ['DOCKER_CONFIG']=str(c.root/'original')
        c.cli('image','pull','fixture');require(calls()[-1]['config']==os.environ['DOCKER_CONFIG'],'lost DOCKER_CONFIG')
        count=len(calls());f=config/'config.json';f.write_text('{')
        c.cli('image','pull','fixture',code=1);f.write_text('{}');f.chmod(0)
        c.cli('image','pull','fixture',code=1);require(len(calls())==count,'ignored invalid config')
    (c.root/'calls').write_text('');f=config/'config.json';f.chmod(0o600);f.write_text('{}')
    with check('same name on a different server does not inherit a local secret'):
        elsewhere=subprocess.run(c.command('stack','start',stack),cwd=c.root,capture_output=True,
                                 env=dict(os.environ,HEMODOCK_REMOTE='other',GROUND_INJECTED='1',GROUND_VALUE='different'))
        c.safe(elsewhere.stdout+elsewhere.stderr)
        require(elsewhere.returncode==0 and calls()[-1]['shadow'],'unexpected remote injection')
        (c.root/'calls').write_text('')
    with check('stack actions, image pull/build, container control, file create/edit/check/deploy/down'):
        for op in ['start','stop','restart','deploy']:
            require(cli('stack',op,stack).count(b'[hidden]')>=3,'missing raw, split or base64 Compose mask')
        cli('image','pull','fixture');cli('image','build','fixture',data=b'FROM scratch\n');cli('container','pause',app)
        project=stack+'-files'
        cli('file','create',project,data=manifest);cli('file','check',project)
        for op in ['save','deploy']:cli('file',op,project,'compose.yaml',data=manifest+b'# '+op.encode()+b'\n')
        cli('file','down',project)
    with check('Git deploy and rollback'):
        repo=c.root/'repo';repo.mkdir();project=stack+'-git'
        def git(*args):subprocess.run(['git','-c','user.name=Fixture','-c','user.email=fixture@example.org','-c','core.hooksPath=/dev/null',*args],cwd=repo,check=True,capture_output=True)
        git('init','-b','main');os.environ['HEMODOCK_TEST_GIT_PROTOCOLS']='file'
        cli('git','add',project,repo.as_uri())
        for i in range(2):
            (repo/'compose.yaml').write_bytes(manifest+b'\n'*i);git('add','.');git('commit','-m','fixture');cli('git','deploy',project)
        cli('git','rollback',project)
    with check('update and rollback use stack context; digest probe is independent'):
        rows=json.loads(cli('update','check','--json'));require(rows[0]['state']=='available',rows[0]['reason'])
        cli('update','apply',stack);cli('update','rollback',stack)
    with check('scheduled stack and exec, event watcher and web job'):
        plan=dict(name='daily',cron='0 3 * * *',steps=[dict(action='stop',target=stack,stack=True),dict(action='exec',target=app,args=['true'])])
        cli('schedule','add',json.dumps(plan));cli('schedule','run','daily')
        (c.state/'conf/alert.json').write_text(json.dumps(dict(rules=[dict(name='loop',kind='restart')])))
        with c.server('--allow-actions'):
            job=c.api('stacks/'+stack+'/start',202,'POST')
            for _ in range(80):
                last=c.api('job')
                if last and last['id']==job['id'] and last['state']=='ok' and any(x['args'][0]=='events' for x in calls()):break
                time.sleep(.1)
            else:raise AssertionError('event watcher or web job missing')
            c.api('jobs');c.api('history')
    with check('every recorded child used the selected socket and config; no ticket or value in arguments'):
        seen=set()
        for x in calls():
            a=x['args'];seen.add(a[0])
            require(not x['leaked'] and not x['ticket'] and not x['context'],'leaked environment or arguments')
            require(x['config']==str(config) and x['host']=='unix://'+str(c.sock),a[0]+' environment')
            if os.getenv('GROUND_INJECTED') and a[0]!='compose':require(not x['value'],'stack value leaked to non-Compose command')
            if a[0]=='compose':
                require(a[1]=='-p','missing project')
                if os.getenv('GROUND_INJECTED'):
                    require(x['value']==(a[2]!='hemodock-check'),'wrong stack hook scope')
                else:require(x['value'],'inherited stack variable missing')
        require({'compose','pull','build','container','exec','events','tag','image'}<=seen,'missing operation')
        print(len(calls()),'recorded Docker invocations')
        c.cli('history-export')


def test():
    c.sock=c.root/'engine.sock';(c.root/'compose.yaml').write_bytes(manifest)
    (c.root/'overrides.env').write_text('GROUND_STACK=lower\n')
    docker=c.root/'docker';docker.write_text(recorder);docker.chmod(0o700)
    os.environ.update(PATH=str(c.root)+os.pathsep+os.environ['PATH'],HOME=str(c.root),FIXTURE=str(c.root),
                      GROUND_VALUE=c.marker,GROUND_PROJECT=stack,DOCKER_HOST='unused',DOCKER_CONTEXT='unused')
    os.environ.pop('DOCKER_CONFIG',None)
    os.environ['GROUND_STACK']='shadowed'
    with Fake(str(c.sock),Engine) as engine:
        thread=threading.Thread(target=engine.serve_forever,daemon=True);thread.start()
        try:exercise()
        finally:engine.shutdown();thread.join()


if __name__=='__main__':c.main(test)
