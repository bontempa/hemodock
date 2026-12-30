"""Image import regression: run with the isolated, loopback-only browse Engine fixture."""
import http.client
import io
import json
import os
import subprocess
import sys
import tarfile
import time
from unittest.mock import patch

import browse as b
import common as c
from transfer import settled

GATE = r'''
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <unistd.h>
static int enabled(const char *which) {
    const char *base=getenv("HD_IMAGE_FAULT");
    char path[4096];
    if (!base || !getenv("HEMODOCK_TRANSFER")) return 0;
    int n=snprintf(path,sizeof path,"%s/%s",base,which);
    return n>0 && n<(int)sizeof path && !access(path,F_OK);
}
int flock(int fd,int operation) {
    static int (*next)(int,int);
    if (!next) next=dlsym(RTLD_NEXT,"flock");
    if (operation==(LOCK_EX|LOCK_NB) && enabled("journal")) {
        const char *state=getenv("HD_IMAGE_STATE");
        char path[64],dst[4096];
        snprintf(path,sizeof path,"/proc/self/fd/%d",fd);
        ssize_t n=readlink(path,dst,sizeof dst);
        if (state && n>=0 && (size_t)n==strlen(state) && !memcmp(dst,state,n)) {
            errno=EIO;
            return -1;
        }
    }
    return next(fd,operation);
}
ssize_t write(int fd,const void *p,size_t n) {
    static ssize_t (*next)(int,const void *,size_t);
    if (!next) next=dlsym(RTLD_NEXT,"write");
    const char status[]="HTTP/1.1 200 OK\r\n";
    if (n>=sizeof status-1 && !memcmp(p,status,sizeof status-1) && enabled("drop")) {
        errno=EPIPE;
        return -1;
    }
    return next(fd,p,n);
}
'''


def source(data):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w') as tar:
        f = tarfile.TarInfo('fictional')
        f.size = len(data)
        tar.addfile(f, io.BytesIO(data))
    return out.getvalue()


def post(body, expected, *, confirmation='', arm=None):
    path = '/api/transfer/image' + ('?replace=' + confirmation if confirmation else '')
    conn = http.client.HTTPConnection(c.host, timeout=30)
    try:
        headers = {'Authorization':'Bearer ' + c.token, 'X-Hemodock':'1', 'Content-Type':'application/octet-stream'}
        if arm:
            conn.putrequest('POST', path)
            for k, v in dict(headers, Expect='100-continue', **{'Content-Length':str(len(body))}).items():
                conn.putheader(k, v)
            conn.endheaders()
            with conn.sock.makefile('rb', buffering=0) as wire:
                line = wire.readline(256)
                c.require(line == b'HTTP/1.1 100 Continue\r\n', 'missing continue: ' + repr(line))
                c.require(wire.readline(256) == b'\r\n', 'malformed continue')
            arm.touch()
            conn.send(body)
        else:
            conn.request('POST', path, body, headers)
        try:
            reply = conn.getresponse()
        except http.client.RemoteDisconnected:
            c.require(expected is None, 'unexpected lost acknowledgement')
            return None
        raw = reply.read()
        c.safe(raw)
        c.require(reply.status == expected, 'unexpected status: ' + str(reply.status))
        return json.loads(raw)
    finally:
        conn.close()
        if arm:
            arm.unlink(missing_ok=True)


def test():
    from pathlib import Path
    c.require(os.environ.get('BROWSE_TEST_SOCKET') == '/run/docker.sock' and
              {line.split(':')[0].strip() for line in Path('/proc/net/dev').read_text().splitlines()[2:]} == {'lo'},
              'requires the isolated Engine and loopback-only network')
    c.sock = Path(os.environ['BROWSE_TEST_SOCKET'])
    tag = 'localhost/' + b.prefix + ':incoming'
    alt = 'localhost/' + b.prefix + ':alternate'
    late = 'localhost/' + b.prefix + ':late'
    dropped = 'localhost/' + b.prefix + ':lost'
    first = str(time.time())
    shim = c.root / 'gate.so'
    subprocess.run(['cc','-Wall','-Wextra','-shared','-fPIC','-x','c','-','-o',str(shim),'-ldl'],
                   input=GATE.encode(), check=True, timeout=30)
    def loads():
        return len(b.docker('events','--since',first,'--until',str(time.time()),'--filter','type=image',
                            '--filter','event=load','--format','{{json .}}').splitlines())
    def inspect(name):
        return b.docker('image','inspect','--format','{{.Id}}',name)
    def pending():
        return c.cli('history-pending').stdout.splitlines()
    def history():
        return json.loads(c.cli('history','--json').stdout)
    def last(state, kind, action):
        settled()
        job = max(c.api('jobs'), key=lambda j:j['id'])
        c.require((job['state'], job['kind'], job['action'], job['target']) == (state, kind, action, 'archive'), 'wrong job receipt')
        return job
    def recorded(ok, kind, action):
        row = history()[0]
        c.require((row['ok'],row['kind'],row['action'],row['target'],row['source']) == (ok,kind,action,'archive','web'), 'wrong durable receipt')
    def seed(name):
        b.docker('import','-',name,stdin=source(name.encode()))
        ident = inspect(name)
        wire = b.docker('save',name)
        b.docker('image','rm',name)
        return ident, wire
    try:
        initial, body = seed(tag)
        b.docker('import','-',alt,stdin=source(b'other'))
        other = inspect(alt)
        late_id, late_body = seed(late)
        drop_id, drop_body = seed(dropped)
        with patch.dict(os.environ, LD_PRELOAD=str(shim), HD_IMAGE_FAULT=str(c.root), HD_IMAGE_STATE=str(c.state)), c.server(*b.opts):
            with c.check('journal refuses before Continue and staging, without any Docker load'):
                c.require(not pending(),'fixture starts with pending history')
                seal = c.state/'actions.sealed'; displaced = c.root/'displaced-seal'; seal.rename(displaced)
                conn = http.client.HTTPConnection(c.host, timeout=12)
                try:
                    conn.putrequest('POST','/api/transfer/image')
                    for key,value in [('Authorization','Bearer '+c.token),('X-Hemodock','1'),
                                      ('Content-Type','application/octet-stream'),('Expect','100-continue'),
                                      ('Content-Length',str(len(body)))]:
                        conn.putheader(key,value)
                    conn.endheaders()
                    with conn.sock.makefile('rb',buffering=0) as wire:
                        c.require(wire.readline(256).startswith(b'HTTP/1.1 503 '),'journal refusal was not the first response')
                    last('failed','image-import','upload')
                    c.require(not (c.state/'transfer').exists() and loads()==0,'refusal staged or loaded an image')
                finally:
                    conn.close();displaced.rename(seal)
                c.require(not history() and not pending(),'pre-admission refusal wrote history')
            with c.check('normal response, job and durable receipt agree; malformed archive causes no load'):
                result = post(body,200)
                c.require(result['created'] == [tag] and inspect(tag)==initial and loads()==1 and not pending(),'load or durable completion missing')
                recorded(True,'image-import','upload');last('ok','image-import','upload')
                post(b'malformed archive',400)
                last('failed','image-import','upload');recorded(False,'image-import','upload')
                c.require(loads()==1 and not pending(),'malformed import escaped')
            with c.check('moved-tag review and confirmed replacement; stale/already-loaded never load'):
                b.docker('tag',alt,tag)
                review = post(body,409)
                c.require(review['confirmation'] and not review['already_loaded'] and len(review['moves'])==1 and inspect(tag)==other and loads()==1,'review changed tags')
                last('ok','image-archive','check');recorded(True,'image-archive','check')
                result = post(body,200,confirmation=review['confirmation'])
                c.require(result['moved']==[tag] and inspect(tag)==initial and loads()==2,'replacement missing or duplicated')
                last('ok','image-import','upload');recorded(True,'image-import','upload')
                for choice in (review['confirmation'],''):
                    repeat = post(body,409,confirmation=choice)
                    c.require(repeat['already_loaded'] and not repeat['confirmation'] and not repeat['moves'],'phantom replacement or approval')
                    last('ok','image-archive','check');recorded(True,'image-archive','check')
                c.require(inspect(tag)==initial and loads()==2 and not pending(),'repeat loaded again')
            with c.check('late journal failure returns uncertain; web and CLI fenced; resolve once without load'):
                before = len(history())
                reply = post(late_body,503,arm=c.root/'journal')
                c.require(reply['outcome']=='uncertain' and 'before retrying' in reply['error'],'late failure not actionable')
                job = last('failed','image-import','upload')
                hold = pending()
                c.require('outcome uncertain' in job['output'] and len(hold)==1 and b'claimed=1' in hold[0] and len(history())==before,'uncertainty not durably fenced')
                c.require(inspect(late)==late_id and loads()==3,'late effect not independently visible')
                refusal = post(late_body,409)
                c.require('pending' in refusal['error'] and 'confirmation' not in refusal,'web retry not fenced')
                last('failed','image-import','upload')
                path = c.root/'fixture.tar'; path.write_bytes(late_body)
                c.cli('image','import',str(path),'--replace',code=1)
                c.require(pending()==hold and len(history())==before and loads()==3,'retry consumed hold or loaded again')
                ticket = hold[0].split()[0].decode()
                c.cli('history-resolve',ticket,'ok'); c.cli('history-resolve',ticket,'ok',code=1)
                c.require(not pending() and len(history())==before+1 and loads()==3,'recovery duplicated action or receipt')
                recorded(True,'image-import','upload')
            with c.check('lost acknowledgement preserves successful job and history; repeat cannot reload'):
                before = len(history())
                post(drop_body,None,arm=c.root/'drop')
                last('ok','image-import','upload'); recorded(True,'image-import','upload')
                c.require(loads()==4 and inspect(dropped)==drop_id and not pending() and len(history())==before+1,'lost acknowledgement changed outcome')
                c.require(post(drop_body,409)['already_loaded'],'lost acknowledgement retry was not a no-op')
                last('ok','image-archive','check'); recorded(True,'image-archive','check')
                c.require(loads()==4 and len(history())==before+2,'lost acknowledgement led to duplicate load')
    finally:
        for name in (tag,alt,late,dropped):
            try: b.docker('image','rm',name)
            except subprocess.CalledProcessError: pass


if __name__ == '__main__':
    c.main(test)
