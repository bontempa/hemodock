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

AREA='schedules'


def test():
    wait = dict(action='wait',seconds=1)
    plan = dict(name='daily',cron='0 3 * * *',steps=[wait])
    with c.server():
        with check('read-only server refuses changes'):
            post('add',plan,403)
            api('schedules?server=other',409)
    with c.server(*OPTS):
        with check('invalid cron, hostile names, unauthorized console'):
            post('add',dict(plan,cron='0 0 30 2 *'),400)
            post('add',dict(plan,name='../unsafe'),400)
            post('add',dict(plan,steps=[dict(action='stop',target='--help')]),400)
            post('add',dict(plan,steps=[dict(action='exec',args=['true'],target=PREFIX)]),403)
        with check('preview, add, prevent overlap and record source'):
            require(len(post('next',plan['cron'],200))==3,'bad preview')
            finish(post('add',plan))
            job=post('run/daily')
            post('run/daily',status=409)
            require(finish(job)['source']=='schedule','wrong source')
            require(api('schedules')[0]['runs'][0]['result']=='ok','not recorded')
        with check('failure stops, or continues when asked'):
            for keep in (False,True):
                finish(post('edit',dict(plan,keepGoing=keep,steps=[dict(action='restart',target=PREFIX+'-missing'),wait])))
                job=finish(post('run/daily'),'failed')
                require(('Step 2' in job['output'])==keep,'wrong continuation policy')
        finish(post('remove/daily'))
    with check('CLI create, edit, list, next, run and remove'):
        cli('schedule','add',json.dumps(plan))
        cli('schedule','edit',json.dumps(dict(plan,cron='@daily')))
        require(len(json.loads(cli('schedule','next','daily').stdout))==3,'wrong count')
        cli('schedule','run','daily')
        require(json.loads(cli('schedule','list').stdout)[0]['runs'][-1]['result']=='ok','missing run')
        cli('schedule','remove','daily')
    with check('missed run and catch-up are durable and not replayed'):
        for catch in (False,True):
            cli('schedule','add',json.dumps(dict(plan,name='test'+str(catch),catchup=catch)))
        path=c.state/'conf/schedule.json'
        plans=json.loads(path.read_text())
        for p in plans: p['due']=int(time.time())-120
        path.write_text(json.dumps(plans))
        with c.server(*OPTS):
            until(lambda: all(p['runs'] for p in api('schedules')))
        with c.server(*OPTS):
            require([[r['result'] for r in p['runs']] for p in api('schedules')]==[['missed'],['ok']],'wrong catch-up')
    with check('real command and container action; arguments never copied to job output'):
        docker('run','-d','--pull=never','--network','none','--memory','32m','--name',PREFIX,'alpine:latest','sleep','120')
        try:
            with c.server(*OPTS,'--allow-shell'):
                finish(post('add',dict(plan,name='real',steps=[dict(action='exec',target=PREFIX,args=['echo',c.marker]),dict(action='stop',target=PREFIX)])))
                finish(post('run/real'))
                require(docker('inspect','-f','{{.State.Running}}',PREFIX)=='false','not stopped')
        finally: docker('rm','-f',PREFIX)
    with c.server(*OPTS):
        with check('console schedule cannot be run without shell permission'):
            post('run/real',status=403)
            api('schedules')


    with check('retry when four jobs are busy, expire after 15 minutes, waits release slots'): congestion()
    with check('one warning event on failure; write and read recovery'): warning()
    with check('scoped account isolation and real actor audit'): isolation()


def congestion():
    c.state=c.root/'pressure'
    path=c.state/'conf/schedule.json'
    docker('run','-d','--pull=never','--network','none','--memory','32m','--name',PREFIX,'alpine:latest','sleep','120')
    try:
        for n in range(4):
            cli('schedule','add',json.dumps(dict(name=f'busy{n}',cron='@yearly',steps=[dict(action='exec',target=PREFIX,args=['sleep','7'])])))
        for n in range(5):
            cli('schedule','add',json.dumps(dict(name=f'wait{n}',cron='@yearly',steps=[dict(action='wait',seconds=1 if not n else 6)])))
        with c.server(*OPTS,'--allow-shell'):
            jobs=[post(f'run/busy{n}') for n in range(4)]
            plans=json.loads(path.read_text())
            due=int(time.time())+1
            plans[4]['due']=due
            plans[5]['due']=due-901
            plans[5]['retryUntil']=due-1
            path.write_text(json.dumps(plans))
            until(lambda:json.loads(path.read_text())[4]['retryUntil']==due+900,5)
            require(not api('schedules')[4]['runs'],'marked missed while blocked')
            for j in jobs: finish(j)
            until(lambda:api('schedules')[4]['runs'])
            require([p['runs'][0]['result'] for p in api('schedules')[4:6]]==['ok','missed'],'retry or expiry failed')
            waiting=[post(f'run/wait{n}') for n in range(1,5)]
            until(lambda:sum(j['output'].endswith(': wait\n') and j['state']=='running' for j in api('jobs'))==4)
            finish(api('containers/'+PREFIX+'/start',202,'POST',body=b'{}'))
            for j in waiting: finish(j)
    finally: docker('rm','-f',PREFIX)


def warning():
    import socket
    c.state=c.root/'warning'
    path=c.state/'conf/schedule.json'
    c.state.mkdir(mode=0o700)
    path.parent.mkdir(mode=0o700)
    with c.server(*OPTS),c.connect(2) as stream:
        stream.sendall(f'GET /api/stream?topic=events HTTP/1.1\r\nHost: {c.host}\r\nAuthorization: Bearer {c.token}\r\n\r\n'.encode())
        stream.recv(8192)
        path.write_text('{')
        until(lambda:api('schedules/status'))
        data=b''
        stream.settimeout(.4)
        end=time.monotonic()+3
        while time.monotonic()<end:
            try: data+=stream.recv(8192)
            except socket.timeout: pass
        require(data.count(b'event: alert')==1,'expected exactly one warning event')
        path.write_text('[]')
        until(lambda:not api('schedules/status'))
        path.parent.chmod(0o500)
        try:
            path.write_text(json.dumps([dict(name='blocked',cron='@daily',steps=[dict(action='wait',seconds=1)],due=int(time.time()))]))
            until(lambda:api('schedules/status'))
        finally: path.parent.chmod(0o700)
        until(lambda:not api('schedules/status'))
        until(lambda:api('schedules')[0]['runs'])


def isolation():
    c.state=c.root/'accounts'
    pw=secrets.token_hex(20)
    def login(user):
        pending=json.loads(c.request('/login',202,'POST',False,json.dumps(dict(name=user,password=pw,code='')).encode())[1])
        def poll():
            h,_=c.request('/login',(202,204),'POST',False,json.dumps(pending).encode())
            return h.get('set-cookie')
        return ['Cookie: '+until(poll).split(';')[0]]
    for name,scope in [('limited',['teststack']),('full',[])]:
        subprocess.run(c.command('user','add',name,'administrator',*scope),input=pw.encode(),capture_output=True,check=True)
    with c.server(*OPTS):
        limited,full=login('limited'),login('full')
        for area in ['schedules','alerts','schedules/status']:
            api(area,404,auth=False,extra=limited)
        for area,data in [('alerts/mute',1),('schedules/add',dict(name='owned',cron='@yearly',steps=[dict(action='wait',seconds=1)])),('schedules/run/owned',{})]:
            api(area,404,'POST',auth=False,extra=limited,body=json.dumps(data).encode())
            job=api(area,202,'POST',auth=False,extra=full,body=json.dumps(data).encode())
            require(finish(job)['by']=='full','actor missing')
        require(not api('jobs',auth=False,extra=limited),'jobs leaked')
        events=api('users/audit')
        for action in ['mute','add','run']:
            require(any(e['person']=='full' and e['action']==action and e['address']=='127.0.0.1' for e in events),'audit actor missing')


c.main(test)