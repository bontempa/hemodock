"""Deny-by-default Docker socket for the loopback registry tests.

Only the generated repository and one standalone fixture are visible. Each
request gets its own upstream connection. Never record headers or payloads.
"""
import contextlib, http.client, http.server, json, re, socket, socketserver, threading
from urllib.parse import parse_qs, unquote, urlsplit, urlencode


class SocketServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args): pass

    def route(self):
        s = self.server
        self.close_connection = True
        if self.headers.get('Transfer-Encoding'):
            self.send_error(400); return
        n = int(self.headers.get('Content-Length', '0'))
        if not 0 <= n <= 1024*1024:
            self.send_error(413); return
        body = self.rfile.read(n)
        url = urlsplit(self.path)
        path = re.sub(r'^/v\d+\.\d+(?=/)', '', unquote(url.path))
        params = parse_qs(url.query, keep_blank_values=True)
        def one(k):
            values = params.get(k, [])
            return values[0] if len(values) == 1 else ''
        method = self.command
        target = self.path
        repo,tag = s.ref.rsplit(':',1)
        def owned(name): return name == s.name or name.startswith((s.name+'-old-',s.name+'-new-'))
        def image(v): return v in s.images or v == s.ref or v.startswith(repo+'@sha256:')
        allowed = False
        if method in ('GET','HEAD'):
            if path in ('/_ping','/version','/info'): allowed=True
            elif path == '/containers/json':
                # Scope at Docker as well as filtering the returned rows below.
                target = url.path+'?'+urlencode(dict(all=1,filters=json.dumps({'name':[s.name]})))
                allowed=True
            elif path in ('/images/json','/networks','/volumes'):
                if path=='/images/json' and 'filters' in params and repo in one('filters'):
                    allowed=True
                else:
                    # The collector doesn't need other Docker resources.
                    target = url.path+'?'+urlencode(dict(filters=json.dumps({
                        'reference' if path=='/images/json' else 'name':[s.ref if path=='/images/json' else s.name]})))
                    allowed=True
            elif path.startswith('/images/') and path.endswith('/json'):
                allowed=image(path[8:-5])
            elif path == '/distribution/'+s.ref+'/json': allowed=True
        if method=='POST' and path=='/images/create':
            allowed=one('fromImage')==repo and one('tag')==tag and 'fromSrc' not in params
        if method=='POST' and path=='/images/'+repo+'/push':allowed=one('tag')==tag
        if method=='POST' and path.endswith('/tag') and path[8:-4] in s.images:
            allowed=one('repo')==repo and (one('tag')==tag or one('tag').startswith('hemodock-previous-'))
        if method=='POST' and path=='/containers/create' and one('name').startswith(s.name+'-new-'):
            obj=json.loads(body);host=obj.get('HostConfig',{})
            allowed=(image(obj['Image']) and host.get('NetworkMode')=='none' and not host.get('Privileged')
                     and not any(host.get(k) for k in ('Binds','Devices','Mounts','VolumesFrom','CapAdd')))
        match=re.fullmatch('/containers/([^/]+)(/[^/]+)?',path)
        if match and match[1] in s.containers:
            suffix=match[2]
            allowed=((method=='GET' and suffix in ('/json','/stats','/logs')) or
                     (method=='POST' and (suffix in ('/start','/stop') or (suffix=='/rename' and owned(one('name'))))) or
                     (method=='DELETE' and not suffix))
        if not allowed:
            s.denied.append((method,path));self.send_error(403);return
        headers={k:self.headers[k] for k in ('Content-Type','X-Registry-Auth') if k in self.headers}
        headers['Connection']='close'
        conn=http.client.HTTPConnection('docker',timeout=60)
        conn.sock=socket.socket(socket.AF_UNIX);conn.sock.settimeout(60);conn.sock.connect(s.upstream)
        try:
            conn.request(method,target,body,headers);resp=conn.getresponse();data=resp.read()
            if path=='/containers/json' and resp.status==200:
                rows=[row for row in json.loads(data) if any(owned(name.lstrip('/')) for name in row['Names'])]
                s.containers.update(row['Id'] for row in rows)
                data=json.dumps(rows).encode()
            if path=='/containers/create' and resp.status==201:s.containers.add(json.loads(data)['Id'])
            s.seen.append((method,path,resp.status))
            self.send_response(resp.status)
            for k in ('Content-Type','Api-Version','Docker-Experimental','Ostype','Docker-Content-Digest'):
                if k in resp.headers:self.send_header(k,resp.headers[k])
            self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
        except (BrokenPipeError,ConnectionResetError):
            # The collector cancels outstanding reads when switching targets.
            if method not in ('GET','HEAD'):raise
        finally:conn.close()

    do_POST=do_GET=do_HEAD=do_DELETE=route


@contextlib.contextmanager
def filtered(path, upstream, name, ref, ids):
    assert name.startswith('hemodock-e2e-registries-') and ref.startswith('127.0.0.1:') and '/hemodock-e2e-registries-' in ref
    with SocketServer(str(path),Handler) as server:
        server.upstream=str(upstream);server.name=name;server.ref=ref;server.images=set(ids)
        server.containers=set();server.denied=[];server.seen=[]
        worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
        try:yield server
        finally:server.shutdown();worker.join();path.unlink(missing_ok=True)
