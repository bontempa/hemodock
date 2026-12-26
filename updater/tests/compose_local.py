#!/usr/bin/python3
"""Opt-in local integration. No registry, global inventory, prune or host mounts."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

PROJECT = 'hdu-check-zwlmjrm9'
DOCKER = '/usr/bin/docker'
LABEL = 'label=com.docker.compose.project=' + PROJECT
ENV = dict(PATH='/usr/bin:/bin', DOCKER_HOST='unix:///var/run/docker.sock',
           COMPOSE_ANSI='never', COMPOSE_REMOVE_ORPHANS='0')
SOURCES = ['alpine:3.20', 'alpine:latest']
SERVICES = ['web', 'guard']
DIGEST = 'sha256:' + 'a'*64


def tag(s):
    return PROJECT+'/'+s+':fixture'


def docker(*args):
    return subprocess.check_output([DOCKER,*args],env=ENV,text=True,timeout=60).strip()


def isolated():
    queries = [['ps','-aq','--filter','name='+PROJECT],['ps','-aq','--filter',LABEL],
               ['image','ls','-q','--filter','reference='+PROJECT+'/*']]
    for kind in ('network','volume'):
        for key in ['name='+PROJECT,LABEL]:
            queries.append([kind,'ls','-q','--filter',key])
    for q in queries:
        if docker(*q): raise RuntimeError('fixture resource exists: '+repr(q))


def manifests(root):
    return [str(root/'compose.json'),str(root/'health.json')]


def compose(root):
    a,b = manifests(root)
    return ['compose','-p',PROJECT,'--project-directory',str(root),'-f',a,'-f',b]


def files(root,missing=False):
    base, override = {}, {}
    for s in SERVICES:
        base[s]=dict(image=tag(s),network_mode='none',mem_limit='64m',
                     command=['sleep','600'],stop_grace_period='1s')
        check = ['CMD','true'] if s=='web' else ['CMD','grep','-q','^3[.]20[.]','/etc/alpine-release']
        override[s]=dict(healthcheck=dict(test=check,interval='1s',timeout='1s',retries=1))
    if missing:  # render only: shim denies all mutations in this mode
        base['guard']['volumes']=[dict(type='bind',source=str(root/'absent'),target='/no',bind=dict(create_host_path=False))]
    return [json.dumps(dict(services=x)) for x in [base,override]]


def configure(root,missing=False):
    for path,text in zip(manifests(root),files(root,missing)):
        Path(path).write_text(text)


def project_ids():
    return docker('ps','-aq','--no-trunc','--filter',LABEL).splitlines()


def shim(root,args):
    state=json.loads((root/'test.json').read_text())
    ids=state['ids']
    with (root/'commands').open('a') as f: print(json.dumps(args),file=f)
    prefix=compose(root)
    readonly=state['readonly']
    if args==['pull',tag(state['service'])] and not readonly:
        # Act like pull by moving only the private tag to an existing local ID.
        docker('image','tag',ids[1],args[1])
        print('Digest:',DIGEST)
        return
    if args==['image','inspect','--format','{{.Id}}',PROJECT+'/'+state['service']+'@'+DIGEST]:
        args[-1]=ids[1]
    allowed=False
    for s in SERVICES:
        if args in (['ps','-aq','--no-trunc','--filter',LABEL,'--filter','label=com.docker.compose.service='+s],
                    prefix+['config','--format','json'],prefix+['config','--hash',s]): allowed=True
        if args[:4]==['image','inspect','--format','{{.Id}}'] and args[4:] in [[tag(s)],[ids[0]],[ids[1]]]: allowed=True
        if not readonly and s==state['service']:
            if args==['image','tag',ids[0],tag(s)]: allowed=True
            if args==prefix+['up','-d','--no-deps','--no-build','--pull','never','--force-recreate',s]:
                allowed=[Path(p).read_text() for p in manifests(root)]==files(root)
    if args[:4]==['container','inspect','--format','{{json .}}'] and len(args)==5:
        allowed=args[4] in project_ids()
    if not allowed: raise RuntimeError('denied '+repr(args))
    os.execve(DOCKER,[DOCKER,*args],ENV)


def snapshot():
    out={}
    for cid in project_ids():
        item=json.loads(docker('container','inspect',cid))[0]
        s=item['Config']['Labels']['com.docker.compose.service']
        assert s in SERVICES and s not in out
        assert item['HostConfig']['Memory']==64*1024*1024 and item['HostConfig']['NetworkMode']=='none'
        assert not item['Mounts'] and not item['NetworkSettings']['Ports']
        assert item['State']['Health']['Status']=='healthy' and item['State']['Running']
        local=docker('image','inspect','--format','{{.Id}}',tag(s))
        assert item['Image']==local
        out[s]=(cid,local,item['Config']['Labels']['com.docker.compose.config-hash'])
    assert set(out)==set(SERVICES)
    return out


def execute(root,binary,ids,mode):
    services = SERVICES if mode in ('bind','mount') else ['guard' if mode=='rollback' else 'web']
    lockout=mode in ('bind','mount')
    targets=[dict(project=PROJECT,service=s,image=tag(s),directory=str(root),files=manifests(root),
                  require_health=True,cleanup=False) for s in services]
    if mode=='mount': targets[-1]['required_mounts']=[dict(target=str(root),uuid='00000000-0000-0000-0000-000000000000')]
    configure(root,mode=='bind')
    (root/'allow.json').write_text(json.dumps(targets))
    (root/'test.json').write_text(json.dumps(dict(ids=ids,service=services[0],readonly=lockout)))
    (root/'commands').write_text('')
    before=snapshot()
    result=subprocess.run([binary,'--apply',root/'allow.json',root/'state',root/'shim'],env=ENV,
                          text=True,capture_output=True,timeout=100)
    after=snapshot()
    calls=list(map(json.loads,(root/'commands').read_text().splitlines()))
    events=[json.loads(l)['event'] for l in result.stdout.splitlines()]
    print(mode,events,flush=True)
    if lockout:
        assert before==after and result.returncode==1
        assert ('missing-bind' if mode=='bind' else 'required-mount-mismatch') in events
        assert not any(c[0]=='pull' or 'tag' in c or 'up' in c for c in calls)
        assert not (root/'absent').exists()
    elif mode=='unchanged':
        assert result.returncode==0 and before==after and 'unchanged' in events
        assert not any('up' in c for c in calls)
    else:
        s=services[0]
        other='web' if s=='guard' else 'guard'
        assert before[other]==after[other] and before[s][0]!=after[s][0] and before[s][2]==after[s][2]
        if mode=='rollback':
            assert result.returncode==1 and 'unhealthy' in events and 'rolled-back' in events
            assert after[s][1]==before[s][1]==ids[0] and sum('up' in c for c in calls)==2
        else:
            assert result.returncode==0 and 'healthy' in events and after[s][1]==ids[1]
    assert not (root/'state'/'pending').exists()


def test(binary):
    assert __debug__
    version=docker('compose','version')
    print(version,flush=True)
    assert version.endswith('5.8.1')
    isolated()
    images=json.loads(docker('image','inspect',*SOURCES))
    ids=[i['Id'] for i in images]
    assert len(set(ids))==2 and all(not i['Config'].get('Volumes') and not i['Config'].get('ExposedPorts') for i in images)
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        (root/'state').mkdir(mode=0o700)
        shutil.copyfile(__file__,root/'shim')
        (root/'shim').chmod(0o700)
        configure(root)
        created=[]
        try:
            for service in SERVICES:
                docker('image','tag',ids[0],tag(service))
                created.append(tag(service))
            docker(*compose(root),'up','-d','--no-build','--pull','never','--wait','--wait-timeout','25',*SERVICES)
            for mode in ['bind','mount','apply','unchanged','rollback']: execute(root,binary,ids,mode)
        finally:
            for cid in project_ids():
                labels=json.loads(docker('container','inspect',cid))[0]['Config']['Labels']
                if labels['com.docker.compose.project.working_dir']==tmp and labels['com.docker.compose.service'] in SERVICES:
                    docker('container','rm','-f',cid)
            for ref in created:
                if docker('image','inspect','--format','{{.Id}}',ref) in ids: docker('image','rm','--no-prune',ref)
            isolated()
            assert [i['Id'] for i in json.loads(docker('image','inspect',*SOURCES))]==ids
            print('Verified fixture gone and original Alpine IDs unchanged',flush=True)


if __name__=='__main__':
    if not __debug__: raise SystemExit('assertions required')
    if Path(__file__).name=='shim': shim(Path(__file__).parent,sys.argv[1:])
    elif len(sys.argv)==3 and sys.argv[1]=='--local-'+PROJECT: test(Path(sys.argv[2]).resolve())
    else: raise SystemExit('explicit local fixture opt-in required')
