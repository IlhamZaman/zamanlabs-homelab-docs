#!/usr/bin/env python3
"""Ansible Configuration Revamp 5.3. TrueNAS alert evidence.
plan and verify are local. preview runs the proposed health play only.
apply and rollback change two local files under the project lock.
"""
import argparse, fcntl, hashlib, os, pwd, re, shutil, socket, stat, subprocess, sys, tempfile, textwrap
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HOME=Path('/home/izaman')
ROOT=HOME/'homelab/ansible'
SAVE=ROOT.parent/'ansible-originals/phase5-alerts'
HEALTH='playbooks/truenas-health-check.yml'
POLICY='scripts/check-service-policy.py'
PINS={
 'inventory.ini':'5c86202886f0b41d0f08624d84110e344f2f948f0952089b9d7761149e70af85',
 'playbooks/maintenance-nas.yml':'f4223b3f6fedfbd388d688e60b8979fbcbff7be481bbee4be135afbe6f1c740e',
 'playbooks/update-truenas.yml':'6068d5112ff65afe3483ac014508b990c65282d0bacf3a45722afa6440c5c631',
 'scripts/maintenance-k3s.py':'63d13bf05d78525098fb8f84835ac366845dc858aba84c0cadafd3f4237191de',
 'scripts/maintenance.sh':'4a5205b069bd7a424167298b435fc07d30533d7771d6eff3795edb3b1edd3aa6'}

OLD = b'---\n- name: TrueNAS health check\n  hosts: truenas_servers\n  become: false\n  gather_facts: false\n  serial: 1\n\n  tasks:\n    - name: Verify midclt exists\n      ansible.builtin.raw: test -x /usr/bin/midclt\n      changed_when: false\n\n    - name: Wait for TrueNAS middleware to become ready\n      ansible.builtin.raw: /usr/bin/midclt call system.ready\n      register: truenas_ready\n      until: truenas_ready.stdout | trim | lower == "true"\n      retries: 30\n      delay: 10\n      changed_when: false\n\n    - name: Show TrueNAS middleware readiness result\n      ansible.builtin.debug:\n       msg: "TrueNAS middleware ready result: {{ truenas_ready.stdout | trim }}"\n\n    - name: Get TrueNAS version\n      ansible.builtin.raw: /usr/bin/midclt call system.version\n      register: truenas_version\n      changed_when: false\n\n    - name: Get TrueNAS active alerts\n      ansible.builtin.raw: /usr/bin/midclt call alert.list\n      register: truenas_alerts_raw\n      changed_when: false\n      failed_when: false\n      diff: false\n      no_log: true\n\n    - name: Parse TrueNAS alerts\n      ansible.builtin.set_fact:\n        phase2_alert_count: "{{ (rows | length) if rows is sequence and rows is not mapping and rows is not string else \'UNKNOWN\' }}"\n      vars:\n        rows: "{{ truenas_alerts_raw.stdout | trim | from_json }}"\n      when: truenas_alerts_raw.rc == 0 and (truenas_alerts_raw.stdout | trim | length) > 0\n      diff: false\n      no_log: true\n\n    - name: Show TrueNAS health summary\n      ansible.builtin.debug:\n        msg:\n          - "TrueNAS host: {{ inventory_hostname }}"\n          - "TrueNAS version: {{ truenas_version.stdout | trim }}"\n          - "TrueNAS middleware ready: {{ truenas_ready.stdout | trim }}"\n          - "TrueNAS active alerts: {{ phase2_alert_count | default(\'UNKNOWN\') }}"\n'
NEW = r'''---
- name: TrueNAS health check
  hosts: truenas_servers
  become: false
  gather_facts: false
  serial: 1

  tasks:
    - name: Require the single TrueNAS inventory alias
      ansible.builtin.assert:
        quiet: true
        that:
          - groups['truenas_servers'] == ['truenas']
          - inventory_hostname == 'truenas'
          - (ansible_connection | default('ssh')) != 'local'

    - name: Verify midclt exists
      ansible.builtin.raw: test -x /usr/bin/midclt
      check_mode: false
      changed_when: false

    - name: Wait for TrueNAS middleware to become ready
      ansible.builtin.raw: /usr/bin/midclt call system.ready
      register: truenas_ready
      until: truenas_ready.rc == 0 and truenas_ready.stdout | trim | lower == "true"
      retries: 30
      delay: 10
      check_mode: false
      changed_when: false

    - name: Show TrueNAS middleware readiness result
      ansible.builtin.debug:
       msg: "TrueNAS middleware ready result: {{ truenas_ready.stdout | trim }}"

    - name: Get TrueNAS version
      ansible.builtin.raw: /usr/bin/midclt call system.version
      register: truenas_version
      check_mode: false
      changed_when: false

    - name: Query TrueNAS alerts and return only validated levels
      ansible.builtin.raw: |
        python3 -I -B - <<'END_ALERT_QUERY'
        import json, subprocess, sys
        def stop(code):
            sys.exit(code)
        def distinct(pairs):
            obj = dict(pairs)
            if len(obj) != len(pairs):
                raise ValueError()
            return obj
        def reject(value):
            raise ValueError()
        try:
            p = subprocess.run(['/usr/bin/midclt', 'call', 'alert.list'], timeout=25,
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            stop(42)
        except OSError:
            stop(41)
        if p.returncode:
            stop(41)
        if not p.stdout.strip():
            stop(43)
        try:
            rows = json.loads(p.stdout.decode('utf-8'), object_pairs_hook=distinct, parse_constant=reject)
        except (ValueError, RecursionError):
            stop(44)
        if not isinstance(rows, list):
            stop(45)
        safe = []
        for row in rows:
            if not isinstance(row, dict):
                stop(46)
            level = row.get('level')
            if level not in ('INFO', 'NOTICE', 'WARNING', 'CRITICAL', 'ALERT', 'EMERGENCY'):
                stop(47)
            safe.append(dict(level=level))
        print(json.dumps(safe, separators=(',', ':')))
        END_ALERT_QUERY
      register: truenas_alerts_raw
      changed_when: false
      failed_when: false
      check_mode: false
      no_log: true
      diff: false

    - name: Reject failed or unverifiable alert queries
      ansible.builtin.fail:
        msg: >-
          TrueNAS alert check stopped. {{
          {41: 'QUERY_FAILED', 42: 'QUERY_TIMEOUT', 43: 'EMPTY_RESPONSE',
           44: 'INVALID_JSON', 45: 'EXPECTED_LIST', 46: 'INVALID_ROW',
           47: 'UNKNOWN_LEVEL'}.get(truenas_alerts_raw.rc | default(-1), 'PROBE_FAILED') }}
      when: (truenas_alerts_raw.rc | default(-1)) != 0

    - name: Verify alert evidence before counting
      ansible.builtin.assert:
        quiet: true
        that:
          - rows is sequence and rows is not mapping and rows is not string
          - rows | select('mapping') | list | length == rows | length
          - rows | map(attribute='level') | reject('in', ['INFO','NOTICE','WARNING','CRITICAL','ALERT','EMERGENCY']) | list | length == 0
      vars:
        rows: "{{ truenas_alerts_raw.stdout | trim | from_json }}"
      no_log: true
      diff: false

    - name: Count valid alerts for the health summary and weekly verification
      ansible.builtin.set_fact:
        phase2_alert_count: "{{ rows | length }}"
        phase5_blocking_count: "{{ rows | map(attribute='level') | select('in', ['CRITICAL','ALERT','EMERGENCY']) | list | length }}"
      vars:
        rows: "{{ truenas_alerts_raw.stdout | trim | from_json }}"
      no_log: true
      diff: false

    - name: Show TrueNAS health summary
      ansible.builtin.debug:
        msg:
          - "TrueNAS host: {{ inventory_hostname }}"
          - "TrueNAS version: {{ truenas_version.stdout | trim }}"
          - "TrueNAS middleware ready: {{ truenas_ready.stdout | trim }}"
          - "TrueNAS active alerts: {{ phase2_alert_count }}"
          - "TrueNAS blocking alerts: {{ phase5_blocking_count }}"

    - name: Require the same allowed alert levels as weekly maintenance
      ansible.builtin.assert:
        quiet: true
        that:
          - phase5_blocking_count == 0
        fail_msg: "TrueNAS alert check stopped. BLOCKING_ALERT"
'''.encode()
OLD_POLICY = '7e7b3c5cb72d30ef1ef64ccd285084023ca32b89fa4fff1028e076de2ecf44f0'
NEW_POLICY = '83d27fb2017a8dacd97ffb45c77ae640ade8bbd6c3bdba13287cbe5f79536d1e'

def need(ok,msg):
    if not ok: raise SystemExit('STOP: '+msg)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def tests():
    from contextlib import redirect_stdout
    from io import StringIO
    import json
    source=textwrap.dedent(NEW.decode().split("<<'END_ALERT_QUERY'\n",1)[1].split('\n        END_ALERT_QUERY',1)[0])
    code=compile(source,'alert probe','exec')
    cases=[(b'[]',0,0,[]),(b'[]',1,41,None),(b'',0,43,None),(b'  ',0,43,None),
           (b'bad',0,44,None),(b'null',0,45,None),(b'{}',0,45,None),
           (b'[1]',0,46,None),(b'[{}]',0,47,None),(b'[{"level":"OTHER"}]',0,47,None),
           (b'[{"level":"INFO","level":"INFO"}]',0,44,None),(b'[NaN]',0,44,None),
           (None,0,42,None),(None,1,41,None)]
    for level in ('INFO','NOTICE','WARNING','CRITICAL','ALERT','EMERGENCY'):
        cases.append((json.dumps([dict(level=level,description='PRIVATE_FIXTURE')]).encode(),0,0,[dict(level=level)]))
    for payload,rc,want,rows in cases:
        def fake(argv,**kw):
            need(argv==['/usr/bin/midclt','call','alert.list'],'Unexpected alert command.')
            if payload is None:
                if rc: raise OSError()
                raise subprocess.TimeoutExpired(argv,25)
            return SimpleNamespace(returncode=rc,stdout=payload)
        stream=StringIO()
        status=0
        with patch.object(subprocess,'run',fake),redirect_stdout(stream):
            try: exec(code,{})
            except SystemExit as exc: status=exc.code
        need(status==want and (json.loads(stream.getvalue())==rows if not want else not stream.getvalue()),
             'Offline alert test failed.')
    print('PASS: %d offline cases including command errors, invalid data and all six severity levels.' % len(cases))

def directory(path):
    st=path.lstat()
    need(stat.S_ISDIR(st.st_mode) and path.resolve()==path and st.st_uid==os.getuid()
         and not st.st_mode & 0o022,'Check directory ownership or permissions: '+str(path))

def read(p):
    with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as f:
        st=os.fstat(f.fileno())
        need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and st.st_uid==os.getuid()
             and not st.st_mode & 0o7022 and 0<st.st_size<200000,'Check file: '+str(p))
        return f.read()

def inputs():
    need(not os.path.lexists(ROOT.parent/'ansible-backups/.backup-active'),'Backup marker present.')
    data={k:read(ROOT/k) for k in PINS}
    for k,v in data.items(): need(sha(v)==PINS[k],'Unexpected input: '+k)
    return data

def state():
    current={k:read(ROOT/k) for k in (HEALTH,POLICY)}
    need(current[HEALTH] in (OLD,NEW),'Health playbook changed. Review it first.')
    need(sha(current[POLICY]) in (OLD_POLICY,NEW_POLICY) and
         stat.S_IMODE((ROOT/POLICY).stat().st_mode)==0o700,'Unrecognized 5.2 checker or permissions.')
    original=current[POLICY].replace(sha(NEW).encode(),sha(OLD).encode())
    revised=original.replace(sha(OLD).encode(),sha(NEW).encode())
    need(sha(original)==OLD_POLICY and sha(revised)==NEW_POLICY,'Unexpected checker transformation.')
    compile(revised,'service checker','exec')
    return current,{HEALTH:OLD,POLICY:original},{HEALTH:NEW,POLICY:revised}

def invoke(args,d,env,seconds):
    import signal
    p=subprocess.Popen(args,cwd=d,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT,start_new_session=True)
    try: out=p.communicate(timeout=seconds)[0]
    except BaseException:
        try: os.killpg(p.pid,signal.SIGKILL)
        except ProcessLookupError: pass
        p.wait()
        raise
    return p.returncode,out.decode('utf-8','replace')

def check(data,candidate,preview):
    binary=shutil.which('ansible-playbook')
    need(binary,'Put ansible-playbook on PATH.')
    with tempfile.TemporaryDirectory(prefix='tn53-') as tmp:
        d=Path(tmp)
        (d/'ansible.cfg').write_text("""[defaults]
host_key_checking = True
retry_files_enabled = False
stdout_callback = default
timeout = 12
[ssh_connection]
ssh_args = -o ControlMaster=no -o ControlPath=none -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/home/izaman/.ssh/known_hosts_ansible -o ConnectTimeout=10 -o ConnectionAttempts=1 -o ServerAliveInterval=10 -o ServerAliveCountMax=2
""")
        env=dict(PATH=os.environ['PATH'],HOME=str(HOME),LANG='C.UTF-8',ANSIBLE_CONFIG=str(d/'ansible.cfg'),
                 ANSIBLE_NOCOLOR='1',ANSIBLE_INVENTORY_ENABLED='ini',ANSIBLE_LOCAL_TEMP=str(d/'tmp'))
        (d/'inventory.ini').write_bytes(data['inventory.ini'])
        (d/'truenas-health-check.yml').write_bytes(candidate)
        (d/'maintenance-nas.yml').write_bytes(data['playbooks/maintenance-nas.yml'])
        base=[str(Path(binary).absolute()),'-i','inventory.ini']
        cmd=base+['truenas-health-check.yml']
        rc,_=invoke(base+['maintenance-nas.yml','--syntax-check'],d,env,90)
        need(rc==0,'Syntax error in weekly gate or imported health play.')
        rc,out=invoke(cmd+['--list-hosts'],d,env,90)
        need(rc==0 and re.findall(r'(?m)^\s*hosts \((\d+)\):\s*\n\s*([\w.-]+)\s*$',out)==[('1','truenas')],
             'Expected only truenas.')
        print('PASS: weekly import syntax and single health target truenas.',flush=True)
        if not preview: return
        need(candidate==NEW,'Unexpected preview candidate.')
        print('Read-only health query on truenas. No weekly gate or updater execution.',flush=True)
        rc,out=invoke(cmd+['--limit','truenas','--check'],d,env,510)
        for reason in ['QUERY_FAILED','QUERY_TIMEOUT','EMPTY_RESPONSE','INVALID_JSON','EXPECTED_LIST',
                       'INVALID_ROW','UNKNOWN_LEVEL','PROBE_FAILED','BLOCKING_ALERT']:
            if 'TrueNAS alert check stopped. '+reason in out:
                raise SystemExit('STOP: TrueNAS alert check stopped. '+reason)
        need(rc==0,'Ansible health check failed. Check connectivity, readiness and probe availability.')
        def number(label):
            matches=re.findall(re.escape(label)+r': (\d+)\b',out)
            need(len(matches)==1,'Incomplete health summary.')
            return int(matches[0])
        total=number('TrueNAS active alerts')
        need(number('TrueNAS blocking alerts')==0 and
             re.search(r'TrueNAS middleware ready: true\b',out,re.I) and
             re.search(r'(?m)^truenas\s+: ok=\d+\s+changed=0\s+unreachable=0\s+failed=0\b',out),
             'Unexpected health results.')
        print('TrueNAS middleware ready. Valid alerts: %d. Blocking: 0. Changed: 0.'%total)

def backups(old,create):
    if create:
        directory(SAVE.parent)
        SAVE.mkdir(mode=0o700,exist_ok=True)
    directory(SAVE)
    need(stat.S_IMODE(SAVE.stat().st_mode)==0o700,'Backup directory must be private.')
    for k,body in old.items():
        p=SAVE/Path(k).name
        if create and not os.path.lexists(p):
            with p.open('xb') as f:
                f.write(body)
                f.flush()
                os.fsync(f.fileno())
        need(read(p)==body and stat.S_IMODE(p.stat().st_mode)==0o600,'Check original: '+k)
    print('Verified private originals in',SAVE)

def replace(path,before,after):
    st=path.lstat()
    with tempfile.NamedTemporaryFile(dir=path.parent,prefix='.phase53-',delete=False) as f:
        temp=Path(f.name)
        try:
            f.write(after)
            f.flush()
            if st.st_gid!=os.fstat(f.fileno()).st_gid: os.fchown(f.fileno(),-1,st.st_gid)
            os.fchmod(f.fileno(),stat.S_IMODE(st.st_mode))
            os.fsync(f.fileno())
            need(read(temp)==after and read(path)==before,'Concurrent edit or temporary file mismatch.')
            os.replace(temp,path)
        finally: temp.unlink(missing_ok=True)

def run(mode):
    need(mode in ('plan','preview','apply','verify','rollback'),'Unsupported mode.')
    need(os.getuid()==os.geteuid()!=0 and pwd.getpwuid(os.getuid()).pw_name=='izaman'
         and socket.gethostname().split('.')[0]=='alma-mgmt','Use izaman on Alma-MGMT without sudo.')
    for d in (HOME,ROOT.parent,ROOT,ROOT/'scripts',ROOT/'playbooks'): directory(d)
    fd=os.open(ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise SystemExit('STOP: project maintenance lock busy.')
        data=inputs()
        current,old,new=state()
        print('Local state:', '5.2' if current==old else '5.3' if current==new else 'partial installation')
        if current!=old or os.path.lexists(SAVE): backups(old,False if current!=old else mode=='apply')
        if mode=='verify': need(current==new,'5.3 is not fully installed.')
        tests()
        goal=old if mode=='rollback' else new
        check(data,goal[HEALTH],mode=='preview')
        need(inputs()==data and state()[0]==current,'Inputs changed during review.')
        if mode in ('apply','rollback') and current!=goal:
            if current==old: backups(old,True)
            written=[]
            try:
                for k in (HEALTH,POLICY):
                    if current[k]!=goal[k]:
                        replace(ROOT/k,current[k],goal[k])
                        written.append(k)
                need(state()[0]==goal and inputs()==data,'Failed post-install check.')
            except BaseException:
                for k in reversed(written): replace(ROOT/k,goal[k],current[k])
                raise
            print('Verified local health playbook and service-checker checksum.')
        if mode=='plan': print('Scope: '+HEALTH+' and the matching checksum in '+POLICY+'.')
        print(mode.upper()+' OK. '+('No project changes.' if mode=='preview' else 'No managed hosts contacted.'))
    finally: os.close(fd)

if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',nargs='?',default='plan',choices=('plan','preview','apply','verify','rollback'))
    try: run(parser.parse_args().mode)
    except subprocess.TimeoutExpired: raise SystemExit('STOP: Ansible timed out. No further work requested.')
    except OSError as exc: raise SystemExit('STOP: local file or execution error: '+str(exc))
