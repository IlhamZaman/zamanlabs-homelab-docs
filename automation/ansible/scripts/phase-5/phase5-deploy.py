#!/usr/bin/env python3
"""Deploy the rehearsed Phase 5.5 checks on Alma-MGMT as izaman.
plan (default) and verify are local only. No managed hosts or playbook tasks.
apply saves originals and replaces four project files and /usr/bin/maintenance.
rollback restores only recognized versions, including after a partial install.
Coordinate Harry's size and SHA-256 pins separately before any weekly run.
"""
import argparse
import ast
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile

ROOT=Path('/home/izaman/homelab/ansible')
LIVE=Path('/usr/bin/maintenance')
L='scripts/maintenance.sh'
S='scripts/check-service-policy.py'
C='scripts/check-client-endpoints.py'
H='scripts/check-maintenance-health.py'
EXACT='6c00444408ea2709a0375114343fb89826237fceadc24dfa5db231c309b0ebd9'
UPDATES=['proxmox','redhat','opensuse','apt','management','truenas']
ADD=r'''LOCK_ROOT = ROOT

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
        print('MAINTENANCE_HEALTH_BEFORE=VERIFIED',flush=True)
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
        print('MAINTENANCE_HEALTH_AFTER=VERIFIED',flush=True)

'''
SECTION=r'''health55() {
    python3 -I -B scripts/check-maintenance-health.py "$1" "$gate_dir"
}
if ! health55 before; then
    echo "Maintenance blocked: pre-update application or storage health unverified." >&2
    exit 1
fi

updates55() {
@@UPDATES@@
}
update_rc=0
updates55 || update_rc=$?
after_rc=0
health55 after || after_rc=$?
if (( after_rc != 0 )); then
    echo "Maintenance failed: post-update application or storage health unverified." >&2
fi
if (( update_rc != 0 )); then
    echo "Maintenance failed: update command exited with rc=$update_rc." >&2
    exit "$update_rc"
fi

echo "=== Checking services ==="
service_rc=0
ansible-playbook playbooks/check-services.yml || service_rc=$?

echo "=== Checking reboot requirements ==="
report_rc=0
ansible-playbook playbooks/reboot-report.yml || report_rc=$?

if (( after_rc != 0 )); then exit "$after_rc"; fi
if (( service_rc != 0 )); then exit "$service_rc"; fi
if (( report_rc != 0 )); then exit "$report_rc"; fi
echo "=== Maintenance complete ==="
'''

def need(ok,reason):
    if not ok: raise SystemExit('STOP: '+reason)

def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()

def pins(src):
    return next(ast.literal_eval(a.value) for a in ast.parse(src).body
                if isinstance(a,ast.Assign) and getattr(a.targets[0],'id','')=='PINS')

def once(src,old,new):
    need(src.count(old)==1,'Unexpected reviewed source layout.')
    return src.replace(old,new)

def proposal(old):
    files=old.copy()
    launch=old[L]
    cut=launch.index('echo "=== Updating Proxmox')
    updates=launch[cut:launch.index('echo "=== Checking services')].rstrip()
    need(re.findall(r'ansible-playbook playbooks/update-([a-z]+)[.]yml',updates)==UPDATES,
         'Update order changed.')
    need(updates.count('truenas_apply_updates=true')==updates.count('truenas_reboot_after_update=true')==1,
         'TrueNAS flags changed.')
    # The caller catches failure to allow a final read-only check, so propagate
    # the first nonzero result explicitly, including the multiline NAS command.
    body=[]
    for line in updates.splitlines():
        if line.endswith('.yml') or line.endswith('truenas_reboot_after_update=true'):
            line+=' || return "$?"'
        body.append('    '+line if line else '')
    need(sum('|| return' in l for l in body)==6,'Incomplete update stops.')
    launch=launch[:cut]+once(SECTION,'@@UPDATES@@','\n'.join(body))
    launch=once(launch,'cleanup_gate() {','cleanup_gate() {\n    /usr/bin/rm -f -- "$gate_dir/health55.json" || true')
    files[L]=launch
    for key in (S,C,H):
        for ref in (L,S,C):
            if key==ref: break
            files[key]=once(files[key],sha(old[ref]),sha(files[ref]))
    h=files[H]
    h=once(h,'def run(mode):',ADD+'\ndef run(mode,gate=None):')
    h=once(h,"('plan','nas','preview')","('plan','nas','preview','before','after')")
    h=once(h,"['plan','nas','preview']","['plan','nas','preview','before','after']")
    h=once(h,"    try: run(parser.parse_args().mode)", """    parser.add_argument('gate',nargs='?')
    args=parser.parse_args()
    need((args.gate is not None)==(args.mode in ('before','after')),'Unexpected arguments.')
    try: run(args.mode,args.gate)""")
    h=once(h,"        fd=os.open(ROOT,", """        if mode in ('before','after'):
            held(9,LOCK_ROOT)
            locked_check()
            weekly(mode,gate,9,sample)
            need(inputs()==data,'Inputs changed during check.')
            return
        fd=os.open(ROOT,""")
    files[H]=h
    for name in (S,C,H):
        compile(files[name],name,'exec')
        for k,digest in pins(files[name]).items():
            need(sha(files[k])==digest,'Candidate pins do not match '+name)
    need({n for n in files if old[n]!=files[n]}=={S,C,H,L},'Unexpected scope.')
    return files

def shadow(d,files):
    root=d/'ansible'
    for name,body in files.items():
        path=root/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(body.encode())
        path.chmod(0o700 if name.endswith('.py') or name==L else 0o600)
        need(path.read_bytes()==body.encode(),'Temporary copy mismatch.')
    (d/'ansible-backups').mkdir(mode=0o700)
    return root

def environment():
    return dict(PATH=os.environ['PATH'],HOME=str(Path.home()),LANG='C.UTF-8')

def simulations(d,launch):
    # Syntax check only. Run the proposed control flow with EVERY action
    # substituted by a local recorder in a clean shell, without a tool search path.
    rc=subprocess.run(['/bin/bash','-n'],input=launch,text=True,cwd=d,env=environment(),timeout=8)
    need(rc.returncode==0,'Proposed Bash syntax failed.')
    part=launch[launch.index('if ! health55 before;'):]
    part=part.replace('ansible-playbook playbooks/','record ').replace('health55 before','record before').replace('health55 after','record after')
    need('ansible-playbook' not in part and 'python' not in part and part.count('record ')==10,'Unsafe simulation.')
    script="""set -euo pipefail
record() {
    echo "CALL $1"
    if [[ "$1" == "$failure" ]]; then return 19; fi
    if [[ "$1" == after && "$double" == yes ]]; then return 27; fi
    return 0
}
"""+part
    order=['before']+['update-'+k+'.yml' for k in UPDATES]+['after','check-services.yml','reboot-report.yml']
    for failure in ['none']+order+['both']:
        double=failure=='both'
        fail=order[3] if double else failure
        result=subprocess.run(['/bin/bash','--noprofile','--norc'],input=script,cwd=d,text=True,
            env={'PATH':'/no-executables','failure':fail,'double':'yes' if double else 'no'},capture_output=True,timeout=5)
        got=re.findall(r'^CALL (.+)$',result.stdout,re.M)
        want=order
        if fail=='before': want=['before']
        if fail.startswith('update-'): want=order[:order.index(fail)+1]+['after']
        need(got==want and result.returncode==(0 if fail=='none' else 1 if fail=='before' else 19)
             and ('Maintenance complete' in result.stdout)==(fail=='none'),'Unexpected simulated path '+failure)
    print('PASS: Bash syntax and 12 simulated paths. First failed update stops later updates.',flush=True)

def wiring_tests(root,files):
    ns={'__name__':'health_rehearsal'}
    exec(compile(files[H],H,'exec'),ns)
    ns.update(ROOT=root,LOCK_ROOT=root)
    ns['inputs']()
    gate=root.parent/'ansible-backups'/'.maintenance-1234567890'
    gate.mkdir(mode=0o700)
    baseline=gate/'health55.json'
    def reject(fn,*args):
        try: fn(*args)
        except (SystemExit,OSError): return
        raise SystemExit('STOP: simulation allowed invalid evidence or locking.')
    def healthy(label):
        return dict(apps=ns['MINIMUM'].copy(),pool=(1,'a'*64),view='b'*64,placement=CLUSTER_MAIN,alerts=0)
    CLUSTER_MAIN='jellyfin-k3s-main'
    def missing(_):
        raise SystemExit('synthetic unavailable')
    def changed(key,value):
        def altered(label):
            v=healthy(label)
            v[key]=value
            return v
        return altered
    f=os.open(root,os.O_DIRECTORY|os.O_RDONLY)
    wrong=os.open(root.parent,os.O_DIRECTORY|os.O_RDONLY)
    separate=os.open(root,os.O_DIRECTORY|os.O_RDONLY)
    try:
        reject(ns['held'],f,root)
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        reject(ns['held'],wrong,root)
        reject(ns['held'],separate,root)
        weekly=ns['weekly']
        with open(os.devnull,'w') as sink,contextlib.redirect_stdout(sink):
            reject(weekly,'after',gate,f,healthy)
            reject(weekly,'before',gate,f,missing)
            need(not baseline.exists(),'Missing health created a baseline.')
            weekly('before',gate,f,healthy)
            reject(weekly,'before',gate,f,healthy)
            original=baseline.read_bytes()
            need(stat.S_IMODE(baseline.stat().st_mode)==0o600,'Baseline mode.')
            for field,value in [('pool',(1,'c'*64)),('view','d'*64),('apps',dict(ns['MINIMUM'],Immich=5))]:
                reject(weekly,'after',gate,f,changed(field,value))
            reject(weekly,'after',gate,f,missing)
            for bad in (b'{}',b'bad',original.replace(b'1234567890',b'9876543210')):
                baseline.write_bytes(bad)
                reject(weekly,'after',gate,f,healthy)
            baseline.write_bytes(original)
            weekly('after',gate,f,healthy)
            reject(ns['held'],separate,root)
    finally:
        os.close(separate)
        os.close(wrong)
        os.close(f)
    baseline.unlink()
    gate.rmdir()
    print('PASS: shared lock, competing lock, private baseline, missing evidence and comparison tests.')


OLD={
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
    'scripts/check-maintenance-health.py': '6c00444408ea2709a0375114343fb89826237fceadc24dfa5db231c309b0ebd9',
}
NEW={
    'scripts/maintenance.sh': '5406c1f92ad0ee8d17879f2556f116853ebf687674e484138010e2700fb8aecf',
    'scripts/check-service-policy.py': 'd90f8d88807c7a49c390d9b5b0cc2bab1d329662c4f7c7ea98137465596de809',
    'scripts/check-client-endpoints.py': '14b782bcd0d364973c80c2a6ff767d2443ab285cd111a2e427859a2fd723d502',
    'scripts/check-maintenance-health.py': '9631e16a6cba0e159ab9cfb900146097597c5cc49d4f3f4faa09c0c0eed742af',
}
KEYS=(S,C,H,L)
SYSTEM='maintenance'
SAVE=ROOT.parent/'ansible-originals/phase5-integration'
SUDO='/usr/bin/sudo'

def directory(p,private=False):
    st=p.lstat()
    need(p.resolve()==p and stat.S_ISDIR(st.st_mode) and st.st_uid==os.getuid()
         and not st.st_mode & 0o022 and (not private or stat.S_IMODE(st.st_mode)==0o700),
         'Review directory '+str(p))

def read(p,allowed,mode=None,system=False):
    st=p.lstat()
    need(p.resolve()==p and stat.S_ISREG(st.st_mode) and st.st_nlink==1 and
         0<st.st_size<200000 and not st.st_mode & 0o7022 and
         (st.st_uid==st.st_gid==0 if system else st.st_uid==os.getuid()) and
         (mode is None or stat.S_IMODE(st.st_mode)==mode),'Unexpected metadata on '+str(p))
    raw=p.read_bytes()
    need(hashlib.sha256(raw).hexdigest() in allowed,'Unreviewed contents: '+str(p))
    return raw.decode('utf-8')

def system_file(path):
    return read(path,{OLD[L],NEW[L]},0o755,True)

def inventory():
    files={}
    for n in OLD:
        files[n]=read(ROOT/n,{OLD[n],NEW.get(n,OLD[n])},0o700 if n.endswith('.py') else None)
    need(os.access(ROOT/L,os.X_OK),'Project launcher is not executable.')
    files[SYSTEM]=system_file(LIVE)
    return files

def state(current):
    keys=[*KEYS,SYSTEM]
    if all(sha(current[k])==OLD[L if k==SYSTEM else k] for k in keys):return 'original'
    if all(sha(current[k])==NEW[L if k==SYSTEM else k] for k in keys):return 'installed'
    return 'mixed'

def sync_dir(p):
    fd=os.open(p,os.O_DIRECTORY|os.O_RDONLY|os.O_NOFOLLOW)
    try: os.fsync(fd)
    finally: os.close(fd)

def saved(current):
    directory(SAVE,True)
    need({p.name for p in SAVE.iterdir()}=={Path(n).name for n in (*KEYS,SYSTEM)},
         'Unexpected private backup contents.')
    out=current.copy()
    for n in (*KEYS,SYSTEM):
        out[n]=read(SAVE/Path(n).name,{OLD[L if n==SYSTEM else n]},0o600)
    need(state(out)=='original','Originals failed validation.')
    return out

def backup(original):
    need(state(original)=='original','Cannot back up a mixed installation.')
    if not os.path.lexists(SAVE):
        with tempfile.TemporaryDirectory(dir=SAVE.parent,prefix='.prepare55-') as tmp:
            d=Path(tmp)/'private'
            d.mkdir(mode=0o700)
            for n in (*KEYS,SYSTEM):
                p=d/Path(n).name
                with p.open('xb') as f:
                    os.fchmod(f.fileno(),0o600)
                    f.write(original[n].encode())
                    f.flush()
                    os.fsync(f.fileno())
                read(p,{OLD[L if n==SYSTEM else n]},0o600)
            sync_dir(d)
            need(not os.path.lexists(SAVE),'A backup appeared during preparation.')
            d.rename(SAVE)
            sync_dir(SAVE.parent)
    need(saved(original)==original,'Original readback failed.')
    print('Verified five private originals in',SAVE,flush=True)

def candidate(original):
    project={n:original[n] for n in OLD}
    out=proposal(project)
    need(all(sha(out[n])==NEW.get(n,OLD[n]) for n in OLD),'Proposal differs from rehearsal.')
    out[SYSTEM]=out[L]
    return out

def validate(goal):
    proj={n:goal[n] for n in OLD}
    with tempfile.TemporaryDirectory(prefix='validate55-') as tmp:
        d=Path(tmp).resolve()
        root=shadow(d,proj)
        simulations(d,proj[L])
        wiring_tests(root,proj)
        # Run the candidate's plan only. It uses syntax-check and list-hosts.
        check=once(proj[H],"ROOT = Path('/home/izaman/homelab/ansible')",'ROOT = Path('+repr(str(root))+')')
        r=subprocess.run([sys.executable,'-I','-B','-','plan'],cwd=root,env=environment(),input=check.encode(),
                         timeout=480)
        need(r.returncode==0,'Local health plan failed.')
    print('PASS: exact rehearsal hashes, Bash, lock handoff, baseline and Ansible plans.',flush=True)

def idle():
    need(not os.path.lexists(ROOT.parent/'ansible-backups/.backup-active'),'Backup marker present. Leave it in place.')
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit() or int(proc.name)==os.getpid():continue
        try:
            if proc.stat().st_uid!=os.getuid():continue
            parts=(proc/'cmdline').read_bytes().split(b'\0')[:5]
        except (FileNotFoundError,ProcessLookupError):
            continue
        if any(os.path.basename(arg) in (b'maintenance',b'maintenance.sh',b'ansible-playbook',b'ansible') for arg in parts):
            raise SystemExit('STOP: maintenance or Ansible appears active. Wait for it to finish.')

def label(p):
    return os.getxattr(p,'security.selinux') if 'security.selinux' in os.listxattr(p) else None

def project_swap(key,before,after):
    p=ROOT/key
    need(key in KEYS and {sha(before),sha(after)}=={OLD[key],NEW[key]},'Unexpected project transition.')
    read(p,{sha(before)})
    st=p.lstat()
    mode=stat.S_IMODE(st.st_mode)
    fd,name=tempfile.mkstemp(dir=p.parent,prefix='.stage55-')
    tmp=Path(name)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(after.encode())
            f.flush()
            if st.st_gid!=os.fstat(fd).st_gid:os.fchown(fd,-1,st.st_gid)
            shutil.copystat(p,tmp,follow_symlinks=False)
            os.utime(tmp,None)
            os.fsync(fd)
        read(tmp,{sha(after)},mode)
        need(label(tmp)==label(p) and tmp.lstat().st_gid==st.st_gid,'Project label/group mismatch.')
        read(p,{sha(before)},mode)
        os.replace(tmp,p)
        sync_dir(p.parent)
        read(p,{sha(after)},mode)
    finally:
        tmp.unlink(missing_ok=True)

def privileged(name,*args,data=b''):
    # Fixed system utilities only. No elevated shell or interpreter.
    need(name in ('mktemp','tee','chmod','chcon','mv','rm'),'Unexpected system tool.')
    return subprocess.run([SUDO,'-n','/usr/bin/'+name,*map(str,args)],cwd='/',input=data,
                          stdout=subprocess.PIPE,check=True,timeout=30).stdout

def system_swap(before,after):
    need({sha(before),sha(after)}=={OLD[L],NEW[L]} and system_file(LIVE)==before,'System launcher changed.')
    context=label(LIVE)
    tmp=Path(privileged('mktemp',LIVE.parent/'.maintenance55-XXXXXXXXXX').decode().strip())
    need(tmp.parent==LIVE.parent and re.fullmatch('[.]maintenance55-[a-zA-Z0-9]{10}',tmp.name),
         'Unexpected system staging location.')
    try:
        st=tmp.lstat()
        need(st.st_uid==st.st_gid==0 and stat.S_ISREG(st.st_mode) and stat.S_IMODE(st.st_mode)==0o600
             and st.st_nlink==1,'Unexpected system staging metadata.')
        need(privileged('tee','--',tmp,data=after.encode())==after.encode(),'System write failed.')
        privileged('chmod','0755','--',tmp)
        if context and label(tmp)!=context:privileged('chcon','--reference='+str(LIVE),'--',tmp)
        need(system_file(tmp)==after and label(tmp)==context,'System file staging check failed.')
        with tmp.open('rb') as f:os.fsync(f.fileno())
        need(system_file(LIVE)==before,'Concurrent launcher change.')
        privileged('mv','-fT','--',tmp,LIVE)
        sync_dir(LIVE.parent)
        need(system_file(LIVE)==after and label(LIVE)==context,'System launcher verification failed.')
    finally:
        if os.path.lexists(tmp):privileged('rm','-f','--',tmp)

def transition(start,goal):
    current=start.copy()
    # Publish the root-owned launcher last. Restore it first during rollback.
    keys=[*KEYS,SYSTEM] if state(goal)=='installed' else [SYSTEM,*reversed(KEYS)]
    for key in keys:
        if current[key]==goal[key]:continue
        need(inventory()==current,'An input changed during deployment.')
        if key==SYSTEM:system_swap(current[key],goal[key])
        else:project_swap(key,current[key],goal[key])
        current[key]=goal[key]
    need(inventory()==goal,'Deployment readback failed.')

def pins_message(record):
    print('Launcher root:root 0755, bytes',len(record[SYSTEM].encode()),'SHA256',sha(record[SYSTEM]))
    print('Collector unchanged. Match both Harry pins before any scheduled or manual run.')

def run(action):
    need(action in ('plan','apply','verify','rollback'),'Unexpected action.')
    idle()
    current=inventory()
    status=state(current)
    print('Current state:',status,flush=True)
    if status=='mixed' and action!='rollback':
        raise SystemExit('STOP: mixed recognized versions. Keep maintenance idle and use rollback.')
    if status!='original' or os.path.lexists(SAVE):
        original=saved(current)
    else:original=current
    if action=='rollback':
        if current!=original:
            if current[SYSTEM]!=original[SYSTEM]:subprocess.run([SUDO,'-v'],cwd='/',check=True)
            idle()
            transition(current,original)
        need(inventory()==original,'Rollback verification failed.')
        print('ROLLBACK OK. Original launcher and helpers verified.')
        pins_message(original)
        return
    if action=='verify':need(status=='installed','Not installed. Use plan first.')
    goal=candidate(original)
    validate(goal)
    need(inventory()==current,'State changed during validation.')
    if action=='plan':
        print('PLAN OK. No deployment. Proposed launcher bytes',len(goal[L]),'SHA256',sha(goal[L]))
        print('Four project files and /usr/bin/maintenance in scope. Keep current collector pins.')
        return
    if status=='original':
        print('Requesting sudo for the system launcher only.',flush=True)
        subprocess.run([SUDO,'-v'],cwd='/',check=True)
        idle()
        need(inventory()==original,'State changed before deployment.')
        backup(original)
        idle()
        try:
            transition(original,goal)
            need(saved(goal)==original,'Backup changed during deployment.')
        except BaseException:
            print('Interrupted. Attempting restoration of reviewed originals.',file=sys.stderr)
            try:
                transition(inventory(),original)
                print('Originals restored and verified.',file=sys.stderr)
            except BaseException:
                sys.exit('STOP: automatic restoration incomplete. Keep maintenance idle. Review before rollback.')
            raise
    else:
        need(current==goal,'Installed copy does not match rehearsal.')
        print('Already installed. No replacement needed.')
    print(action.upper()+' OK. Both launchers, three helpers and private originals verified.')
    pins_message(goal)
    print('No playbook tasks, managed host connections, package changes, reboots or scheduled job edits.')

def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',nargs='?',choices=['plan','apply','verify','rollback'],default='plan')
    action=p.parse_args().action
    need(os.getuid()==os.geteuid()!=0 and pwd.getpwuid(os.getuid()).pw_name=='izaman'
         and socket.gethostname().split('.')[0]=='alma-mgmt','Use izaman on Alma-MGMT without sudo.')
    for d in (ROOT.parent,ROOT,ROOT/'scripts',ROOT/'playbooks',ROOT/'playbooks/tasks'):
        directory(d)
    for d in (SAVE.parent,ROOT.parent/'ansible-backups'):directory(d,True)
    fd=os.open(ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise SystemExit('STOP: project lock busy. No deployment.')
        run(action)
    finally:os.close(fd)

if __name__=='__main__':
    try:main()
    except KeyboardInterrupt:sys.exit('STOP: interrupted. Check local installation before proceeding.')
    except subprocess.CalledProcessError as exc:sys.exit('STOP: system utility failed (rc='+str(exc.returncode)+').')
    except (OSError,subprocess.TimeoutExpired) as exc:sys.exit('STOP: local operation failed ('+type(exc).__name__+').')
