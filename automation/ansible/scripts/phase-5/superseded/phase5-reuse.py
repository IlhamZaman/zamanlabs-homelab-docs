#!/usr/bin/env python3
"""Phase 5.5 health rehearsal. Run as izaman on Alma-MGMT.
plan checks local files and targets. preview takes two consecutive samples.
No update, failover, service restart, reboot or installation mode.
"""
import argparse
import ast
import contextlib
import fcntl
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import textwrap
from types import SimpleNamespace

ROOT = Path('/home/izaman/homelab/ansible')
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
    'scripts/check-client-endpoints.py': 'e85e25ab3775fb2f8d5b309d18d9ea365eed0ada846a6a8a86761a1d18b446ad',
}
DOCKER = {'kuma-homepage': ('Homepage','Uptime Kuma'), 'immich': ('Immich',),
          'rocky-gitea': ('Gitea',), 'hermes-agent': ('Honcho',)}
CLUSTER = ('jellyfin-k3s-main','jellyfin-k3s-failover','jellyfin-k3s-control-plane')
MINIMUM = {'Homepage':1,'Uptime Kuma':1,'Immich':4,'Gitea':1,'Honcho':4}

def need(ok, reason):
    if not ok:
        raise SystemExit('STOP: '+reason)

def inputs():
    need(os.getuid()==os.geteuid()!=0 and pwd.getpwuid(os.getuid()).pw_name=='izaman'
         and socket.gethostname().split('.')[0]=='alma-mgmt','Use izaman on Alma-MGMT without sudo.')
    for d in (ROOT,ROOT/'scripts',ROOT/'playbooks',ROOT/'playbooks/tasks'):
        st=d.lstat()
        need(d.resolve()==d and stat.S_ISDIR(st.st_mode) and st.st_uid==os.getuid()
             and not st.st_mode & 0o022, 'Review permissions on '+str(d))
    data={}
    for name,digest in PINS.items():
        path=ROOT/name
        s=path.lstat()
        need(stat.S_ISREG(s.st_mode) and 0<s.st_size<200000 and s.st_uid==os.getuid()
             and not s.st_mode & 0o7022 and s.st_nlink==1,'Review '+name)
        if name.endswith('.py'):
            need(stat.S_IMODE(s.st_mode)==0o700,'Expected mode 0700 on '+name)
        raw=path.read_bytes()
        need(hashlib.sha256(raw).hexdigest()==digest, 'Changed since 5.4: '+name)
        data[name]=raw.decode('utf-8')
    return data

def literal(src,key):
    values=[ast.literal_eval(a.value) for a in ast.parse(src).body if isinstance(a,ast.Assign)
            and len(a.targets)==1 and isinstance(a.targets[0],ast.Name) and a.targets[0].id==key]
    need(len(values)==1,'Missing or ambiguous constant '+key)
    return values[0]

def health_api(src):
    # Load only selected definitions from the pinned file. No package code or CLI.
    names={'playbook','report','execute','checked','public_health','need'}
    defs=[a for a in ast.parse(src).body if isinstance(a,ast.FunctionDef) and a.name in names]
    need(len(defs)==len(names),'K3s health API mismatch.')
    ns={key:literal(src,key) for key in ('CONFIG','GROUP','NODES','PROBE')}
    need(set(ns['NODES'])==set(CLUSTER) and ns['GROUP']=='jellyfin_k3s_cluster','K3s targets changed.')
    ns.update(os=os,re=re,signal=signal,subprocess=subprocess,http=http)
    exec(compile(ast.Module(body=defs,type_ignores=[]),'<reviewed health functions>','exec'),ns)
    return SimpleNamespace(**{name:ns[name] for name in names|{'CONFIG'}})

def once(src,old,new):
    need(src.count(old)==1,'Unexpected health task layout.')
    return src.replace(old,new)

def docker_files(data):
    src=data['playbooks/check-services.yml']
    book=src[src.index('- name: Check Docker application health'):src.index('- name: Check Monitoring LXC services')]
    need(book.count('\n  hosts:')==1,'Docker scope mismatch.')
    # Do not follow HTTP redirects or use .netrc. Use the verified direct dashboard path.
    book=once(book,':3001/"',':3001/dashboard"')
    task=data['playbooks/tasks/check-docker-application.yml']
    task=once(task,'follow_redirects: safe','follow_redirects: none\n        use_netrc: false')
    task=once(task,'{{ docker_app.name }}: {{ docker_members | length }} running container(s); configured health checks and endpoint probe passed',
              'D55 {{ inventory_hostname }} {{ docker_app.name }} {{ docker_members | length }}')
    # Check dynamic includes during local plan as well.
    syntax='- hosts: localhost\n  gather_facts: false\n  tasks:\n    - ansible.builtin.import_tasks: tasks/check-docker-application.yml\n'
    return {'docker.yml':book, 'tasks/check-docker-application.yml':task, 'include.yml':syntax}

def storage_code(data):
    # Extract only the reviewed shared read functions, never the updater tasks.
    src=data['playbooks/update-truenas.yml']
    common=textwrap.dedent(src.split('    tn_common_code: |\n',1)[1].split('    tn_inspect_code: |',1)[0])
    service=literal(data['scripts/check-service-policy.py'],'PROBE').split('\nresults=[]',1)[0]
    # Keep each helper's call() function in a separate namespace.
    code=common+'\nsvc={}\nexec('+repr(service)+',svc)\n'+"""
try:
    if not ready():
        stop('MIDDLEWARE_NOT_READY')
    if svc['state']('SMB') != 'running':
        stop('SMB_NOT_RUNNING_OR_UNKNOWN')
    digest,count,alerts=health()
    print('ONLINE:%d:%d:%s' % (count,alerts,digest))
except Exception:
    stop('STORAGE_QUERY_UNKNOWN')
"""
    compile(code,'<storage read>','exec')
    need(not any(s in code for s in ('{{','{%','{#','update.run','system.reboot')), 'Unexpected NAS code.')
    return code

def nas_book(code):
    cmd="/usr/bin/timeout -k 3s 210s /usr/bin/python3 -I -B - <<'NAS55'\n"+code+"\nNAS55\n"
    return [dict(name='TrueNAS read-only storage health',hosts='truenas',gather_facts=False,become=True,tasks=[
        {'name':'Check middleware, SMB, pools and alert levels','ansible.builtin.raw':cmd,
         'register':'storage55','changed_when':False,'no_log':True,'diff':False},
        {'name':'Require restricted evidence','ansible.builtin.assert':{'quiet':True,'that':[
            "storage55.stdout | trim is match('^([A-Z_]{1,48}|ONLINE:[1-9][0-9]*:[0-9]+:[a-f0-9]{64})$')"]},
         'no_log':True},
        {'name':'Return storage status only','ansible.builtin.debug':{'msg':'N55 {{ storage55.stdout | trim }}'}}])]

def controller_result(rc,out):
    need(rc!=250 and out.strip(), 'Ansible controller error or empty output (rc='+str(rc)+'). No usable sample.')
    return rc,out

def recap(output,hosts):
    need(output.count('PLAY RECAP')==1,'Incomplete Ansible recap.')
    rows=re.findall(r'^([\w.-]+)\s*:\s*ok=(\d+)\s+changed=(\d+)\s+unreachable=(\d+)\s+failed=(\d+)\s+skipped=\d+\s+rescued=(\d+)\s+ignored=(\d+)\s*$',
                    output.split('PLAY RECAP')[1],re.M)
    need(sorted(r[0] for r in rows)==sorted(hosts),'Incomplete or unexpected host list in recap.')
    for host,ok,*bad in rows:
        need(int(ok)>0 and all(x=='0' for x in bad),host+' failed, unreachable, changed or incomplete.')

def docker_evidence(rc,out):
    matches=re.findall(r'"msg"\s*:\s*"D55 ([\w.-]+) ([A-Za-z ]+) (\d+)"',out)
    result={}
    for host,apps in DOCKER.items():
        for app in apps:
            counts=[int(n) for h,a,n in matches if (h,a)==(host,app)]
            need(len(counts)==1 and counts[0]>=MINIMUM[app],host+' / '+app+' failed or missing Docker evidence.')
            result[app]=counts[0]
    need(len(matches)==len(result) and rc==0,'Unexpected Docker result.')
    recap(out,DOCKER)
    return result

def storage_evidence(rc,out):
    found=re.findall(r'"msg"\s*:\s*"N55 ([A-Za-z0-9_:]+)"',out)
    need(rc==0 and len(found)==1,'TrueNAS connection, permission or storage evidence incomplete.')
    value=found[0]
    if value in ('SMB_NOT_RUNNING_OR_UNKNOWN','MIDDLEWARE_NOT_READY','POOL_LIST_UNKNOWN',
                 'POOL_UNHEALTHY','POOL_ID_UNKNOWN','ALERT_LIST_UNKNOWN','ALERT_LEVEL_UNKNOWN',
                 'CRITICAL_ALERT','STORAGE_QUERY_UNKNOWN'):
        raise SystemExit('STOP: TrueNAS '+value)
    m=re.fullmatch(r'ONLINE:([1-9][0-9]*):([0-9]+):([0-9a-f]{64})',value)
    need(m,'Invalid TrueNAS result.')
    recap(out,['truenas'])
    return int(m[1]),int(m[2]),m[3]

def compare(a,b):
    need(a['apps']==b['apps'],'Docker member counts changed. Review the two samples.')
    need(a['pool']==b['pool'],'TrueNAS pool count or identity changed.')
    if a['alerts']!=b['alerts']:
        print('NOTICE: Nonblocking alert count changed.')
    if a['placement']!=b['placement']:
        print('NOTICE: Healthy Jellyfin placement changed.')
    if a['view']!=b['view']:
        print('NOTICE: etcd leader or membership evidence changed between samples.')
        raise SystemExit('STOP: Recheck cluster stability before proceeding.')

def tests(k):
    def fake(hosts):
        return '\nPLAY RECAP ***\n'+''.join(h+' : ok=3 changed=0 unreachable=0 failed=0 skipped=0 rescued=0 ignored=0\n' for h in hosts)
    docker=''.join('"msg": "D55 %s %s %s"\n'%(h,a,MINIMUM[a]) for h in DOCKER for a in DOCKER[h])+fake(DOCKER)
    nas='"msg": "N55 ONLINE:1:0:'+'a'*64+'"'+fake(['truenas'])
    lines=['"msg": "K44 '+h+' 0 '+('MAIN_OK' if h==CLUSTER[2] else 'MOUNT_OK')+':2382:'+'b'*64+'"' for h in CLUSTER]
    cluster='\n'.join(lines)+fake(CLUSTER)
    apps=docker_evidence(0,docker)
    n,a,d=storage_evidence(0,nas)
    with contextlib.redirect_stdout(io.StringIO()):
        host,view=k.report(0,cluster)
        need(k.report(0,cluster.replace('MAIN_OK','FAILOVER_OK'))[0]==CLUSTER[1],'Placement test failed.')
    sample=dict(apps=apps,pool=(n,d),alerts=a,placement=host,view=view)
    compare(sample,sample)
    cases=[(controller_result,250,docker),(controller_result,1,"")]
    for h in DOCKER:
        cases.append((docker_evidence,0,docker.replace('D55 '+h,'missing')))
    for s in (docker.replace('Immich 4','Immich 3'),docker.replace('rescued=0','rescued=1'),
              docker.replace('changed=0','changed=1'),docker.split('PLAY RECAP')[0],docker+docker):
        cases.append((docker_evidence,0,s))
    cases.append((docker_evidence,1,docker))
    for label in ('SMB_NOT_RUNNING_OR_UNKNOWN','POOL_UNHEALTHY','ALERT_LEVEL_UNKNOWN','CRITICAL_ALERT',
                  'MIDDLEWARE_NOT_READY','STORAGE_QUERY_UNKNOWN','ONLINE:0:0:'+'a'*64,'UNKNOWN'):
        cases.append((storage_evidence,0,nas.replace('ONLINE:1:0:'+'a'*64,label)))
    cases.extend([(storage_evidence,0,nas+nas),(storage_evidence,1,nas),(storage_evidence,0,''),
                  (k.report,1,cluster),(k.report,0,cluster.replace(lines[0],'')),(k.report,0,cluster+cluster),
                  (k.report,0,cluster.replace('b'*64,'a'*64,1)),(k.report,0,cluster.replace('MAIN_OK','BLOCK_PVC')),
                  (compare,sample,dict(sample,apps={})),(compare,sample,dict(sample,pool=(n,'c'*64))),
                  (compare,sample,dict(sample,view='d'*64))])
    for fn,x,y in cases:
        with contextlib.redirect_stdout(io.StringIO()):
            try: fn(x,y)
            except SystemExit: continue
            raise SystemExit('STOP: missed an offline failure case.')
    print('PASS: both Jellyfin placements, stable samples and',len(cases),'offline stop cases.',flush=True)

def locked_check():
    need(not os.path.lexists(ROOT.parent/'ansible-backups/.backup-active'),'Backup marker present. Leave it in place.')

def run(mode):
    need(mode in ('plan','preview'),'Unsupported mode.')
    data=inputs()
    k=health_api(data['scripts/maintenance-k3s.py'])
    tests(k)
    ap=shutil.which('ansible-playbook')
    need(ap,'ansible-playbook missing from PATH.')
    binary=str(Path(ap).absolute())
    with tempfile.TemporaryDirectory(prefix='health55-') as t:
        d=Path(t)
        env=dict(PATH=os.environ['PATH'],HOME=str(Path.home()),LANG='C.UTF-8',
                 ANSIBLE_CONFIG=str(d/'ansible.cfg'),ANSIBLE_NOCOLOR='1',ANSIBLE_DEBUG='False',
                 ANSIBLE_INVENTORY_ENABLED='ini',ANSIBLE_LOCAL_TEMP=str(d/'tmp'))
        files=docker_files(data)
        files.update({'inventory.ini':data['inventory.ini'],'ansible.cfg':k.CONFIG+'pipelining = True\n',
                      'storage.yml':json.dumps(nas_book(storage_code(data))),
                      'cluster.yml':json.dumps(k.playbook())})
        (d/'tasks').mkdir()
        for name,content in files.items(): (d/name).write_text(content,encoding='utf-8')
        rc,_=k.execute([binary,'-i','inventory.ini','include.yml','--syntax-check'],d,env,60)
        need(rc==0,'Docker task include failed syntax validation.')
        cmds={}
        for book,hosts in [('docker',DOCKER),('cluster',CLUSTER),('storage',['truenas'])]:
            cmds[book]=k.checked(binary,d,env,book+'.yml',hosts)
            print('PASS:',book,'syntax and exact hosts:',', '.join(hosts),flush=True)
        print('PASS: 16 pinned inputs. Five Docker applications, three K3s servers and TrueNAS.')
        if mode=='plan':
            print('PLAN OK. Local checks only. No playbook tasks or project changes.')
            return
        def sample(label):
            need(inputs()==data,'Inputs changed.')
            locked_check()
            def query(name,seconds):
                print(label+' / '+name,flush=True)
                locked_check()
                return controller_result(*k.execute(cmds[name],d,env,seconds))
            apps=docker_evidence(*query('docker',240))
            print('PASS: Docker runtime, configured health and endpoints. Members per app:',
                  ', '.join(a+'='+str(n) for a,n in apps.items()),flush=True)
            rc,out=query('cluster',225)
            host,view=k.report(rc,out)
            recap(out,CLUSTER)
            old=signal.signal(signal.SIGALRM,deadline)
            try:
                signal.alarm(18)
                k.public_health()
            finally:
                signal.alarm(0)
                signal.signal(signal.SIGALRM,old)
            n,a,digest=storage_evidence(*query('storage',245))
            print('PASS: TrueNAS middleware ready, SMB running, healthy online pools:',n,
                  'nonblocking alerts:',a,'blocking alerts: 0.',flush=True)
            return dict(apps=apps,pool=(n,digest),alerts=a,placement=host,view=view)
        fd=os.open(ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError: raise SystemExit('STOP: project maintenance lock busy.')
            print('Two read-only samples. No intervening maintenance.',flush=True)
            first=sample('Sample 1')
            second=sample('Sample 2')
            compare(first,second)
            need(inputs()==data,'Inputs changed during preview.')
            print('PREVIEW OK. Two complete health samples. No update, repair, reboot or project change.')
            print('This rehearsal does not demonstrate recovery after actual maintenance.')
        finally: os.close(fd)

def deadline(*_):
    raise SystemExit('STOP: Jellyfin HTTPS timeout.')

if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=['plan','preview'],nargs='?',default='plan')
    try: run(parser.parse_args().mode)
    except subprocess.TimeoutExpired: sys.exit('STOP: Ansible timed out. Check for unfinished probes before retrying.')
    except (OSError,http.client.HTTPException) as e: sys.exit('STOP: file, connection or HTTP problem ('+type(e).__name__+').')
    except KeyboardInterrupt: sys.exit('STOP: interrupted.')
