#!/usr/bin/python3
"""Synthetic Docker CLI and black-box tests. No socket, daemon or registry."""
import fcntl
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

OLD = 'sha256:' + '1'*64
NEW = 'sha256:' + '2'*64
DIGEST = 'sha256:' + '3'*64
HASH = '4'*64
TAG = 'example.invalid/dashboard:stable'
FIN_MATCHES = {
    'protected-fin-project': dict(project='demo-finance'),
    'protected-fin-service': dict(service='backoffice-Finance'),
    'protected-fin-image': dict(image='example.invalid/demo/refinance:stable'),
}


def engine(root, argv):
    db = root / 'engine.json'
    data = json.loads(db.read_text())
    case = data['case']
    t = json.loads((root / 'allow.json').read_text())[0]
    p, s, image = t['project'], t['service'], t['image']
    bind = str(root / 'data')
    cid = str(5+data['ups'])*64
    data['calls'].append(argv)
    db.write_text(json.dumps(data))
    if argv[:2] == ['ps','-aq']:
        if argv[2:] == ['--filter','ancestor='+OLD]:
            assert data['running'] == NEW
            if case == 'shared': print('123')
        else:
            assert argv[2:] == ['--no-trunc','--filter','label=com.docker.compose.project='+p,
                                '--filter','label=com.docker.compose.service='+s]
            print(cid)
            if case == 'scale': print('7'*64)
    elif argv == ['container','inspect','--format','{{json .}}',cid]:
        labels = {'com.docker.compose.'+k: v for k,v in {
            'project':p, 'service':s, 'project.working_dir':str(root),
            'project.config_files':','.join(t['files']), 'oneoff':'False', 'config-hash':HASH}.items()}
        if case == 'optout': labels['com.centurylinklabs.watchtower.enable'] = 'false'
        if case == 'monitor': labels['com.centurylinklabs.watchtower.monitor-only'] = 'true'
        bad = data['ups'] == 1 and case in ('sick','rollback-failed')
        state = {'Status':'running','Health':{'Status':'unhealthy' if bad else 'healthy'}}
        if case == 'nohealth': del state['Health']
        print(json.dumps(dict(Id=cid, Image=data['running'], Config=dict(Image=image, Labels=labels),
                              State=state, RestartCount=0, Mounts=[dict(Type='bind',Source=bind,Destination='/srv')])))
    elif argv[0] == 'compose':
        prefix = ['compose','-p',p,'--project-directory',str(root)]
        for f in t['files']: prefix.extend(['-f',f])
        assert argv[:len(prefix)] == prefix
        tail = argv[len(prefix):]
        if tail == ['config','--format','json']:
            svc = dict(image=image,volumes=[dict(type='bind',source=bind,target='/srv')])
            if case == 'build': svc['build'] = {'context':str(root)}
            if case == 'changed-volume': svc['volumes'].append(dict(type='volume',source='db',target='/db'))
            if case == 'new-bind': svc['volumes'][0]['source'] += '-missing'
            print(json.dumps({'services':{s:svc},'volumes':{'db':{'name':'fixture_db'}}}))
        elif tail == ['config','--hash',s]: print(s,'9'*64 if case=='drift' else HASH)
        else:
            assert tail == ['up','-d','--no-deps','--no-build','--pull','never','--force-recreate',s]
            data['ups'] += 1
            data['running'] = data['tag']
            db.write_text(json.dumps(data))
            if case == 'up-error' and data['ups'] == 1: sys.exit(1)
    elif argv[0] == 'pull':
        assert argv[1] == (image.rsplit(':',1)[0]+'@'+t['approve'] if t.get('approve') else image)
        if case == 'pull-error': sys.exit(1)
        if case == 'lost-bind': (root/'data').rmdir()
        data['tag'] = OLD if case in ('unchanged','race','approval','approved','approved-fin') else NEW
        print('Digest:', 'broken' if case=='malformed' else DIGEST)
    elif argv[:4] == ['image','inspect','--format','{{.Id}}']:
        ref = argv[4]
        if ref == image: print(data['tag'])
        elif ref in (OLD,NEW): print(ref)
        else:
            assert ref == image.rsplit(':',1)[0]+'@'+DIGEST
            print(OLD if case=='unchanged' else NEW)
    elif argv == ['image','tag',NEW,image]:
        assert case in ('approved','approved-fin')
        data['tag']=NEW
    elif argv == ['image','tag',OLD,image]:
        if case=='rollback-failed': sys.exit(1)
        data['tag']=OLD
    elif argv == ['image','inspect','--format','{{json .RepoTags}}',OLD]:
        print('[]')
    elif argv == ['image','rm','--no-prune',OLD]:
        assert data['running']==NEW and data['ups']==1
        assert 'healthy' in (root/'state').glob('session-*').__next__().read_text()
        data['cleaned']=True
    else: raise AssertionError(argv)
    db.write_text(json.dumps(data))


def test(binary, case, event, rc=0, ups=0):
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        state=root/'state'
        state.mkdir(mode=0o700)
        (root/'data').mkdir()
        fake=root/'fake-engine'
        shutil.copyfile(__file__,fake)
        fake.chmod(0o700)
        files=[root/'compose.yaml',root/'override.yaml']
        for file in files: file.touch()
        target=dict(project='fixture',service='dashboard',directory=tmp,files=list(map(str,files)),image=TAG)
        if case=='uuid': target['required_mounts']=[dict(target=tmp,uuid='00000000-0000-0000-0000-000000000000')]
        if case=='badmount': target['required_mounts']=[dict(target=tmp,uuid='../../bad')]
        if case=='hold': target['approve']='hold'
        if case=='protected': target['service']='vehicle'
        if case in FIN_MATCHES: target.update(FIN_MATCHES[case])
        if case=='approval': target['approve']='sha256:'+'a'*64
        if case=='nohealth': target['require_health']=True
        if case=='self': target['service']='hemodock-update'
        if case=='approved': target.update(service='postgres',approve=DIGEST,cleanup=False)
        if case=='approved-fin': target.update(service='finance',approve=DIGEST,cleanup=False)
        allow=root/'allow.json'
        allow.write_text(json.dumps([target]))
        db=root/'engine.json'
        db.write_text(json.dumps(dict(case=case,ups=0,tag=OLD,running=OLD,calls=[],cleaned=False)))
        cmd=[binary,'--dry-run' if case=='dry' else '--apply',allow,state,fake]
        if case=='lock':
            import os
            fd=os.open(state,os.O_RDONLY)
            fcntl.flock(fd,fcntl.LOCK_EX)
        result=subprocess.run(cmd,capture_output=True,text=True,timeout=35)
        data=json.loads(db.read_text())
        assert result.returncode==rc,(case,result,data)
        if case=='lock':
            os.close(fd)
            assert not data['calls']
            return
        receipt,=state.glob('session-*.jsonl')
        assert receipt.read_text()==result.stdout
        rows=list(map(json.loads,result.stdout.splitlines()))
        assert event in [r['event'] for r in rows], (case,result,data)
        assert rows[-1]['event']==('failed' if rc else 'completed')
        assert data['ups']==ups and data['cleaned']==(case=='success'),(case,data)
        if event=='approval-required' or case in ('dry','optout','monitor','build','new-bind','self','drift','nohealth','scale','hold','changed-volume','badmount','uuid'):
            assert not any(a[0]=='pull' for a in data['calls'])
        if ups==2: assert data['running']==OLD and data['tag']==OLD
        if ups==1 and rc==0: assert data['running']==NEW
        pending = state/'pending'
        assert pending.exists()==(case=='rollback-failed')
        if case=='rollback-failed':
            replacing, = (r for r in map(json.loads, pending.read_text().splitlines()) if r['event']=='replacing')
            assert (replacing['target'], replacing['old'], replacing['candidate'], replacing['digest']) == ('fixture/dashboard', OLD, NEW, DIGEST)
        if case in ('rollback-failed','success'):
            if case=='success':
                data.update(case='success')
                db.write_text(json.dumps(data))
            again=subprocess.run(cmd,capture_output=True,text=True,timeout=20)
            after=json.loads(db.read_text())
            if case=='rollback-failed': assert again.returncode==1 and after==data
            else: assert again.returncode==0 and after['ups']==ups and 'unchanged' in again.stdout,again
        print(case,event)


if __name__=='__main__':
    if Path(__file__).name=='fake-engine': engine(Path(__file__).parent,sys.argv[1:])
    else:
        cases=[('dry','eligible'),('success','removed-old',0,1),('shared','retained-shared',0,1),
               ('approved','retained',0,1),('approved-fin','retained',0,1),('unchanged','unchanged'),('optout','excluded'),('monitor','excluded'),
               ('build','excluded'),('self','excluded'),('protected','approval-required'),('lock','',2),
               *((case,'approval-required') for case in FIN_MATCHES),
               ('approval','unapproved-digest',1),('nohealth','health-required',1),('drift','config-drift',1),
               ('scale','absent-or-multiple',1),('hold','held'),('uuid','required-mount-mismatch',1),('badmount','required-mount-mismatch',1),('changed-volume','volume-drift',1),('new-bind','missing-bind',1),('lost-bind','missing-bind',1),
               ('malformed','bad-digest',1),('race','tag-moved',1),('pull-error','pull-failed',1),
               ('up-error','rolled-back',1,2),('sick','rolled-back',1,2),('rollback-failed','rollback-failed',1,1)]
        for spec in cases: test(Path(sys.argv[1]).resolve(),*spec)
        print(len(cases),'synthetic cases passed')