#!/usr/bin/env python3
"""Phase 5.2 correction for the verified Phase 5.5 installation on Alma-MGMT.
Run with python3 -I as izaman. No sudo or changes to either weekly launcher.
plan (default) and verify are local. preview takes two read-only samples.
apply and rollback only change reviewed local project files and private originals.
No mode launches maintenance, package changes, service control or reboots.
"""
import argparse
import ast
import contextlib
import fcntl
import hashlib
import io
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
SAVE=ROOT.parent/'ansible-originals/phase5-policy-fix'
L='scripts/maintenance.sh'
Y='playbooks/check-services.yml'
K='scripts/maintenance-k3s.py'
S='scripts/check-service-policy.py'
C='scripts/check-client-endpoints.py'
H='scripts/check-maintenance-health.py'
KEYS=(Y,K,S,C,H)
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
    'scripts/maintenance.sh': '5406c1f92ad0ee8d17879f2556f116853ebf687674e484138010e2700fb8aecf',
    'scripts/check-service-policy.py': 'd90f8d88807c7a49c390d9b5b0cc2bab1d329662c4f7c7ea98137465596de809',
    'playbooks/update-truenas.yml': '6068d5112ff65afe3483ac014508b990c65282d0bacf3a45722afa6440c5c631',
    'scripts/maintenance-k3s.py': '63d13bf05d78525098fb8f84835ac366845dc858aba84c0cadafd3f4237191de',
    'scripts/check-client-endpoints.py': '14b782bcd0d364973c80c2a6ff767d2443ab285cd111a2e427859a2fd723d502',
    'scripts/check-maintenance-health.py': '9631e16a6cba0e159ab9cfb900146097597c5cc49d4f3f4faa09c0c0eed742af',
}
NEW={
    'playbooks/check-services.yml': '595cca65182f896c21cea5d48720ce4d84dccdf31e103765529638aa5cfd4d69',
    'scripts/maintenance-k3s.py': 'cbcd5f8bcb830545e4041a0af75ff22a2e98acbdfeda89112edf10ebeae98422',
    'scripts/check-service-policy.py': 'e81c9594afc8f38e4f7c79073ed67723e2cda01b0fbd61db69d9c65898f9077d',
    'scripts/check-client-endpoints.py': 'd6f9cebd8399a5cd026542e832919226c285c0531abfc05fde16f4e37e580963',
    'scripts/check-maintenance-health.py': 'aba733d951636a2beb5f2a007c84b0369620d8e119990d73d100fbf7aa6ac64e',
}
POLICY_CODE=r'''# The controller has verified these exact bytes with inputs(). Reuse the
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

'''
ADVISORY=r'''    # An application failure is advisory. Missing host evidence remains
    # a separate transport failure. Only a fixed state leaves the NAS.
    - name: Read advisory File Browser state
      ansible.builtin.raw: |
        python3 -I -B - <<'FB_STATE'
        import json, subprocess
        state = 'UNKNOWN'
        try:
            p = subprocess.run(['/usr/bin/midclt','call','app.get_instance','filebrowser'],
                               timeout=10, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            if p.returncode == 0:
                value = json.loads(p.stdout).get('state')
                if value in ('RUNNING','STOPPED','CRASHED','DEPLOYING'):
                    state = value
        except Exception:
            pass
        print(state)
        FB_STATE
      register: fb_app
      changed_when: false
      failed_when: false
      no_log: true
      diff: false
      check_mode: false

    - name: Report unavailable or unverified File Browser without failing updates
      ansible.builtin.debug:
        msg: "SERVICE_ADVISORY truenas FileBrowser app"
      when: (fb_app.rc | default(-1)) != 0 or (fb_app.stdout | default('') | trim) != 'RUNNING'

    - name: Probe the advisory File Browser TCP listener from the gateway
      ansible.builtin.wait_for:
        host: "{{ hostvars[inventory_hostname].ansible_host | default(inventory_hostname) }}"
        port: 30051
        state: started
        connect_timeout: 3
        timeout: 10
      delegate_to: cloudflare-gateway
      become: false
      register: fb_listener
      changed_when: false
      failed_when: false
      no_log: true
      check_mode: false

    - name: Report unavailable or unverified File Browser listener
      ansible.builtin.debug:
        msg: "SERVICE_ADVISORY truenas FileBrowser listener"
      when: (fb_listener.state | default('')) != 'started'


'''
UNITS={'ssh':'ssh_status','pvedaemon':'pvedaemon_status','pve-cluster':'pve_cluster_status',
       'dns':'technitium_status','sshd':'management_sshd_status','firewalld':'management_firewalld_status'}

def need(ok,reason):
    if not ok: raise SystemExit('STOP: '+reason)

def sha(src):
    return hashlib.sha256(src.encode()).hexdigest()

def once(src,old,new):
    need(src.count(old)==1,'Unexpected source layout.')
    return src.replace(old,new)

def playbook(src):
    for name,var in UNITS.items():
        # Keep the original query and display. Failure to establish a running
        # service is a failed assertion, including LoadState=not-found.
        line='      register: '+var+'\n      failed_when: false\n      changed_when: false\n'
        check="""
    - name: Require %s running
      ansible.builtin.assert:
        quiet: true
        that:
          - (%s.status.LoadState | default('')) == 'loaded'
          - (%s.status.ActiveState | default('')) == 'active'
          - (%s.status.SubState | default('')) == 'running'
        fail_msg: "Required service %s is inactive or unverified on {{ inventory_hostname }}"
"""%(name,var,var,var,name)
        src=once(src,line,line+check)
    start=src.index('    - name: Query TrueNAS File Browser app state')
    end=src.index('- name: Check AlmaLinux Management VM services',start)
    return src[:start]+ADVISORY+src[end:]

def health(h):
    h=once(h,'Phase 5.5 health rehearsal.', 'Weekly application, storage and service policy checks.')
    h=once(h,'def run(mode,gate=None):',POLICY_CODE+'\ndef run(mode,gate=None,lock_fd=9):')
    h=once(h,'    tests(k)\n',"""    tests(k)
    if mode!='nas':
        policy=service_api(data)
        policy.tests()
""")
    h=once(h,"        (d/'tasks').mkdir()", """        if mode!='nas':
            files['policy.yml']=json.dumps(policy.book(policy.commands()))
        (d/'tasks').mkdir()""")
    h=once(h,"        if mode=='plan':", """        if mode!='nas':
            cmds['policy']=k.checked(binary,d,env,'policy.yml',policy.POLICY)
            print('PASS: service assertions and exact 15 hosts.',flush=True)
        if mode=='plan':""")
    h=once(h,'        def sample(label):','        def applications(label):')
    start=h.index("        if mode in ('before','after'):")
    end=h.index('        fd=os.open(ROOT,',start)
    h=h[:start]+"""        def sample(label):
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
"""+h[end:]
    for phase in ('BEFORE','AFTER'):
        h=once(h,"        print('MAINTENANCE_HEALTH_"+phase+"=VERIFIED',flush=True)\n",'')
    return h

def pinned(src):
    # Resolve only literal hash manifests. K3s extends its original manifest.
    result={}
    for node in ast.parse(src).body:
        if isinstance(node,ast.Assign) and getattr(node.targets[0],'id','')=='PINS':
            result=ast.literal_eval(node.value)
        if isinstance(node,ast.Expr) and isinstance(node.value,ast.Call):
            fn=node.value.func
            if getattr(fn,'attr','')=='update' and getattr(fn.value,'id','')=='PINS':
                result.update(ast.literal_eval(node.value.args[0]))
    need(result,'Missing pinned inputs.')
    return result

def make(original):
    need({n:sha(v) for n,v in original.items()}==OLD,'Baseline drift.')
    goal=original.copy()
    goal[Y]=playbook(original[Y])
    for key in (K,S,C,H):
        before=pinned(original[key])
        src=health(original[key]) if key==H else original[key]
        for n,digest in before.items():
            need(OLD[n]==digest,'Original hash chain failed.')
            if goal[n]!=original[n]:
                src=once(src,digest,sha(goal[n]))
        goal[key]=src
        compile(src,key,'exec')
        need(pinned(src)=={n:sha(goal[n]) for n in before},'Proposed hash chain failed.')
    need({n for n in original if goal[n]!=original[n]}==set(KEYS),'Unexpected scope.')
    return goal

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

def simulations(d,launch):
    UPDATES=['proxmox','redhat','opensuse','apt','management','truenas']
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


def environment():
    return dict(PATH=os.environ['PATH'],HOME=str(Path.home()),LANG='C.UTF-8')

def policy_tests(ns,goal):
    p=ns['service_api'](goal)
    values={h:p.expected(h)+['running']*len(p.POLICY[h][1].split()) for h in p.POLICY}
    def output():
        data=''.join(json.dumps({'msg':'AUDIT52 '+h+' P52_'+','.join(v)})+'\n' for h,v in values.items())
        return data+'PLAY RECAP ***\n'+''.join(h+' : ok=4 changed=0 unreachable=0 failed=0 skipped=0 rescued=0 ignored=0\n' for h in p.POLICY)
    def case(phase,rc,out,verdict,issue=None):
        called=[]
        stream=io.StringIO()
        with contextlib.redirect_stdout(stream):
            try:
                ns['combined_sample'](p,phase,lambda:(rc,out),lambda:called.append(1))
            except SystemExit:
                need(verdict=='FAILED','Unexpected service-policy failure.')
            else:
                need(verdict!='FAILED','Unexpected service-policy acceptance.')
        rows=stream.getvalue().splitlines()
        need('SERVICE_POLICY_'+phase+'='+verdict in rows,'Wrong policy verdict.')
        if issue:
            need('SERVICE_POLICY '+phase+' '+issue in rows,'Missing or unsafe policy detail.')
        need(called==([] if verdict=='FAILED' and phase=='BEFORE' else [1]),'Wrong application check order.')
    for phase in ('BEFORE','AFTER'):
        good=output()
        case(phase,0,good,'PASS')
        for host,row in values.items():
            for i,unit in enumerate(p.units(host)):
                previous=row[i]
                required=i<len(p.expected(host))
                for state in ('inactive','unknown'):
                    row[i]=state
                    case(phase,0,output(),'FAILED' if required else 'WARN',
                         ('BLOCK' if required else 'WARN')+' '+host+' '+unit+' '+state)
                row[i]=previous
        # Even a zero exit cannot compensate for missing or contradictory evidence.
        first,rest=good.split('\n',1)
        for bad in (rest,first+'\n'+good,good.split('PLAY RECAP')[0],
                    good.replace('skipped=0','skipped=1',1),good.replace('ok=4','ok=3',1),
                    good.replace('unreachable=0','unreachable=1',1),
                    good.replace('P52_running','P52_unrecognized',1),
                    good.replace('failed=0','failed=1',1)):
            case(phase,0,bad,'FAILED')
        case(phase,2,good,'FAILED')
        case(phase,255,'','FAILED')
    print('PASS: both phases, all 32 service checks, 128 state changes and 20 evidence failures.')

def service_syntax(root,ns):
    k=ns['health_api']((root/K).read_text())
    (root/'ansible.cfg').write_text(k.CONFIG)
    env=environment()
    env.update(ANSIBLE_CONFIG=str(root/'ansible.cfg'),ANSIBLE_NOCOLOR='1',ANSIBLE_DEBUG='False',
               ANSIBLE_INVENTORY_ENABLED='ini',ANSIBLE_LOCAL_TEMP=str(root/'tmp'))
    binary=shutil.which('ansible-playbook')
    need(binary,'Ansible is missing from PATH.')
    for flag in ('--syntax-check','--list-hosts'):
        rc,out=k.execute([str(Path(binary).absolute()),'-i','inventory.ini',Y,flag],root,env,60)
        need(rc==0,'check-services.yml '+flag+' failed.')
    blocks=re.findall(r'^\s*hosts \(([0-9]+)\):[ \t]*\n((?:[ \t]+[\w.-]+[ \t]*\n?)+)',out,re.M)
    expected=[['proxmox'],['cloudflare-gateway'],list(ns['DOCKER']),['monitoring-lxc'],
              ['jellyfin-k3s-control-plane'],['technitium'],['truenas'],['management']]
    need(len(blocks)==len(expected) and all(int(n)==len(rows) and sorted(v.split())==sorted(rows)
         for (n,v),rows in zip(blocks,expected)),'Service play targets changed.')
    print('PASS: check-services.yml syntax, all eight play target lists and six required assertions.')

def validate(goal,preview,fd,current):
    with tempfile.TemporaryDirectory(prefix='policy52-') as tmp:
        d=Path(tmp).resolve()
        root=shadow(d,goal)
        simulations(d,goal[L])
        wiring_tests(root,goal)
        ns={'__name__':'phase52_rehearsal'}
        exec(compile(goal[H],H,'exec'),ns)
        ns.update(ROOT=root,LOCK_ROOT=ROOT)
        policy_tests(ns,goal)
        service_syntax(root,ns)
        if not preview:
            ns['run']('plan')
            return
        # Keep the actual controller lock. Only the rehearsal baseline and
        # shadow copies live in temporary storage. Never invoke the launcher.
        def guard():
            ns['held'](fd,ROOT)
            need(not os.path.lexists(ROOT.parent/'ansible-backups/.backup-active'),'Active backup marker.')
            need(inventory()==current,'Local inputs changed during preview.')
        ns['locked_check']=guard
        gate=d/'ansible-backups'/'.maintenance-0123456789'
        gate.mkdir(mode=0o700)
        print('READ-ONLY REHEARSAL. BEFORE and AFTER are consecutive samples. No updates between them.',flush=True)
        for stage in ('before','after'):
            guard()
            ns['run'](stage,gate,fd)
            guard()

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

def sync_dir(p):
    fd=os.open(p,os.O_DIRECTORY|os.O_RDONLY|os.O_NOFOLLOW)
    try: os.fsync(fd)
    finally: os.close(fd)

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
    fd,name=tempfile.mkstemp(dir=p.parent,prefix='.stage52-')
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


def inventory():
    out={}
    for name,digest in OLD.items():
        out[name]=read(ROOT/name,{digest,NEW.get(name,digest)},0o700 if name.endswith('.py') else None)
    need(os.access(ROOT/L,os.X_OK) and len(out[L].encode())==3589 and
         read(LIVE,{OLD[L]},0o755,True)==out[L],'Weekly launcher mismatch.')
    return out

def state(data):
    if all(sha(data[n])==OLD[n] for n in KEYS): return 'original'
    if all(sha(data[n])==NEW[n] for n in KEYS): return 'installed'
    return 'mixed'

def saved(data):
    directory(SAVE,True)
    need({p.name for p in SAVE.iterdir()}=={Path(n).name for n in KEYS},'Unexpected private originals.')
    result=data.copy()
    for n in KEYS:
        result[n]=read(SAVE/Path(n).name,{OLD[n]},0o600)
    return result

def backup(original):
    if not os.path.lexists(SAVE):
        with tempfile.TemporaryDirectory(dir=SAVE.parent,prefix='.policy52-') as tmp:
            d=Path(tmp)/'originals'
            d.mkdir(mode=0o700)
            for n in KEYS:
                p=d/Path(n).name
                with p.open('xb') as f:
                    os.fchmod(f.fileno(),0o600)
                    f.write(original[n].encode())
                    f.flush()
                    os.fsync(f.fileno())
                read(p,{OLD[n]},0o600)
            sync_dir(d)
            need(not os.path.lexists(SAVE),'Private directory appeared.')
            d.rename(SAVE)
            sync_dir(SAVE.parent)
    need(saved(original)==original,'Backup check failed.')
    print('Verified five private originals in',SAVE,flush=True)

def transition(start,goal):
    current=start.copy()
    order=KEYS if state(goal)=='installed' else tuple(reversed(KEYS))
    for n in order:
        if current[n]==goal[n]: continue
        need(inventory()==current,'Concurrent project change.')
        project_swap(n,current[n],goal[n])
        current[n]=goal[n]
    need(inventory()==goal,'Final readback failed.')

def run(action,fd):
    idle()
    current=inventory()
    status=state(current)
    print('Current state:',status,flush=True)
    if status=='mixed' and action!='rollback':
        raise SystemExit('STOP: mixed versions. Keep maintenance idle and review rollback.')
    if status!='original' or os.path.lexists(SAVE):
        original=saved(current)
    else:
        original=current
    if action=='rollback':
        if current!=original:
            idle()
            transition(current,original)
        need(inventory()==original,'Restoration incomplete.')
        print('ROLLBACK OK. Verified Phase 5.5 project hashes. Both launchers unchanged.')
        return
    if action=='verify':
        need(status=='installed','Correction is not installed.')
    goal=make(original)
    need({n:sha(v) for n,v in goal.items()}=={**OLD,**NEW},'Candidate hash mismatch.')
    validate(goal,action=='preview',fd,current)
    need(inventory()==current,'Concurrent project change during validation.')
    if action in ('plan','preview'):
        print('Scope: '+', '.join(KEYS))
        print(action.upper()+' OK. No project changes. Both launchers and Harry pins stay unchanged.')
        if action=='plan':print('Local checks only. No playbook tasks or managed host connections.')
        else:print('No maintenance between samples. No recovery claim. No package changes, backups or reboots.')
        return
    if action=='apply' and status=='original':
        idle()
        backup(original)
        idle()
        need(inventory()==original,'Inputs changed before deployment.')
        try:
            transition(original,goal)
            need(saved(goal)==original,'Changed backup.')
        except BaseException:
            print('Deployment interrupted. Restoring reviewed originals.',file=sys.stderr)
            try:
                transition(inventory(),original)
            except BaseException:
                sys.exit('STOP: automatic restoration incomplete. Keep maintenance idle. Review before rollback.')
            print('Originals restored and verified.',file=sys.stderr)
            raise
    else:
        need(status=='installed' and current==goal,'Unexpected local state.')
        print('Already installed. No replacement needed.')
    need(inventory()==goal and saved(goal)==original,'Installed or private files changed.')
    print(action.upper()+' OK. Five project files and private originals verified.')
    print('Both launchers match the 3589-byte pin. No change to Harry pins, schedule or reboot policy.')
    print('No managed host contact, maintenance, package operations or reboots.')

def main():
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('plan','preview','apply','verify','rollback'),nargs='?',default='plan')
    action=parser.parse_args().action
    need(os.getuid()==os.geteuid()!=0 and pwd.getpwuid(os.getuid()).pw_name=='izaman'
         and socket.gethostname().split('.')[0]=='alma-mgmt','Use izaman on Alma-MGMT without sudo.')
    for path in (ROOT.parent,ROOT,ROOT/'scripts',ROOT/'playbooks',ROOT/'playbooks/tasks'):
        directory(path)
    for path in (SAVE.parent,ROOT.parent/'ansible-backups'):
        directory(path,True)
    fd=os.open(ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise SystemExit('STOP: project lock held. Wait for the active job.')
        run(action,fd)
    finally:
        os.close(fd)

if __name__=='__main__':
    try: main()
    except KeyboardInterrupt: sys.exit('STOP: interrupted. Check the local state before continuing.')
    except subprocess.TimeoutExpired: sys.exit('STOP: timed out. Check for unfinished probes before retrying.')
    except OSError as exc: sys.exit('STOP: local or probe error ('+type(exc).__name__+'). Review paths and permissions.')
