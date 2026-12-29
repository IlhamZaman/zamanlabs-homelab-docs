#!/usr/bin/env python3
"""Weekly application, storage and service policy checks. Run as izaman on Alma-MGMT.
plan validates local files. nas checks only TrueNAS. preview takes two consecutive samples.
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
    'playbooks/check-services.yml': '595cca65182f896c21cea5d48720ce4d84dccdf31e103765529638aa5cfd4d69',
    'playbooks/maintenance-linux.yml': '92803cfdc8cd3ee00705770cc5da8b10b1a6a2c5461706a609fd55874afe3e9a',
    'playbooks/maintenance-nas.yml': 'f4223b3f6fedfbd388d688e60b8979fbcbff7be481bbee4be135afbe6f1c740e',
    'playbooks/maintenance-backup.yml': '6a5ca60a5636ddebdbb0f49e1065d67df369d77367f7addeff58ae536f98c650',
    'playbooks/health-check.yml': 'b6d267eff9a7bf10e224298d535b55cf0439b8537411bfbfe04551498de88ee3',
    'playbooks/truenas-health-check.yml': 'cb3846fa20100bada0447e5adfe29740ad3812694056d1e1f853cdf4ec7ae08a',
    'playbooks/tasks/check-docker-application.yml': '2d2a435f9ff82f581683e7732fbc4c2b177c9177ecf620a65050bf3478f9bd05',
    'playbooks/reboot-report.yml': '6bdfe849b4f3f9e970e57565d26b6d217a0ab08851c374703db975be90ef875d',
    'scripts/maintenance.sh': '5406c1f92ad0ee8d17879f2556f116853ebf687674e484138010e2700fb8aecf',
    'scripts/check-service-policy.py': 'e81c9594afc8f38e4f7c79073ed67723e2cda01b0fbd61db69d9c65898f9077d',
    'playbooks/update-truenas.yml': '6068d5112ff65afe3483ac014508b990c65282d0bacf3a45722afa6440c5c631',
    'scripts/maintenance-k3s.py': 'cbcd5f8bcb830545e4041a0af75ff22a2e98acbdfeda89112edf10ebeae98422',
    'scripts/check-client-endpoints.py': 'd6f9cebd8399a5cd026542e832919226c285c0531abfc05fde16f4e37e580963',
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

# One short command per read. Use the same Python invocation as the Phase 5.3
# playbook. No nested Python, live update code, secrets or raw NAS results.
NAS_OK = {
    'middleware': 'READY',
    'smb': 'RUNNING',
    'pools': 'ONLINE:[1-9][0-9]{0,5}:[0-9a-f]{64}',
    'alerts': 'CLEAR:[0-9]{1,8}',
}
NAS_ERRORS = {41:'QUERY_FAILED',42:'QUERY_TIMEOUT',43:'EMPTY_RESPONSE',44:'INVALID_JSON',
              45:'EXPECTED_LIST',46:'INVALID_ROW',47:'UNKNOWN_ALERT_LEVEL',48:'BLOCKING_ALERT',
              49:'MIDDLEWARE_NOT_READY',50:'INVALID_READINESS',51:'SMB_STATE_UNKNOWN',
              52:'SMB_NOT_RUNNING',53:'NO_POOLS',54:'POOL_UNHEALTHY',55:'INVALID_POOL_ID',
              126:'COMMAND_DENIED',127:'COMMAND_NOT_FOUND',255:'TRANSPORT_OR_COMMAND_ERROR'}

def storage_code(data):
    # Use the reviewed alert validator, including strict JSON decoding, for all list reads.
    src=data['playbooks/truenas-health-check.yml']
    raw=src.split("python3 -I -B - <<'END_ALERT_QUERY'\n",1)[1].split('        END_ALERT_QUERY',1)[0]
    alert=textwrap.dedent(raw)
    need(alert.count("print(json.dumps(safe, separators=(',', ':')))")==1,'Alert validator mismatch.')
    head=alert.split('if not isinstance(rows, list):',1)[0]
    as_list=alert.split('safe = []',1)[0]
    probes={
        'middleware':once(head.split('try:\n    rows =',1)[0],"'alert.list'","'system.ready'")+"""
value = p.stdout.strip().lower()
if value == b'false':
    stop(49)
if value != b'true':
    stop(50)
print('READY')
""",
        'smb':once(as_list,"'alert.list'","'service.query'")+"""
if any(not isinstance(r, dict) for r in rows):
    stop(46)
matches = [r.get('state') for r in rows if r.get('service') in ('cifs','smb')]
if len(matches) != 1 or matches[0] not in ('RUNNING','STOPPED','STARTING','STOPPING'):
    stop(51)
if matches[0] != 'RUNNING':
    stop(52)
print('RUNNING')
""",
        'pools':once(as_list,"'alert.list'","'pool.query'")+"""
import hashlib, re
if not rows:
    stop(53)
ids = set()
for row in rows:
    if not isinstance(row, dict):
        stop(46)
    if row.get('status') != 'ONLINE' or row.get('healthy') is not True:
        stop(54)
    guid = str(row.get('guid', ''))
    if not re.fullmatch('[0-9]+', guid) or guid in ids:
        stop(55)
    ids.add(guid)
print('ONLINE:%d:%s' % (len(ids), hashlib.sha256(','.join(sorted(ids)).encode()).hexdigest()))
""",
        'alerts':alert.split('print(json.dumps(safe',1)[0]+"""
if any(r['level'] in ('CRITICAL','ALERT','EMERGENCY') for r in safe):
    stop(48)
print('CLEAR:%d' % len(safe))
"""
    }
    for stage,code in probes.items():
        compile(code,'<TrueNAS '+stage+'>','exec')
        need(len(code.encode())<2300 and not any(s in code for s in ('{{','{%','{#','update.run','system.reboot')),
             'Unexpected NAS code for '+stage)
    return probes

def nas_book(probes):
    tasks=[]
    for stage,code in probes.items():
        cmd="python3 -I -B - <<'NAS55'\n"+code+"\nNAS55\n"
        tasks.append({'name':'Read NAS '+stage,'ansible.builtin.raw':cmd,'register':'tn55',
                      'changed_when':False,'failed_when':False,'no_log':True,'diff':False})
        # Pass through only one restricted status token. Never echo stdout, stderr or inventory.
        allowed="^"+NAS_OK[stage]+"$"
        msg=("N55 "+stage+" {{ tn55.rc | default(-1) | int }} "
             "{{ value55 if value55 is match('"+allowed+"') else 'NO_EVIDENCE' }}")
        tasks.append({'name':'Classify NAS '+stage,
                      'vars':{'value55':'{{ tn55.stdout | default("") | trim }}'},
                      'ansible.builtin.debug':{'msg':msg}})
    return [dict(name='TrueNAS read-only storage health',hosts='truenas',gather_facts=False,become=True,tasks=tasks)]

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
    rows=re.findall(r'"msg"\s*:\s*"N55 ([a-z]+) (-?[0-9]{1,4}) ([A-Za-z0-9_:]+)"',out)
    values={}
    for stage,pattern in NAS_OK.items():
        group=[(int(code),val) for key,code,val in rows if key==stage]
        if not group:
            if 'UNREACHABLE!' in out or re.search(r'\bunreachable=[1-9]',out):
                why='UNREACHABLE'
            elif 'Classify NAS '+stage in out:
                why='RESULT_FORMAT_OR_TEMPLATE'
            elif 'Read NAS '+stage in out:
                why='NO_COMMAND_RESULT'
            else:
                why='NO_TASK_EVIDENCE'
            raise SystemExit('STOP: TrueNAS '+stage+' '+why+' (Ansible rc='+str(rc)+').')
        need(len(group)==1,'TrueNAS duplicate '+stage+' evidence.')
        code,value=group[0]
        if code!=0:
            reason=NAS_ERRORS.get(code,'REMOTE_COMMAND_FAILED')
            raise SystemExit('STOP: TrueNAS '+stage+' '+reason+' (probe rc='+str(code)+').')
        need(re.fullmatch(pattern,value),'TrueNAS '+stage+' INVALID_OR_MISSING_OUTPUT.')
        values[stage]=value
    need(len(rows)==4 and rc==0,'Incomplete TrueNAS execution (Ansible rc='+str(rc)+').')
    recap(out,['truenas'])
    _,n,digest=values['pools'].split(':')
    return int(n),int(values['alerts'].split(':')[1]),digest

def storage_summary(rc,out):
    n,a,digest=storage_evidence(rc,out)
    print('PASS: TrueNAS middleware ready, SMB running, healthy online pools:',n,
          'nonblocking alerts:',a,'blocking alerts: 0.',flush=True)
    return n,a,digest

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
    nas=''.join(json.dumps({'msg':'N55 '+stage+' 0 '+result})+'\n' for stage,result in
        zip(NAS_OK,['READY','RUNNING','ONLINE:1:'+'a'*64,'CLEAR:0']))+fake(['truenas'])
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
    for key,rc in [('middleware',49),('smb',51),('smb',52),('pools',53),('pools',54),('pools',55),
                   ('alerts',41),('alerts',42),('alerts',43),('alerts',44),('alerts',45),('alerts',46),
                   ('alerts',47),('alerts',48),('middleware',127)]:
        cases.append((storage_evidence,0,nas.replace(key+' 0 ',key+' '+str(rc)+' ')))
    for key in NAS_OK:
        cases.append((storage_evidence,0,nas.replace('N55 '+key,'MISSING')))
    for bad in ('ONLINE:0:', 'UNKNOWN:', 'ONLINE:01:'):
        cases.append((storage_evidence,0,nas.replace('ONLINE:1:',bad)))
    cases.append((storage_evidence,4,'UNREACHABLE!'))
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

LOCK_ROOT = ROOT

def held(fd,project):
    need(os.path.samestat(os.fstat(fd),project.stat()),'Wrong inherited project descriptor.')
    other=os.open(project,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        try: fcntl.flock(other,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: pass
        else: raise SystemExit('STOP: launcher has no lock.')
    finally: os.close(other)
    # Requiring exclusive ownership on the inherited open file description
    # rejects a lock held by any different process or open file description.
    try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError: raise SystemExit('STOP: lock belongs to a different opener.')

def validate_sample(v):
    need(type(v) is dict and set(v)=={'apps','pool','placement','view','alerts'},'Bad health evidence.')
    need(type(v['apps']) is dict and set(v['apps'])==set(MINIMUM)
         and all(type(n) is int and n>=MINIMUM[k] for k,n in v['apps'].items()),'Invalid app evidence.')
    need(type(v['pool']) in (tuple,list) and len(v['pool'])==2 and type(v['pool'][0]) is int
         and v['pool'][0]>0 and type(v['alerts']) is int and v['alerts']>=0,'Invalid NAS evidence.')
    for token in (v['pool'][1],v['view']):
        need(type(token) is str and re.fullmatch('[a-f0-9]{64}',token),'Invalid identity evidence.')
    need(v['placement'] in CLUSTER[:2],'Invalid Jellyfin placement.')
    v['pool']=tuple(v['pool'])
    return v

def baseline(gate):
    need(gate is not None,'Missing private run directory.')
    p=Path(gate)
    st=p.lstat()
    need(p.resolve()==p and p.parent==ROOT.parent/'ansible-backups' and
         re.fullmatch(r'[.]maintenance-[a-zA-Z0-9]{10}',p.name) and stat.S_ISDIR(st.st_mode)
         and stat.S_IMODE(st.st_mode)==0o700 and st.st_uid==os.getuid(),'Unexpected run directory.')
    return p/'health55.json'

def weekly(mode,gate,fd,sample):
    held(fd,LOCK_ROOT)
    path=baseline(gate)
    if mode=='before':
        need(not os.path.lexists(path),'Existing baseline. Refusing reuse.')
        value=validate_sample(sample('Before updates'))
        held(fd,LOCK_ROOT)
        with path.open('x',encoding='ascii') as f:
            os.fchmod(f.fileno(),0o600)
            json.dump({'run':path.parent.name,'data':value},f,sort_keys=True)
    else:
        with os.fdopen(os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW),'rb') as f:
            s=os.fstat(f.fileno())
            need(stat.S_ISREG(s.st_mode) and s.st_uid==os.getuid() and s.st_nlink==1 and
                 stat.S_IMODE(s.st_mode)==0o600 and 0<s.st_size<4096,'Bad baseline file.')
            try: stored=json.load(f)
            except (ValueError,RecursionError): raise SystemExit('STOP: unreadable baseline.')
        need(type(stored) is dict and stored.get('run')==path.parent.name,'Wrong baseline run.')
        before=validate_sample(stored.get('data'))
        after=validate_sample(sample('After updates'))
        held(fd,LOCK_ROOT)
        compare(before,after)


# The controller has verified these exact bytes with inputs(). Reuse the
# policy and probe definitions only, without entering the standalone CLI.
def service_api(data):
    name='scripts/check-service-policy.py'
    src=data[name]
    need(hashlib.sha256(src.encode()).hexdigest()==PINS[name],'Service policy changed.')
    api={'__name__':'weekly_policy'}
    exec(compile(src,name,'exec'),api)
    policy=SimpleNamespace(**{n:api[n] for n in
        ('POLICY','commands','book','units','classify','expected','tests')})
    need(len(policy.POLICY)==15,'Unexpected service host count.')
    return policy

def policy_result(p,phase,rc,out):
    # Never write remote stdout, exception text or unit descriptions to
    # the weekly stream. All identifiers and state tokens are allowlisted.
    need(phase in ('BEFORE','AFTER'),'Bad policy phase.')
    found={}
    for host,raw in re.findall(r'"msg"\s*:\s*"AUDIT52 ([a-z0-9-]+) P52_([a-z,]+)"',out):
        need(host in p.POLICY and host not in found,'Unexpected or duplicate service evidence.')
        found[host]=raw.split(',')
    warnings=blocks=0
    for host in p.POLICY:
        if host not in found:
            print('SERVICE_POLICY',phase,'BLOCK',host,'evidence','missing',flush=True)
            blocks+=1
            continue
        for level,unit,state in p.classify(host,found[host]):
            print('SERVICE_POLICY',phase,level,host,unit,state,flush=True)
            warnings+=level=='WARN'
            blocks+=level=='BLOCK'
    need(not blocks and rc==0,'Service requirement or Ansible execution failed.')
    need(out.count('AUDIT52 ')==len(p.POLICY),'Inconsistent service evidence count.')
    recap(out,p.POLICY)
    # All four tasks must finish on each host, including the final assertion.
    rows=re.findall(r'^([\w.-]+)\s*:\s*ok=4\s+changed=0\s+unreachable=0\s+failed=0\s+skipped=0\s+rescued=0\s+ignored=0\s*$',
                    out.split('PLAY RECAP')[1],re.M)
    need(sorted(rows)==sorted(p.POLICY),'Skipped or incomplete service assertion.')
    return 'WARN' if warnings else 'PASS'

def combined_sample(p,phase,probe,applications):
    try:
        verdict=policy_result(p,phase,*probe())
    except (SystemExit,subprocess.TimeoutExpired,OSError):
        print('SERVICE_POLICY_'+phase+'=FAILED',flush=True)
        # A policy failure after an update must not mask a second failure
        # in the existing Docker, K3s or NAS checks.
        if phase=='AFTER':
            applications()
        raise
    print('SERVICE_POLICY_'+phase+'='+verdict,flush=True)
    return applications()


def run(mode,gate=None,lock_fd=9):
    need(mode in ('plan','nas','preview','before','after'),'Unsupported mode.')
    data=inputs()
    k=health_api(data['scripts/maintenance-k3s.py'])
    tests(k)
    if mode!='nas':
        policy=service_api(data)
        policy.tests()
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
        if mode!='nas':
            files['policy.yml']=json.dumps(policy.book(policy.commands()))
        (d/'tasks').mkdir()
        for name,content in files.items(): (d/name).write_text(content,encoding='utf-8')
        rc,_=k.execute([binary,'-i','inventory.ini','include.yml','--syntax-check'],d,env,60)
        need(rc==0,'Docker task include failed syntax validation.')
        cmds={}
        for book,hosts in [('docker',DOCKER),('cluster',CLUSTER),('storage',['truenas'])]:
            cmds[book]=k.checked(binary,d,env,book+'.yml',hosts)
            print('PASS:',book,'syntax and exact hosts:',', '.join(hosts),flush=True)
        print('PASS: 16 pinned inputs. Five Docker applications, three K3s servers and TrueNAS.')
        if mode!='nas':
            cmds['policy']=k.checked(binary,d,env,'policy.yml',policy.POLICY)
            print('PASS: service assertions and exact 15 hosts.',flush=True)
        if mode=='plan':
            print('PLAN OK. Local checks only. No playbook tasks or project changes.')
            return
        def applications(label):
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
            n,a,digest=storage_summary(*query('storage',210))
            return dict(apps=apps,pool=(n,digest),alerts=a,placement=host,view=view)
        def sample(label):
            phase='BEFORE' if label in ('Before updates','Sample 1') else 'AFTER'
            need(label in ('Before updates','After updates','Sample 1','Sample 2'),'Unknown sample.')
            def probe():
                need(inputs()==data,'Inputs changed before service checks.')
                if mode in ('before','after'):
                    held(lock_fd,LOCK_ROOT)
                locked_check()
                print(label+' / service policy',flush=True)
                return k.execute(cmds['policy'],d,env,180)
            return combined_sample(policy,phase,probe,lambda:applications(label))
        if mode in ('before','after'):
            held(lock_fd,LOCK_ROOT)
            locked_check()
            weekly(mode,gate,lock_fd,sample)
            held(lock_fd,LOCK_ROOT)
            locked_check()
            need(inputs()==data,'Inputs changed during check.')
            print('MAINTENANCE_HEALTH_'+mode.upper()+'=VERIFIED',flush=True)
            return
        fd=os.open(ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError: raise SystemExit('STOP: project maintenance lock busy.')
            if mode=='nas':
                locked_check()
                need(inputs()==data,'Inputs changed.')
                print('Read-only TrueNAS only. Checking middleware, SMB, pools and alerts.',flush=True)
                storage_summary(*controller_result(*k.execute(cmds['storage'],d,env,210)))
                need(inputs()==data,'Inputs changed during the NAS check.')
                print('NAS OK. No other hosts queried. No maintenance or project changes.')
                return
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
    parser.add_argument('mode',choices=['plan','nas','preview','before','after'],nargs='?',default='plan')
    parser.add_argument('gate',nargs='?')
    args=parser.parse_args()
    need((args.gate is not None)==(args.mode in ('before','after')),'Unexpected arguments.')
    try: run(args.mode,args.gate)
    except subprocess.TimeoutExpired: sys.exit('STOP: Ansible timed out. Check for unfinished probes before retrying.')
    except (OSError,http.client.HTTPException) as e: sys.exit('STOP: file, connection or HTTP problem ('+type(e).__name__+').')
    except KeyboardInterrupt: sys.exit('STOP: interrupted.')
