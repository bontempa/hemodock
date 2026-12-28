"""Offline configuration checks only. No pulls and no app starts."""
import common as c
from common import check,require
import concurrent.futures, json, os, subprocess, time, urllib.request


def registry(image):
    """Request only an anonymous registry token and manifest headers, never layers."""
    ref,tag=image.rsplit(':',1)
    gh=ref.startswith('ghcr.io/')
    repo=ref[8:] if gh else ref if '/' in ref else 'library/'+ref
    host='https://ghcr.io' if gh else 'https://registry-1.docker.io'
    auth='https://ghcr.io/token?service=ghcr.io' if gh else 'https://auth.docker.io/token?service=registry.docker.io'
    with urllib.request.urlopen(auth+'&scope=repository:'+repo+':pull',timeout=20) as f:
        token=json.load(f)['token']
    types=['application/vnd.oci.image.index.v1+json','application/vnd.docker.distribution.manifest.list.v2+json',
           'application/vnd.docker.distribution.manifest.v2+json','application/vnd.oci.image.manifest.v1+json']
    req=urllib.request.Request(host+'/v2/'+repo+'/manifests/'+tag,method='HEAD',headers={'Authorization':'Bearer '+token,'Accept':', '.join(types)})
    with urllib.request.urlopen(req,timeout=20) as f:
        return f.status==200 and f.headers.get('Docker-Content-Digest','').startswith('sha256:')


def test():
    c.sock=c.root/'no-engine.sock'
    names=c.cli('template','list').stdout.decode().splitlines()
    with check('30 unique apps in CLI'):
        require(len(set(names))==len(names)==30,'catalogue size')
        c.cli('template','show','does-not-exist',code=1)
    with c.server():
        items=c.api('templates')
        with check('read-only cannot save or read private files'):
            assert names==[a['name'] for a in items]
            c.request('/api/templates/save',403,'POST',body=b'[]');c.request('/api/templates',401,auth=False)
    images=set()
    for a in items:
        with check('offline compose config: '+a['name']):
            raw=c.cli('template','show',a['name']).stdout.decode()
            require(raw.strip()==a['text'].strip(),'CLI differs')
            for k,v in dict(PORT=a['port'],TZ='Etc/UTC',DATA='./data',PASSWORD='a-long-generated-value',DBPASS='database-password',SECRET='different-random-secret').items():raw=raw.replace('{{'+k+'}}',v)
            assert '{{' not in raw and 'docker.sock' not in raw
            p=subprocess.run(['docker','compose','-p','hemodock-e2e-users-config','-f','-','config','--format','json'],cwd=c.root,input=raw,text=True,capture_output=True,timeout=15)
            require(p.returncode==0,'compose config failed')
            services=json.loads(p.stdout)['services'];app=services['app']
            assert app['ports'] and app['ports'][0]['published']==a['port']
            for service in services.values():
                images.add(service['image'])
                assert service['restart']=='unless-stopped' and not service.get('privileged')
                assert service.get('network_mode')!='host'
                assert all(port['host_ip']=='127.0.0.1' for port in service.get('ports',[]))
                assert ':latest' not in service['image'] or 'latest' in a['notes']
                for key,dep in service.get('depends_on',{}).items():
                    assert dep['condition']=='service_healthy' and services[key]['healthcheck']['test']
            if a['name'] in ('Immich','Nextcloud','Paperless-ngx'):
                assert {'database','redis'}<=set(app['depends_on'])
                if a['name']=='Immich':assert 'immich-machine-learning' in services
            if a['name'] in ('Gitea','WordPress'):assert 'database' in app['depends_on']
            if a['name']=='AdGuard Home':assert len(app['ports'])==3
    if os.getenv('HEMODOCK_TEST_REGISTRY'):
        with concurrent.futures.ThreadPoolExecutor(5) as pool:
            jobs={i:pool.submit(registry,i) for i in sorted(images)}
            for i,job in jobs.items():
                with check('manifest '+i):require(job.result(),'missing manifest')
        print(len(images),'distinct image tags checked')
    with c.server('--allow-actions','--allow-manage'):
        def save(body,status):return c.api('templates/save',status,'POST',body=json.dumps(body).encode())
        with check('invalid, duplicate and remote inputs refused'):
            save([dict(name='bad\n',text='test')],400);save([],400);save([items[0]],409);c.request('/api/templates?server=remote',409)
        with check('custom template saved via recorded job'):
            item=dict(name='<img src=x onerror=alert(1)>',text='services:\n  test:\n    image: example:1\n')
            j=save([item],202)
            for _ in range(120):
                row=next(k for k in c.api('jobs') if k['id']==j['id'])
                if row['state']!='running':break
                time.sleep(.1)
            require(row['state']=='ok','save failed');assert c.api('templates')[-1]['name']==item['name']
            assert c.cli('template','show',item['name']).stdout.decode()==item['text']
        with check('damaged settings do not become empty'):
            path=c.state/'conf/templates.json';path.write_text('[');c.request('/api/templates',503);assert path.read_text()=='['

c.main(test)
