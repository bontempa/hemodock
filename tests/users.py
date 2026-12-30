"""Account recovery, sign-in and isolation against a private Engine fixture."""
import base64, hashlib, hmac, json, subprocess, threading, time
import common as c
from common import check, require
from hostile import Engine, Fake, cid, name

password = 'a long password for a test'

def cli(*args, secret=None, ok=True):
    p = subprocess.run(c.command('user',*args),input=(secret or '').encode(),capture_output=True,timeout=60)
    c.safe(p.stdout+p.stderr)
    require((p.returncode==0)==ok and password.encode() not in p.stdout+p.stderr, 'CLI '+args[0])
    return p.stdout

def ask(path, status=200, auth=None, body=None):
    return c.request(path,status,'POST' if body is not None else 'GET',auth is None,
                     json.dumps(body).encode() if body is not None else b'',extra=auth or ())

def account(action, auth=None, body=None, status=200):
    return json.loads(ask('/api/users/'+action,status,auth,body)[1])

def login(user,code='',success=True,pw=password):
    start=json.loads(ask('/login',202,[],dict(name=user,password=pw,code=code))[1])
    require(len(start['id'])==64,'missing sign-in receipt')
    for _ in range(300):
        time.sleep(.1)
        h,b=ask('/login',(202,204 if success else 401),[],start)
        if not b:
            ask('/login',401,[],start)
            return ['Cookie: '+h['set-cookie'].split(';')[0]]
        if 'error' in json.loads(b): return json.loads(b)
    raise AssertionError('sign-in did not finish')

def otp(secret):
    digest=hmac.new(base64.b32decode(secret),int(time.time()/30).to_bytes(8,'big'),hashlib.sha1).digest()
    at=digest[-1]&15
    return '%06d'%((int.from_bytes(digest[at:at+4],'big')&0x7fffffff)%1000000)

def test():
    c.sock=c.root/'engine.sock'
    row=dict(Id=cid,Names=['/'+name],Image='fixture',ImageID='sha256:'+cid,State='running',Status='Up',Created=123,Ports=None,Mounts=None,NetworkSettings={'Networks':None},Labels={'com.docker.compose.project':name,'com.docker.compose.service':'probe'})
    with Fake(str(c.sock),Engine) as engine:
        engine.rows=[row,dict(row,Id='d'*64,Names=['/hidden'],Labels={'com.docker.compose.project':'forbidden'})];engine.seen=[]
        thread=threading.Thread(target=engine.serve_forever,daemon=True);thread.start()
        try:
            with check('CLI rejects short passwords, bad names and unknown roles'):
                cli('add','joe','viewer',secret='short',ok=False)
                cli('add','<bad>','viewer',secret=password,ok=False)
                cli('add','joe','superuser',secret=password,ok=False)
            with check('private settings, no password or hash in list'):
                cli('add','alice','operator',name,secret=password)
                db=c.state/'conf/users.json'
                assert password not in db.read_text() and db.stat().st_mode & 0o777 == 0o600
                listing=json.loads(cli('list'));assert listing[0]['role']=='operator' and 'hash' not in listing[0]
            with c.server('--allow-actions','--allow-manage'):
                with check('unknown and wrong credentials rejected identically'):
                    assert login('absent',success=False)==login('alice',pw='bad',success=False)
                a=login('alice')
                with check('async admin creation and password rotation'):
                    def changed(action,auth,form,status=200):
                        ticket=account(action,auth,form,202)
                        for _ in range(300):
                            time.sleep(.1)
                            result=account('finish',auth,ticket,(status,202))
                            if not isinstance(result,dict) or not result.get('id'):return result
                        raise AssertionError('password operation timed out')
                    changed('add',None,dict(name='jo',role='viewer',password=password))
                    j=login('jo')
                    for wrong in ['', '<script>wrong</script>']:
                        assert changed('password',j,dict(password=password+'-changed',current=wrong),401)=={'error':'sign in'}
                    changed('password',j,dict(name='alice',password=password+'-changed',current=password))
                    ask('/api/job',401,j);ask('/api/job',200,a)
                    j=login('jo',pw=password+'-changed')
                with check('password reset requires an unrestricted human administrator'):
                    form=dict(name='jo',password=password+'-reset')
                    account('reset-password',a,form,404)
                    account('reset-password',j,form,403)
                    account('reset-password',None,dict(name='../bad',password=password),404)
                    account('reset-password',None,dict(name='jo',password='bad'),400)
                    key=account('key',None,dict(name='admin-tool',role='administrator'))
                    account('reset-password',['Authorization: Bearer '+key],form,403)
                    changed('add',None,dict(name='owner',role='administrator',password=password))
                    admin=login('owner')
                    account('reset-password',admin,dict(name='owner',password=password),403)
                    limited=dict(name='owner',role='administrator',stacks=[name])
                    account('role',None,limited)
                    account('reset-password',login('owner'),form,404)
                    account('role',None,dict(limited,stacks=[]));admin=login('owner')
                    userkey=account('key',j,dict(name='old'))
                    changed('reset-password',admin,form)
                    ask('/api/job',401,j);ask('/api/job',401,['Authorization: Bearer '+userkey])
                    j=login('jo',pw=form['password']);changed('reset-password',None,dict(name='jo',password=password))
                    ask('/api/job',401,j);login('jo')
                    events=account('audit');assert {e['person'] for e in events if e['action']=='reset-password' and e['target']=='jo'}=={'owner','admin'}
                    assert password not in str(events)+db.read_text()
                    for u in ['jo','owner']:account('remove',None,dict(name=u))
                with check('stack-limited overview, search, inspect, logs, action and areas'):
                    o=c.api('overview',auth=False,extra=a);assert len(o['containers'])==1 and 'forbidden' not in str(o)
                    assert 'dashboard' not in o
                    view=c.api('overview',auth=False,extra=a+['X-Hemodock-View: 1']);assert len(view['containers'])==1
                    assert view['dashboard']['children']==[[0]] and view['dashboard']['loose']==[]
                    assert 'forbidden' not in str(view) and all(i==0 for i in view['dashboard']['attention'])
                    for path in ['containers/hidden','containers/missing','containers/hidden/logs','inventory','templates','metrics','users/list','overview?server=remote','images']:
                        ask('/api/'+path,404,a)
                    ask('/api/containers/hidden/start',404,a,{})
                    ask('/api/containers/'+name,200,a)
                    ask('/api/containers/'+name+'/logs',200,a)
                    assert json.loads(ask('/api/search',200,a,dict(scope='containers',query='hidden'))[1])==[]
                    ask('/api/containers/'+name+'/start',202,a,{})
                    assert c.api('jobs',auth=False,extra=a)[0]['target']==name
                with check('API key shown once, limited role, last use, revoke'):
                    account('key',a,dict(name='ci',role='manager'),403)
                    account('key',a,dict(name='ci',expires=1),400)
                    secret=account('key',a,dict(name='ci',role='viewer'))
                    assert secret not in db.read_text()
                    bearer=['Authorization: Bearer '+secret]
                    ask('/api/overview',200,bearer);ask('/api/containers/'+name+'/start',403,bearer,{})
                    ask('/api/users/me',403,bearer)
                    assert account('me',a)['keys'][0]['last']>0
                    account('revoke',a,dict(name='ci'));ask('/api/job',401,bearer)
                with check('TOTP and single-use recovery'):
                    assert isinstance(account('setup',a,{}),str)
                    setup=json.loads(ask('/api/users/setup',200,a+['X-Hemodock-View: 1'],{})[1])
                    seed=setup['secret']
                    assert setup['uri']==f'otpauth://totp/Hemodock:alice?secret={seed}&issuer=Hemodock'
                    assert setup['qr_path'].startswith('M0 0h1v1h-1z') and seed not in db.read_text()
                    assert changed('confirm',a,dict(id=seed,code=otp(seed)),401)=={'error':'sign in'}
                    changed('confirm',a,dict(id=seed,code='bad',current=password),400)
                    assert not account('me',a)['info']['two_step']
                    code=otp(seed);codes=changed('confirm',a,dict(id=seed,code=code,current=password))
                    assert len(set(codes))==10 and all(x not in db.read_text() for x in codes)
                    login('alice',code,False);b=login('alice',codes[0]);login('alice',codes[0],False)
                    session=next(x for x in account('me',a)['sessions'] if not x['current'])
                    account('end',a,dict(id=session['id']));ask('/api/job',401,b)
                with check('password changes require two-step and consume recovery codes'):
                    a=login('alice',codes[1]);form=dict(current=password,password=password+'-new')
                    assert changed('password',a,form,401)=={'error':'sign in'}
                    assert changed('password',a,dict(form,code='<bad>'),401)=={'error':'sign in'}
                    changed('password',a,dict(form,code=codes[2]));ask('/api/job',401,a)
                    login('alice',codes[2],False,form['password']);a=login('alice',codes[3],pw=form['password'])
                with check('role change invalidates session and live stream'):
                    with c.connect() as stream:
                        stream.sendall(('GET /api/stream?topic=events HTTP/1.1\r\nHost: '+c.host+'\r\n'+a[0]+'\r\n\r\n').encode());assert b'200 OK' in stream.recv(4096)
                        cli('role','alice','viewer');ask('/api/job',401,a);assert not stream.recv(4096)
                with check('recovery CLI resets two-step and changes password; disable ends sessions'):
                    cli('reset-two-step','alice');cli('password','alice',secret=password+'!');a=login('alice',pw=password+'!')
                    account('list',a,status=403);cli('disable','alice');ask('/api/job',401,a);cli('remove','alice');assert json.loads(cli('list'))==[]
                with check('audit attributes without secrets'):
                    events=account('audit');assert any(x['person']=='alice' and x['address']=='127.0.0.1' for x in events)
                    assert all(s not in str(events) for s in [password,seed,secret,*codes]);assert (c.state/'audit.jsonl').stat().st_mode&0o777==0o600
                with check('failed sign-ins throttle a different name on the same address'):
                    for user in ['missing-one','missing-two','missing-three']:
                        login(user,success=False)
                    ask('/login',429,[],dict(name='somebody',password=password))
                with check('password and enrollment failures share the sign-in delay'):
                    time.sleep(2.1)
                    cli('add','proof','viewer',secret=password);session=login('proof')
                    change=dict(password=password+'-new',current='wrong')
                    seed=account('setup',session,{})
                    changed('password',session,change,401)
                    changed('confirm',session,dict(id=seed,current='wrong',code=otp(seed)),401)
                    login('proof',success=False,pw='wrong')
                    time.sleep(2.1)
                    changed('password',session,change,401)
                    account('password',session,change,429)
                    ask('/login',429,[],dict(name='different',password=password))
                    cli('remove','proof')
                with check('damaged settings fail closed'):
                    db.write_text('{');account('list',status=503);cli('list',ok=False)
        finally:
            engine.shutdown();thread.join()

c.main(test)
