#!/usr/bin/env python3
"""Ansible Configuration Revamp 3.6. Read-only plan and optional private staging.
Run as izaman on alma-mgmt. No installation, sudo, SSH or maintenance.
plan: check the reviewed sources, lock behavior, syntax and exact inventory.
stage: also save a private, non-executable review copy outside the project.
Do not deploy or change the collector pins until both copies are reviewed.
"""
import argparse
import fcntl
import hashlib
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

HOME = Path('/home/izaman/homelab')
ROOT = HOME / 'ansible'
LIVE = Path('/usr/bin/maintenance')
STAGE = HOME / 'ansible-originals' / 'phase3-safeguards-review'
PIN = 'd5c195a6ab849a972b0eef92055fd04ce8e796c3794df4a45a3d94663949714a'
PINS = {
    'health-check.yml': 'b6d267eff9a7bf10e224298d535b55cf0439b8537411bfbfe04551498de88ee3',
    'truenas-health-check.yml': '6d03add0d4fbd6e77a68afaed0d6d53cab481d5f9f8b1c38de46b57a6cd388a4',
    'backup-configs.yml': '1d7dc6fb821301cbc994d840d8a86aa493feb3b5038e8db7c143a52d9658e1ca',
    'update-truenas.yml': '6068d5112ff65afe3483ac014508b990c65282d0bacf3a45722afa6440c5c631',
}
LINUX = sorted('''cloudflare-gateway hermes-agent immich jellyfin jellyfin-k3s
jellyfin-k3s-ctrl-plane kuma-homepage management minecraft minecraft2
monitoring-lxc proxmox rocky-gitea technitium'''.split())
LOCK = r'''
if [[ "$(/usr/bin/id -un)" != izaman || "$(/usr/bin/hostname -s)" != alma-mgmt ]]; then
    echo "Maintenance blocked: unexpected controller or account." >&2
    exit 1
fi
# Both launcher copies open the same project directory. Never delete a lock file.
exec 9<.
if /usr/bin/flock -n -E 75 9; then
    :
else
    rc=$?
    echo "Maintenance blocked: project lock busy or unavailable (rc=$rc)." >&2
    exit "$rc"
fi
backup_root=/home/izaman/homelab/ansible-backups
if [[ -e "$backup_root/.backup-active" || -L "$backup_root/.backup-active" ]]; then
    echo "Maintenance blocked: inspect the existing backup lock." >&2
    exit 75
fi
gate_dir=$(/usr/bin/mktemp -d "$backup_root/.maintenance-XXXXXXXXXX")
cleanup_gate() {
    /usr/bin/rmdir -- "$gate_dir" 2>/dev/null || true
}
trap cleanup_gate EXIT
'''
# Check the expected hosts even if an imported play would silently match none.
HEADER = r"""---
- name: Require a private maintenance run and the expected inventory
  hosts: localhost
  connection: local
  become: false
  gather_facts: false
  any_errors_fatal: true
  tasks:
    - name: Validate the controller proof location and target aliases
      ansible.builtin.assert:
        quiet: true
        that:
          - not ansible_check_mode
          - maintenance_proof is defined
          - maintenance_proof is match('^/home/izaman/homelab/ansible-backups/[.]maintenance-[A-Za-z0-9]{10}/@KIND@$')
          - maintenance_proof | realpath == maintenance_proof
          - groups['linux_maintenance_targets'] | sort == @LINUX@
          - groups['truenas_servers'] == ['truenas']

- import_playbook: @SOURCE@

- name: Verify @KIND@ evidence from this invocation
  hosts: localhost
  connection: local
  become: false
  gather_facts: false
  any_errors_fatal: true
  tasks:
"""
HEALTH = r"""    - name: Require successful Linux probes on every host, allowing reported failed units
      ansible.builtin.assert:
        quiet: true
        that:
          - target.hostname_result.rc == 0 and target.hostname_result.stdout | trim | length > 0
          - target.uptime_result.rc == 0 and target.uptime_result.stdout | trim | length > 0
          - target.disk_result.rc == 0 and target.disk_result.stdout | trim | length > 0
          - target.memory_result.rc == 0 and target.memory_result.stdout | trim | length > 0
          - target.failed_services_result.rc == 0 and target.failed_services_result.stdout | trim | length > 0
        fail_msg: "One or more Linux health probes are missing or failed."
      vars:
        target: "{{ hostvars[item] }}"
      loop: "{{ groups['linux_maintenance_targets'] }}"
      no_log: true
"""
NAS = r"""    - name: Require known TrueNAS readiness, version and noncritical alert levels
      vars:
        nas: "{{ hostvars['truenas'] }}"
        alerts: "{{ nas.truenas_alerts_raw.stdout | trim | from_json }}"
      ansible.builtin.assert:
        quiet: true
        that:
          - nas.truenas_ready.rc == 0
          - nas.truenas_ready.stdout | trim | lower == 'true'
          - nas.truenas_version.rc == 0
          - nas.truenas_version.stdout | trim | length > 0
          - nas.truenas_alerts_raw.rc == 0
          - alerts is sequence and alerts is not string and alerts is not mapping
          - nas.phase2_alert_count is integer and nas.phase2_alert_count == alerts | length
          - alerts | map(attribute='level') | reject('in', ['INFO','NOTICE','WARNING']) | list | length == 0
      no_log: true
      diff: false
"""
BACKUP = r"""    - name: Check this backup's registered snapshot and restore results
      vars:
        run: "{{ hostvars['management'] }}"
        snaps: "{{ run.saved_snapshots.stdout | from_json }}"
      ansible.builtin.assert:
        quiet: true
        that:
          - run.backup_run.changed
          - run.backup_run.path is match('^/home/izaman/homelab/ansible-backups/[0-9]{8}T[0-9]{6}Z-[a-z0-9_]{8}$')
          - run.backup_run.path | realpath == run.backup_run.path
          - run.restic_backup.rc == 0
          - run.saved_snapshots.rc == 0
          - run.verified_diff.rc == 0
          - snaps | length == 1
          - snaps[0].paths == [run.backup_run.path]
          - snaps[0].id is match('^[a-f0-9]{64}$')
      no_log: true

    - name: Inspect only the receipt for the current run
      ansible.builtin.stat:
        path: "{{ hostvars['management'].backup_run.path }}.receipt"
        follow: false
        get_checksum: false
        get_mime: false
        get_attributes: false
      register: receipt
      no_log: true

    - name: Require a private regular file owned by izaman
      ansible.builtin.assert:
        quiet: true
        that:
          - receipt.stat.exists and receipt.stat.isreg and not receipt.stat.islnk
          - receipt.stat.pw_name == 'izaman' and receipt.stat.mode == '0600'
          - receipt.stat.nlink == 1 and 0 < receipt.stat.size < 2048
      no_log: true

    - name: Match the full snapshot ID, restore result and all fourteen names
      vars:
        run: "{{ hostvars['management'] }}"
        sid: "{{ (run.saved_snapshots.stdout | from_json | first).id }}"
        body: "{{ lookup('ansible.builtin.file', run.backup_run.path ~ '.receipt', rstrip=false) }}"
        # v5 may write the separators as two literal characters.
        escaped_lf: '\n'
        lf: "\n"
        lines: "{{ body.replace(escaped_lf, lf).splitlines() }}"
      ansible.builtin.assert:
        quiet: true
        that:
          - lines[0] == 'Snapshot ' ~ sid
          - lines[1] == 'Restore comparison passed'
          - lines[2:] == groups['linux_maintenance_targets'] | sort
      no_log: true
      diff: false
"""
FOOTER = r"""
    - name: Confirm this gate to the waiting launcher
      ansible.builtin.command:
        argv: [/usr/bin/mkdir, -m, '0700', --, "{{ maintenance_proof }}"]
      changed_when: false
"""
STEPS = [('linux', 'health-check.yml', HEALTH), ('nas', 'truenas-health-check.yml', NAS),
         ('backup', 'backup-configs.yml', BACKUP)]

def require(ok, msg):
    if not ok:
        raise ValueError(msg)

def sha(b):
    return hashlib.sha256(b).hexdigest()

def build(original):
    marker = 'cd /home/izaman/homelab/ansible\n'
    require(original.count(marker) == 1, 'Unexpected launcher directory.')
    script = original.replace(marker, marker+LOCK)
    out = {}
    for kind,source,checks in STEPS:
        fn = 'maintenance-'+kind+'.yml'
        yml = HEADER.replace('@KIND@',kind).replace('@SOURCE@',source).replace('@LINUX@',repr(LINUX))
        out[fn] = (yml + checks + FOOTER).encode()
        old = 'ansible-playbook playbooks/'+source+'\n'
        require(script.count(old)==1, 'Unexpected call to '+source)
        call = ('ansible-playbook playbooks/'+fn+' -e "maintenance_proof=$gate_dir/'+kind+'"\n'
                'if ! /usr/bin/rmdir -- "$gate_dir/'+kind+'"; then\n'
                '    echo "Maintenance blocked: missing '+kind+' verification." >&2\n'
                '    exit 1\nfi\n')
        if kind=='backup':
            call += ('if [[ -e "$backup_root/.backup-active" || -L "$backup_root/.backup-active" ]]; then\n'
                     '    echo "Maintenance blocked: backup lock still present." >&2\n    exit 75\nfi\n')
        script = script.replace(old, call)
    marker = 'echo "=== Updating Proxmox'
    require(script[script.index(marker):] == original[original.index(marker):], 'Update sequence drift.')
    out['maintenance.sh'] = script.encode()
    return out

def source(p, installed=False):
    st=p.lstat()
    require(stat.S_ISREG(st.st_mode) and p.resolve()==p and st.st_nlink==1 and
            st.st_uid==(0 if installed else os.getuid()) and not st.st_mode & 0o7022
            and 0<st.st_size<500000,'Unexpected file metadata: '+str(p))
    if installed:
        require(st.st_gid==0 and stat.S_IMODE(st.st_mode)==0o755 and st.st_size==1168,
                'Check launcher metadata with Harry.')
    return p.read_bytes()

def review():
    require(os.getuid()==os.geteuid()!=0 and pwd.getpwuid(os.getuid()).pw_name=='izaman'
            and socket.gethostname().split('.')[0]=='alma-mgmt','Run as izaman on Alma-MGMT.')
    for p in (HOME,ROOT,ROOT/'playbooks',ROOT/'scripts',HOME/'ansible-backups'):
        st=p.lstat()
        require(p.resolve()==p and stat.S_ISDIR(st.st_mode) and st.st_uid==os.getuid()
                and not st.st_mode & 0o022,'Unexpected directory: '+str(p))
    orig=source(LIVE,True)
    require(sha(orig)==PIN and source(ROOT/'scripts/maintenance.sh')==orig,
            'Installed or project launcher differs from the 3.5 baseline.')
    files={}
    for n,pin in PINS.items():
        files[n]=source(ROOT/'playbooks'/n)
        require(sha(files[n])==pin,'Review changed playbook: '+n)
    out=build(orig.decode())
    for n in out:
        if n.endswith('.yml'):
            require(not os.path.lexists(ROOT/'playbooks'/n),'Already exists: '+n)
    require(not os.path.lexists(HOME/'ansible-backups/.backup-active'),
            'Existing backup lock. Check active jobs and recovery state. Do not delete it.')
    return files,out,source(ROOT/'inventory.ini')

def checks(files,out,inventory):
    exe=shutil.which('ansible-playbook')
    require(exe,'ansible-playbook missing from PATH.')
    env={'PATH':os.environ['PATH'],'HOME':str(Path.home()),'LANG':'C.UTF-8','ANSIBLE_NOCOLOR':'1'}
    subprocess.run(['/bin/bash','-n'],input=out['maintenance.sh'],env=env,check=True,timeout=10)
    with tempfile.TemporaryDirectory(prefix='maintenance36-') as tmp:
        d=Path(tmp)
        (d/'ansible.cfg').write_text('[defaults]\nretry_files_enabled=False\n')
        (d/'inventory.ini').write_bytes(inventory)
        env.update(ANSIBLE_CONFIG=str(d/'ansible.cfg'),ANSIBLE_LOCAL_TEMP=str(d/'local'))
        for n,b in {**files,**out}.items():
            (d/n).write_bytes(b)
        # Independent opens on an isolated directory. Never take a live lock.
        fd=os.open(d,os.O_RDONLY|os.O_DIRECTORY)
        try:
            for held,expected in [(True,75),(False,0)]:
                fcntl.flock(fd,fcntl.LOCK_EX if held else fcntl.LOCK_UN)
                result=subprocess.run(['/usr/bin/flock','-n','-E','75',str(d),'/usr/bin/true'],
                                      env=env,timeout=10)
                require(result.returncode==expected,'Lock contention or release failed.')
        finally:
            os.close(fd)
        print('PASS: Bash syntax, temporary lock contention and release.')
        for kind,_,_ in STEPS:
            name='maintenance-'+kind+'.yml'
            for action in ('--syntax-check','--list-hosts'):
                result=subprocess.run([exe,'-i','inventory.ini',action,name],env=env,cwd=d,
                                      capture_output=True,text=True,timeout=90)
                require(result.returncode==0,name+' failed '+action)
            blocks=re.findall(r'^\s*hosts \((\d+)\):[ \t]*\n((?:[ \t]+[\w.-]+[ \t]*\n?)+)',
                              result.stdout,re.M)
            expected=[['localhost'],['truenas'] if kind=='nas' else LINUX,['localhost']]
            require([sorted(b.split()) for _,b in blocks]==expected,'Review targets: '+name)
            print('PASS:',name,'syntax and exact targets:',len(expected[1]))

def stage(out):
    parent=STAGE.parent
    st=parent.lstat()
    require(parent.resolve()==parent and stat.S_ISDIR(st.st_mode) and st.st_uid==os.getuid()
            and stat.S_IMODE(st.st_mode)==0o700,'Expected private ansible-originals directory.')
    if not os.path.lexists(STAGE):
        with tempfile.TemporaryDirectory(dir=parent,prefix='.review36-') as tmp:
            d=Path(tmp)/'review'
            d.mkdir(mode=0o700)
            for n,b in out.items():
                (d/n).write_bytes(b)
            require(not os.path.lexists(STAGE),'Concurrent staging detected.')
            d.rename(STAGE)
    st=STAGE.lstat()
    require(STAGE.resolve()==STAGE and stat.S_ISDIR(st.st_mode) and st.st_uid==os.getuid()
            and stat.S_IMODE(st.st_mode)==0o700 and {p.name for p in STAGE.iterdir()}==set(out),
            'Unexpected review directory.')
    for n,b in out.items():
        p=STAGE/n
        require(source(p)==b and stat.S_IMODE(p.stat().st_mode)==0o600,'Review staged file: '+n)
    print('Private review files verified:', STAGE)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['plan','stage'],nargs='?',default='plan')
    action=parser.parse_args().action
    os.umask(0o077)
    inputs=review()
    print('PASS: installed and project launchers and four playbook hashes.')
    checks(*inputs)
    require(review()==inputs,'Files changed during validation.')
    out=inputs[1]
    if action=='stage':
        stage(out)
    print('PROPOSED ONLY. Keep the current collector pins.')
    print('Candidate launcher bytes:',len(out['maintenance.sh']))
    print('Candidate launcher SHA256:',sha(out['maintenance.sh']))
    print(action.upper()+' OK. No project or installed files changed. No playbook tasks or maintenance run.')

if __name__=='__main__':
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit('STOP: '+str(exc))
