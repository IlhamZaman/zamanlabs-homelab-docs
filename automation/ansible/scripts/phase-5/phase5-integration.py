#!/usr/bin/env python3
"""Phase 5.5 integration rehearsal only, as izaman on Alma-MGMT.
plan: local checks and simulated failures. preview: two live read-only health samples.
Never runs either weekly launcher. No install, update, backup or reboot mode.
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

def checked():
    need(os.getuid()==os.geteuid()!=0 and pwd.getpwuid(os.getuid()).pw_name=='izaman'
         and socket.gethostname().split('.')[0]=='alma-mgmt','Use izaman on Alma-MGMT without sudo.')
    for path in (ROOT,ROOT/'scripts',ROOT/'playbooks',ROOT/'playbooks/tasks'):
        s=path.lstat()
        need(path.resolve()==path and stat.S_ISDIR(s.st_mode) and s.st_uid==os.getuid()
             and not s.st_mode & 0o022,'Review directory '+str(path))
    def read(p,digest):
        st=p.lstat()
        live=p==LIVE
        need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and 0<st.st_size<200000 and
             not st.st_mode & 0o7022 and (st.st_uid==st.st_gid==0 and stat.S_IMODE(st.st_mode)==0o755
             if live else st.st_uid==os.getuid() and (p.suffix!='.py' or stat.S_IMODE(st.st_mode)==0o700)),
             'Review permissions and ownership on '+str(p))
        raw=p.read_bytes()
        need(hashlib.sha256(raw).hexdigest()==digest,'Changed input: '+p.name)
        return raw.decode('utf-8')
    h=read(ROOT/H,EXACT)
    spec=pins(h)
    need(len(spec)==16,'Unexpected input count.')
    data={k:read(ROOT/k,d) for k,d in spec.items()}
    need(data[L]==read(LIVE,spec[L]),'Launcher disagreement.')
    data[H]=h
    return data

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

# In a private mirror, use the candidate checks with their own pinned project
# inputs. The lock and backup marker still belong to the real controller.
def rehearsal(root,files,live):
    lock=ROOT if live else root
    check=once(files[H],"ROOT = Path('/home/izaman/homelab/ansible')",'ROOT = Path('+repr(str(root))+')')
    check=once(check,'LOCK_ROOT = ROOT','LOCK_ROOT = Path('+repr(str(lock))+')')
    check=once(check,"os.path.lexists(ROOT.parent/'ansible-backups/.backup-active')",
               "os.path.lexists(LOCK_ROOT.parent/'ansible-backups/.backup-active')")
    check=once(check,"sample('Before updates')","sample('Rehearsal sample 1')")
    check=once(check,"sample('After updates')","sample('Rehearsal sample 2')")
    executable=root.parent/'rehearse.py' 
    executable.write_bytes(check.encode())
    # This driver never calls the candidate launcher. No backup, update, service
    # management or reboot program is reachable through its two modes.
    driver="""set -euo pipefail
exec 9<"$1"
/usr/bin/flock -n -E 75 9 || { echo 'STOP: project lock busy.' >&2; exit 75; }
"$2" -I -B "$3" before "$4"
echo 'Rehearsal midpoint. No updates, backup or reboot requested.'
"$2" -I -B "$3" after "$4"
"""
    if not live:
        result=subprocess.run([sys.executable,'-I','-B',str(executable),'plan'],
                              cwd=root,env=environment(),stdin=subprocess.DEVNULL)
    else:
        gate=root.parent/'ansible-backups'/'.maintenance-0123456789'
        gate.mkdir(mode=0o700)
        print('REHEARSAL ONLY. Before and after refer to two consecutive read-only samples.',flush=True)
        result=subprocess.run(['/bin/bash','--noprofile','--norc','-c',driver,'health-preview',str(lock),
                               sys.executable,str(executable),str(gate)],cwd=root,env=environment(),
                               stdin=subprocess.DEVNULL)
    need(result.returncode==0,'Rehearsal failed. No deployment. Keep the current collector pins.')

def run(mode):
    need(mode in ('plan','preview'),'Unknown mode.')
    old=checked()
    files=proposal(old)
    print('PASS: live launcher and 17 project files. Temporary proposals only.',flush=True)
    with tempfile.TemporaryDirectory(prefix='integration55-') as tmp:
        d=Path(tmp).resolve()
        root=shadow(d,files)
        simulations(d,files[L])
        wiring_tests(root,files)
        need(checked()==old,'Inputs changed before rehearsal.')
        print('PASS: launcher, policy, client and health checker checksum chain.',flush=True)
        rehearsal(root,files,mode=='preview')
        need(checked()==old,'Inputs changed during rehearsal.')
    print(mode.upper()+' OK. Launchers and project unchanged. No updates, backups, reboots or scheduler edits.')
    print('Keep the current Harry pins. No recovery after actual maintenance has been tested.')

if __name__=='__main__':
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',nargs='?',default='plan',choices=('plan','preview'))
    try: run(p.parse_args().mode)
    except KeyboardInterrupt: sys.exit('STOP: rehearsal interrupted.')
    except (OSError,subprocess.TimeoutExpired) as exc: sys.exit('STOP: local check failed ('+type(exc).__name__+').')
