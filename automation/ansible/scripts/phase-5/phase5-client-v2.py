#!/usr/bin/env python3
"""Ansible Configuration Revamp 5.4: read-only client checks from Alma-MGMT.
plan = local verification only. preview = DNS and unauthenticated GETs.
This baseline does not install policy, run playbooks or start maintenance.
"""
import argparse
import fcntl
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path
import pwd
import secrets
import signal
import socket
import ssl
import stat
import sys
import struct
from urllib.parse import urlsplit

ROOT=Path('/home/izaman/homelab/ansible')
DNS='192.168.1.239'
PVE='pve.home.arpa'
PVE_IP='192.168.1.242'
PUBLIC='jf.zaman-labs.dev'
PINS = {
    'inventory.ini': '5c86202886f0b41d0f08624d84110e344f2f948f0952089b9d7761149e70af85',
    'playbooks/update-apt.yml': 'b0e1f4df8c8a97c8e2f2a2b97ec6492b212c28b0bf8f7d0ba44ee51d0b65f659',
    'playbooks/reboot-vms.yml': 'b1eb049b1e7665a4b73241658e8208b5e2aa13273c531e481ff72bd5cb594129',
    'playbooks/check-services.yml': '029c2bbd837783a2f549375d344f643e0f1f0a17acecbe9c749660f54fe2a41c',
    'playbooks/maintenance-linux.yml': '92803cfdc8cd3ee00705770cc5da8b10b1a6a2c5461706a609fd55874afe3e9a',
    'playbooks/maintenance-nas.yml': 'f4223b3f6fedfbd388d688e60b8979fbcbff7be481bbee4be135afbe6f1c740e',
    'playbooks/maintenance-backup.yml': '6a5ca60a5636ddebdbb0f49e1065d67df369d77367f7addeff58ae536f98c650',
    'playbooks/health-check.yml': 'b6d267eff9a7bf10e224298d535b55cf0439b8537411bfbfe04551498de88ee3',
    'playbooks/truenas-health-check.yml': 'cb3846fa20100bada0447e5adfe29740ad3812694056d1e1f853cdf4ec7ae08a',
    'playbooks/tasks/check-docker-application.yml': '2d2a435f9ff82f581683e7732fbc4c2b177c9177ecf620a65050bf3478f9bd05',
    'playbooks/reboot-report.yml': '6bdfe849b4f3f9e970e57565d26b6d217a0ab08851c374703db975be90ef875d',
    'scripts/maintenance.sh': '4a5205b069bd7a424167298b435fc07d30533d7771d6eff3795edb3b1edd3aa6',
    'scripts/check-service-policy.py': '83d27fb2017a8dacd97ffb45c77ae640ade8bbd6c3bdba13287cbe5f79536d1e',
    'playbooks/update-truenas.yml': '6068d5112ff65afe3483ac014508b990c65282d0bacf3a45722afa6440c5c631',
    'scripts/maintenance-k3s.py': '63d13bf05d78525098fb8f84835ac366845dc858aba84c0cadafd3f4237191de',
}

# Only fixed destinations. Only one fixed Kuma LAN dashboard hop. No cookies, credentials or body logging.
ENDPOINTS = (
    ('Jellyfin HTTPS','https://jf.zaman-labs.dev/health','jellyfin'),
    ('Gitea LAN','http://192.168.1.229:3000/api/healthz','gitea'),
    ('Gitea HTTPS','https://git.zaman-labs.dev/api/healthz','gitea'),
    ('Immich LAN','http://192.168.1.208:2283/api/server/ping','immich'),
    ('Immich HTTPS','https://immich.zaman-labs.dev/api/server/ping','immich'),
    ('Homepage LAN','http://192.168.1.226:3000/api/healthcheck','status'),
    ('Kuma LAN','http://192.168.1.226:3001/','kuma'),
    ('File Browser HTTPS','https://files.zaman-labs.dev/','page'),
    ('Homepage HTTPS','https://homepage.zaman-labs.dev/','access'),
    ('Kuma HTTPS','https://kuma.zaman-labs.dev/','access'),
)

class EvidenceError(Exception): pass

def require(ok,reason):
    if not ok: raise EvidenceError(reason)

def verify():
    require(os.getuid()==os.geteuid()!=0 and pwd.getpwuid(os.getuid()).pw_name=='izaman'
            and socket.gethostname().split('.')[0]=='alma-mgmt','Use izaman on Alma-MGMT without sudo.')
    require(ROOT.resolve()==ROOT,'Unexpected project location.')
    for name,digest in PINS.items():
        p=ROOT/name
        s=p.lstat()
        require(p.resolve()==p and stat.S_ISREG(s.st_mode) and s.st_uid==os.getuid()
                and not s.st_mode & 0o022 and 0<s.st_size<200000,'Review file permissions: '+name)
        require(hashlib.sha256(p.read_bytes()).hexdigest()==digest,'Changed since Phase 5.3: '+name)

def encoded(name):
    return b''.join(bytes([len(part)])+part.encode('ascii') for part in name.split('.'))+b'\0'

def dns_name(buf,offset):
    parts=[]
    end=None
    seen=set()
    while offset<len(buf) and offset not in seen and len(seen)<128:
        seen.add(offset)
        n=buf[offset]
        offset+=1
        if n==0:
            return b'.'.join(parts).lower(),end if end is not None else offset
        if n & 192 == 192:
            require(offset<len(buf),'DNS_FORMAT')
            if end is None: end=offset+1
            ptr=((n & 63)<<8)+buf[offset]
            require(ptr<offset-1,'DNS_POINTER')
            offset=ptr
        else:
            require(0<n<=63 and offset+n<=len(buf),'DNS_FORMAT')
            label=buf[offset:offset+n]
            require(b'.' not in label,'DNS_FORMAT')
            parts.append(label)
            offset+=n
    raise EvidenceError('DNS_FORMAT')

def decode(buf,ident,host):
    require(len(buf)>=12,'DNS_SHORT')
    qid,flags,questions,count,_,_=struct.unpack_from('!6H',buf)
    require(qid==ident and (flags & 0xf800)==0x8000 and questions==1,'DNS_HEADER')
    require(not flags & 512,'DNS_TRUNCATED')
    require(not flags & 15,'DNS_RCODE_'+str(flags & 15))
    name,at=dns_name(buf,12)
    require(name==host.encode('ascii') and buf[at:at+4]==b'\x00\x01\x00\x01','DNS_QUESTION')
    at+=4
    addresses={}
    aliases={}
    for i in range(count):
        owner,at=dns_name(buf,at)
        require(at+10<=len(buf),'DNS_SHORT')
        typ,cls,ttl,size=struct.unpack_from('!HHIH',buf,at)
        at+=10
        require(at+size<=len(buf),'DNS_SHORT')
        if cls==1 and typ==1:
            require(size==4,'DNS_A_FORMAT')
            addresses.setdefault(owner,set()).add(str(ipaddress.IPv4Address(buf[at:at+4])))
        if cls==1 and typ==5:
            target,end=dns_name(buf,at)
            require(end==at+size and owner not in aliases,'DNS_ALIAS_FORMAT')
            aliases[owner]=target
        at+=size
    if host==PVE:
        require(flags & 1024,'DNS_NOT_AUTHORITATIVE')
        require(name not in aliases and addresses.get(name)=={PVE_IP},'DNS_WRONG_PVE_ADDRESS')
        return 'authoritative '+PVE_IP
    seen=set()
    while name in aliases:
        require(name not in seen and name not in addresses,'DNS_ALIAS_LOOP')
        seen.add(name)
        name=aliases[name]
    result=addresses.get(name,set())
    require(result,'DNS_NO_A_RECORD')
    require(all(ipaddress.ip_address(s).is_global and not ipaddress.ip_address(s).is_multicast
                for s in result),'DNS_NONPUBLIC_ANSWER_REVIEW_SPLIT_DNS')
    return 'public A record'

def read_exact(sock,n):
    data=bytearray()
    while len(data)<n:
        part=sock.recv(n-len(data))
        require(part,'DNS_SHORT')
        data.extend(part)
    return bytes(data)

def direct(host,tcp):
    ident=secrets.randbits(16)
    msg=struct.pack('!6H',ident,256,1,0,0,0)+encoded(host)+struct.pack('!HH',1,1)
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM if tcp else socket.SOCK_DGRAM) as sock:
        sock.settimeout(4)
        sock.connect((DNS,53))
        if tcp:
            sock.sendall(struct.pack('!H',len(msg))+msg)
            reply=read_exact(sock,struct.unpack('!H',read_exact(sock,2))[0])
        else:
            sock.send(msg)
            reply=sock.recv(65535)
    return decode(reply,ident,host)

def normal(host):
    ips={a[4][0] for a in socket.getaddrinfo(host,None,socket.AF_INET,socket.SOCK_STREAM)}
    require(ips,'NO_IPV4_RESULT')
    if host==PVE:
        require(ips=={PVE_IP},'WRONG_PVE_ADDRESS')
        return PVE_IP
    return 'IPv4 result'

def body_check(kind,code,data,location):
    if 300<=code<400:
        if kind=='access':
            u=urlsplit(location)
            if (u.scheme=='https' and (u.hostname or '').endswith('.cloudflareaccess.com')
                and u.path.startswith('/cdn-cgi/access/login/') and u.username is None and u.password is None):
                return 'EDGE','Access login redirect only'
        raise EvidenceError('REDIRECT_'+str(code))
    require(code==200,'HTTP_'+str(code))
    require(kind!='access','HTTP_200_CHECK_ACCESS_POLICY')
    if kind=='page': return 'ROUTE','HTTP 200 only'
    if kind=='status': return 'ROUTE','health URL HTTP 200 only'
    require(len(data)<=32768,'BODY_TOO_LARGE')
    if kind=='jellyfin':
        require(data.strip()==b'Healthy','HEALTH_BODY_MISMATCH')
    else:
        try: obj=json.loads(data)
        except (ValueError,RecursionError): raise EvidenceError('UNEXPECTED_JSON')
        field,expected={'gitea':('status','pass'),'immich':('res','pong')}[kind]
        require(isinstance(obj,dict) and obj.get(field)==expected,'JSON_HEALTH_MISMATCH')
    return 'PASS','HTTP 200 and expected body'

KUMA_ROOT='http://192.168.1.226:3001/'
KUMA_DASHBOARD=KUMA_ROOT+'dashboard'

def kuma_destination(locations):
    require(len(locations)==1,'KUMA_MISSING_OR_MULTIPLE_LOCATIONS')
    target=locations[0]
    if target in ('/dashboard',KUMA_DASHBOARD):
        return KUMA_DASHBOARD
    if target.startswith('/') and not target.startswith('//'):
        raise EvidenceError('KUMA_OTHER_LOCAL_PATH')
    raise EvidenceError('KUMA_UNAPPROVED_LOCATION')

def endpoint(url,kind):
    if kind!='kuma':
        return request_once(url,kind)
    require(url==KUMA_ROOT,'KUMA_ORIGIN')
    tag,detail=request_once(url,'kuma-root')
    if tag!='DASHBOARD': return tag,detail
    tag,detail=request_once(KUMA_DASHBOARD,'page')
    return tag,'HTTP 302 to /dashboard, then HTTP 200 only'

def request_once(url,kind):
    u=urlsplit(url)
    if u.scheme=='https':
        conn=http.client.HTTPSConnection(u.hostname,443,timeout=5,context=ssl.create_default_context())
    else:
        conn=http.client.HTTPConnection(u.hostname,u.port,timeout=5)
    try:
        conn.request('GET',u.path,headers={'Accept-Encoding':'identity','Connection':'close',
                                         'User-Agent':'ZamanLabs-Service-Check/5.4'})
        with conn.getresponse() as r:
            if kind=='kuma-root':
                if r.status==302:
                    return 'DASHBOARD',kuma_destination([v for k,v in r.getheaders() if k.lower()=='location'])
                kind='page'
            data=r.read(32769) if r.status==200 and kind in ('jellyfin','immich','gitea') else b''
            return body_check(kind,r.status,data,r.getheader('Location',''))
    finally:
        conn.close()

def tests():
    passed=0
    def test(fn,ok):
        nonlocal passed
        try: fn()
        except EvidenceError: require(not ok,'Positive self-test failed')
        else: require(ok,'Negative self-test failed')
        passed+=1
    def packet(name,ip,flags=0x8580):
        return (struct.pack('!6H',17,flags,1,1,0,0)+encoded(name)+struct.pack('!HH',1,1)+
                struct.pack('!HHHIH',0xc00c,1,1,30,4)+socket.inet_aton(ip))
    good=packet(PVE,PVE_IP)
    for raw,ok in [(good,True),(good[:-1],False),(packet(PVE,'192.168.1.240'),False),
                   (packet(PVE,PVE_IP,0x8180),False),(packet(PVE,PVE_IP,0x8583),False),
                   (packet(PVE,PVE_IP,0x8780),False),(good[:12]+b'\xc0\x0c',False),
                   (packet(PUBLIC,PVE_IP),False),(b'',False)]:
        test(lambda:decode(raw,17,PVE),ok)
    test(lambda:decode(good,18,PVE),False)
    test(lambda:decode(packet(PUBLIC,'1.1.1.1'),17,PUBLIC),True)
    test(lambda:decode(packet(PUBLIC,PVE_IP),17,PUBLIC),False)
    for kind,data in [('gitea',b'{"status":"pass"}'),('immich',b'{"res":"pong"}'),('jellyfin',b'Healthy\n')]:
        test(lambda:body_check(kind,200,data,''),True)
        test(lambda:body_check(kind,200,b'<html>Login</html>',''),False)
        test(lambda:body_check(kind,503,data,''),False)
    for kind,code,url,ok in [('access',302,'https://team.cloudflareaccess.com/cdn-cgi/access/login/x',True),
                             ('access',302,'https://example.com/login',False),('access',200,'',False),
                             ('page',200,'',True),('page',302,'',False),('status',200,'',True),
                             ('gitea',200,'',False)]:
        test(lambda:body_check(kind,code,b'{"status":"fail"}',url),ok)
    for locations,ok in [(['/dashboard'],True),([KUMA_DASHBOARD],True),([],False),
                         (['/dashboard','/dashboard'],False),(['/'],False),(['/login'],False),
                         (['//example.com/dashboard'],False),(['http://192.168.1.226:3000/dashboard'],False),
                         (['/dashboard?secret=hidden'],False),(['https://example.com/dashboard'],False)]:
        test(lambda:kuma_destination(locations),ok)
    return passed

def timeout_handler(*args):
    raise TimeoutError()

def preview():
    tally=dict(PASS=0,ROUTE=0,EDGE=0,REVIEW=0)
    def sample(label,fn,*args):
        signal.alarm(12)
        try:
            res=fn(*args)
            tag,detail=res if isinstance(res,tuple) else ('PASS',res)
        except EvidenceError as exc: tag,detail='REVIEW',str(exc)
        except TimeoutError: tag,detail='REVIEW','TIMEOUT'
        except socket.gaierror: tag,detail='REVIEW','RESOLUTION_FAILURE'
        except ssl.SSLCertVerificationError: tag,detail='REVIEW','CERTIFICATE_CHECK_FAILED'
        except ssl.SSLError: tag,detail='REVIEW','TLS_ERROR'
        except ConnectionRefusedError: tag,detail='REVIEW','CONNECTION_REFUSED'
        except (OSError,http.client.HTTPException,ValueError): tag,detail='REVIEW','CONNECTION_OR_PROTOCOL_ERROR'
        finally: signal.alarm(0)
        tally[tag]+=1
        print(tag,label,detail,flush=True)
    prev=signal.signal(signal.SIGALRM,timeout_handler)
    try:
        for host in (PVE,PUBLIC):
            for tcp in (False,True): sample('Technitium '+('TCP ' if tcp else 'UDP ')+host,direct,host,tcp)
            sample('Alma-MGMT resolver '+host,normal,host)
        for label,url,kind in ENDPOINTS: sample(label,endpoint,url,kind)
    finally: signal.signal(signal.SIGALRM,prev)
    print('Summary:', ' '.join(k+'='+str(v) for k,v in tally.items()))
    print('ROUTE = HTTP status only. EDGE = login redirect only. Neither confirms application health.')
    require(not tally['REVIEW'],'Review the marked results. No policy or project changes.')
    print('PREVIEW OK. No policy or project changes.')

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',nargs='?',choices=('plan','preview'),default='plan')
    mode=parser.parse_args().mode
    verify()
    print('PASS: %d Phase 5.3 files and %d offline cases.'%(len(PINS),tests()))
    print('Technitium',DNS,'UDP/TCP and system IPv4 lookups for',PVE,'and',PUBLIC)
    if mode=='plan':
        for label,url,kind in ENDPOINTS: print(label,url,kind)
        print('PLAN OK. No DNS queries or HTTP requests.')
        return
    fd=os.open(ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise EvidenceError('Maintenance lock busy.')
        require(not os.path.lexists(ROOT.parent/'ansible-backups/.backup-active'),'Backup marker present.')
        verify()
        preview()
    finally: os.close(fd)

if __name__=='__main__':
    try: main()
    except EvidenceError as exc: sys.exit('STOP: '+str(exc))
    except OSError as exc: sys.exit('STOP: local file or system error '+str(exc.errno))
    except KeyboardInterrupt: sys.exit('STOP: interrupted')
