#!/usr/bin/env python3
"""Ansible Configuration Revamp 3.4 | local management identity safeguards.

Run as izaman on the original Alma-MGMT VM, between jobs. Default: plan.
plan / verify run only isolated controller assertions and local syntax checks.
apply replaces two known playbooks after verification. rollback undoes 3.4.
The machine identity is enrolled from the local VM during installation.
These guards prevent accidental use on another controller. They cannot
distinguish an exact clone or constrain an administrator with edit access.
"""
import argparse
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

BASE = Path('/home/izaman/homelab')
ROOT = BASE / 'ansible'
PLAYS = ROOT / 'playbooks'
SAVE = BASE / 'ansible-originals' / 'phase3-management'
UPDATE = 'update-management.yml'
REBOOT = 'reboot-management.yml'
OLD = {UPDATE:'19fb119facc65c74073c09a57abd152ec31e6cb8fa6abc925b4e7b3e2cdc2f78',
       REBOOT:'5c8874be7832a0c0405c587772f95ce7dd04d126ef6ee9e216906a246eb2b377'}
HOST = 'alma-mgmt'
USER = 'izaman'
OS_ID = 'almalinux'
IP = '192.168.1.252'
ID_FILE = Path('/etc/machine-id')
IP_BIN = '/usr/sbin/ip'
OS_CMD = '/usr/bin/python3 -I -B -c "import platform; print(platform.freedesktop_os_release().get(\'ID\'))"'

def require(condition, msg):
    if not condition:
        raise ValueError(msg)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def directory(p, private=False):
    st = p.lstat()
    require(p.resolve() == p and stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid()
            and not st.st_mode & (0o077 if private else 0o022), 'Review directory: '+str(p))

def read(p):
    st = p.lstat()
    require(p.resolve()==p and stat.S_ISREG(st.st_mode) and st.st_nlink==1
            and st.st_uid==os.getuid() and not st.st_mode & 0o7022 and 0 < st.st_size < 500000,
            'Check file type, owner and mode: '+str(p))
    return p.read_bytes()

def local_identity():
    require(os.getuid()==os.geteuid()!=0 and pwd.getpwuid(os.getuid()).pw_name==USER,
            'Run without sudo as '+USER)
    require(socket.gethostname().split('.')[0]==HOST,'Wrong controller hostname.')
    import shlex
    distro = subprocess.check_output(shlex.split(OS_CMD),timeout=10,text=True).strip()
    require(distro == OS_ID, 'Wrong controller distribution.')
    interfaces = json.loads(subprocess.check_output([IP_BIN,'-j','-4','addr','show','up'],timeout=10))
    require(any(addr.get('local')==IP for link in interfaces for addr in link.get('addr_info',[])),
            'Expected controller IPv4 address missing. Check this VM before enrolling.')
    machine = ID_FILE.read_bytes().strip()
    require(re.fullmatch(b'[a-f0-9]{32}',machine) and machine!=b'0'*32,'Invalid local machine ID.')
    print('Controller OK. Account, hostname, OS, IPv4 and machine ID format checked.', flush=True)
    return sha(b'ansible-alma-mgmt-v1:'+machine)

def guard(pin):
    rules = [
        "groups.get('management_vm', []) == ['management']",
        "ansible_play_hosts_all == ['management']",
        "inventory_hostname == 'management'",
        "ansible_connection == 'local'",
        "ansible_user | default('') == "+repr(USER),
        "inventory_file | realpath == "+repr(str(ROOT/'inventory.ini')),
        "lookup('ansible.builtin.pipe', '/usr/bin/id -un') == "+repr(USER),
        "lookup('ansible.builtin.pipe', '/usr/bin/hostname -s') == "+repr(HOST),
        "lookup('ansible.builtin.pipe', "+repr(OS_CMD)+") == "+repr(OS_ID),
        "('inet "+IP+"/') in lookup('ansible.builtin.pipe', '"+IP_BIN+" -o -4 addr show up')",
        "(('ansible-alma-mgmt-v1:' ~ (lookup('ansible.builtin.file', '"+str(ID_FILE)+"') | trim)) | hash('sha256')) == "+repr(pin),
    ]
    return """    - name: Require the enrolled Alma-MGMT controller before local operations
      tags: [always]
      become: false
      ansible.builtin.assert:
        that:
"""+''.join('          - '+json.dumps(r)+'\n' for r in rules)+"""        quiet: true
        fail_msg: "Alma-MGMT identity mismatch. Stopping before local operations."
        success_msg: "Alma-MGMT verified"
      register: alma_identity_result

"""

# Tasks are also conditional so skipping the guard cannot cause a package
# change or shutdown. The shutdown task independently requires confirmation.
GATE = "      when: (alma_identity_result | default({})).get('msg', '') == 'Alma-MGMT verified'"

def generate(old, pin):
    g=guard(pin)
    up=old[UPDATE].decode().replace('gather_facts: true','gather_facts: false')
    up=up.replace('  tasks:\n','  pre_tasks:\n'+g+"""    - name: Gather facts only after checking the controller
      ansible.builtin.setup:
"""+GATE+'\n\n  tasks:\n')
    up=up.replace('      ansible.builtin.dnf:', GATE+'\n      ansible.builtin.dnf:')
    up=up.replace('      ansible.builtin.command:',GATE+'\n      ansible.builtin.command:')
    rb=old[REBOOT].decode().replace('  pre_tasks:\n','  pre_tasks:\n'+g)
    rb=rb.replace('      ansible.builtin.command:',GATE+" and (confirm_management_reboot | bool) and not ansible_check_mode\n      ansible.builtin.command:")
    rb=rb.replace('    - name: Show reboot message\n','    - name: Show reboot message\n'+GATE+' and not ansible_check_mode\n')
    require(up.count(GATE)==4 and rb.count(GATE)==2 and g in up and g in rb,'Template mismatch.')
    return {UPDATE:up.encode(), REBOOT:rb.encode()}

def read_pair(folder):
    return {n:read(folder/n) for n in OLD}

def original(folder):
    data=read_pair(folder)
    require(all(sha(data[n])==OLD[n] for n in OLD),'Original playbook digest mismatch.')
    return data

def verify(candidate,pin):
    # These test plays contain assertions only. Real playbooks are parsed
    # with --syntax-check only. No --check on shutdown or DNF tasks.
    inv=ROOT/'inventory.ini'
    for f in (inv,ROOT/'ansible.cfg'):
        read(f)
    exe=shutil.which('ansible-playbook')
    require(exe,'ansible-playbook is not on PATH.')
    with tempfile.TemporaryDirectory(prefix='mgmt34-') as td:
        d=Path(td)
        cfg=d/'ansible.cfg'
        cfg.write_text('[defaults]\nretry_files_enabled = False\n')
        env={k:v for k,v in os.environ.items() if not k.startswith('ANSIBLE_')}
        env.update(ANSIBLE_CONFIG=str(cfg),ANSIBLE_NOCOLOR='1',ANSIBLE_DEBUG='False',
                   ANSIBLE_LOCAL_TEMP=str(d/'local'),ANSIBLE_STDOUT_CALLBACK='default')
        def run(args):
            return subprocess.run([exe,'-i',str(inv)]+args,env=env,cwd=d,
                   capture_output=True,timeout=100,text=True)
        for n,body in candidate.items():
            require(guard(pin).encode() in body,'Guard missing in '+n)
            (d/n).write_bytes(body)
            require(run(['--syntax-check',n]).returncode==0, 'Syntax check failed: '+n)
        print('Syntax OK for update-management.yml and reboot-management.yml.',flush=True)
        header='- hosts: management_vm\n  gather_facts: false\n  become: false\n  tasks:\n'
        for label,testpin,extras in [
              ('enrolled controller',pin,[]),
              ('wrong machine ID','0'*64,[]),
              ('non-local connection',pin,['-e','ansible_connection=ssh'])]:
            path=d/'assert-only.yml'
            path.write_text(header+guard(testpin))
            result=run(['--check',str(path)]+extras)
            if not extras and testpin==pin:
                ok=result.returncode==0 and re.search(r'(?m)^management\s+:\s+ok=1\s+changed=0',result.stdout)
                require(ok,'Inventory or controller assertion failed. Check the management alias, local connection and controller values.')
                print('PASS: expected inventory and controller accepted.',flush=True)
            else:
                require(result.returncode!=0 and 'Alma-MGMT identity mismatch' in result.stdout,
                        'Negative test inconclusive: '+label)
                print('PASS: rejected '+label+'.',flush=True)

def backup(old):
    for folder in (SAVE.parent,SAVE):
        folder.mkdir(mode=0o700,exist_ok=True)
        directory(folder,True)
    for n,body in old.items():
        p=SAVE/n
        if not os.path.lexists(p):
            with p.open('xb') as f:
                f.write(body)
                f.flush()
                os.fsync(f.fileno())
        require(not p.lstat().st_mode & 0o077,'Backup mode too broad.')
    require(original(SAVE)==old,'Backup verification failed.')

def swap(n,before,after):
    path=PLAYS/n
    fd,tmp=tempfile.mkstemp(dir=PLAYS,prefix='.mgmt34-')
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(after)
            f.flush()
            gid=path.stat().st_gid
            if gid!=os.fstat(fd).st_gid:
                os.fchown(fd,-1,gid)
            shutil.copystat(path,tmp,follow_symlinks=False)
            os.utime(tmp,None)
            if 'security.selinux' in os.listxattr(path):
                require(os.getxattr(path,'security.selinux')==os.getxattr(tmp,'security.selinux'),
                        'SELinux label mismatch.')
            os.fsync(fd)
        require(read(Path(tmp))==after and read(path)==before,'Staging mismatch or concurrent edit.')
        os.replace(tmp,path)
    finally:
        Path(tmp).unlink(missing_ok=True)

def install(before,after):
    done=[]
    try:
        for name in OLD:
            if before[name]!=after[name]:
                swap(name,before[name],after[name])
                done.append(name)
        require(read_pair(PLAYS)==after,'Installed file mismatch.')
    except BaseException:
        for name in reversed(done):
            swap(name,after[name],before[name])
        raise

def operate(mode,pin):
    current=read_pair(PLAYS)
    if all(sha(current[n])==OLD[n] for n in OLD):
        old=current
    else:
        directory(SAVE.parent,True)
        directory(SAVE,True)
        old=original(SAVE)
    new=generate(old,pin)
    require(all(current[n] in (old[n],new[n]) for n in OLD),'Unknown edits or machine identity changed. No files overwritten.')
    if mode=='rollback':
        install(current,old)
        print('Original management playbooks verified.')
        return
    if mode=='verify':
        require(current==new,'Guarded files are not installed.')
    verify(new,pin)
    if mode=='apply':
        backup(old)
        install(current,new)
        print('Guarded management playbooks verified. Private originals:', SAVE)
    else:
        print(mode.upper()+' OK. No project files changed.')
    print('No package, reboot or maintenance tasks run. No managed host contacted.')

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=['plan','apply','verify','rollback'],nargs='?',default='plan')
    mode=parser.parse_args().mode
    os.umask(0o077)
    pin=local_identity()
    for p in (BASE,ROOT,PLAYS):
        directory(p)
    fd=os.open(ROOT,os.O_RDONLY|os.O_DIRECTORY)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        operate(mode,pin)
    finally:
        os.close(fd)

if __name__=='__main__':
    try:
        main()
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        sys.exit('Stopped. '+str(exc))
