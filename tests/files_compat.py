"""Compare real Compose checks and saved Git releases: NEW [V030]."""
import json, os, subprocess, sys
from pathlib import Path
import common as c
import git as fixture

old = Path(sys.argv.pop()).resolve(strict=True) if len(sys.argv)==3 else None


def test():
    name = fixture.name
    current = c.binary
    project = c.root/'app'
    project.mkdir()
    env = c.root/'outside.env'
    env.write_text('REV=private\nMARKER='+c.marker+'\n')
    (project/'linked.env').symlink_to(env)
    (project/'local.env').write_text('EXAMPLE=value\n')
    (c.root/'outside.yaml').write_text('services: {base: {image: alpine}}\n')
    config = project/'compose.yaml'
    service = f'services:\n  app:\n    image: alpine:latest\n    pull_policy: never\n    network_mode: none\n    container_name: {name}\n    command: [sleep, "180"]\n'
    config.write_text(service)
    with c.check('external --env-file and project layout compatibility'):
        assert subprocess.run(['docker','inspect',name],capture_output=True).returncode
        try:
            subprocess.run(['docker','compose','-p',name,'--env-file',env,'-f',config,'up','-d','--pull','never'],check=True,capture_output=True)
            for case, text in [('plain',service),('configs',service+f'configs: {{c: {{file: {env}}}}}\n'),
                               ('secrets',service+f'secrets: {{s: {{file: {env}}}}}\n'),
                               ('include','include: [../outside.yaml]\n'+service),
                               ('extends',service+'    extends: {file: ../outside.yaml, service: base}\n'),
                               ('label',service+'    label_file: ../outside.env\n'),
                               *[(ref,service+'    env_file: "'+ref+'"\n') for ref in ('local.env','linked.env','../outside.env',str(env),'${ENVF:-local.env}')]]:
                config.write_text(text)
                passed=[]
                for binary in ([old,current] if old else [current]):
                    c.binary=binary
                    proc=subprocess.run(c.command('file','check',name),capture_output=True,timeout=35)
                    c.safe(proc.stdout+proc.stderr)
                    c.require(proc.returncode in (0,1),'check crashed')
                    passed.append(proc.returncode==0)
                print(Path(case).name,passed,flush=True)
                c.require(passed[-1], 'regression' if passed[0] else 'new layout rejected')
        finally:
            c.binary=current
            fixture.docker('rm','-f',name,ok=False)
    if not old: return
    with c.check('read a real v0.3.0 Git source and rollback using its saved absolute env'):
        os.environ['HEMODOCK_TEST_GIT_PROTOCOLS']='file'
        repo=c.root/'repo';repo.mkdir()
        def git(*args):
            subprocess.run(['git','-c','user.name=test','-c','user.email=test@example.org','-c','core.hooksPath=/dev/null',*args],cwd=repo,capture_output=True,check=True)
        git('init','-q','-b','main')
        fixture.fixture()
        try:
            c.binary=old
            settings=dict(url=repo.as_uri(),env=str(env))
            subprocess.run(c.command('git','add',name),input=json.dumps(settings).encode(),capture_output=True,check=True)
            for i in (1,2):
                (repo/'compose.yaml').write_text(service.replace('alpine:latest',fixture.image).replace('    command: [sleep, "180"]',f'    build: .\n    command: [/sleeper]\n    labels: {{rev: "{i}-${{REV:?}}"}}'))
                git('add','.');git('commit','-qm','fixture')
                c.cli('git','deploy',name,timeout=90)
                c.binary=current
            c.cli('git','rollback',name,timeout=90)
            c.require(fixture.docker('inspect','-f','{{index .Config.Labels "rev"}}',name)==b'1-private','wrong rollback')
        finally:
            c.binary=current
            fixture.docker('rm','-f',name,ok=False)
            fixture.docker('image','rm',fixture.image,ok=False)


c.main(test)
