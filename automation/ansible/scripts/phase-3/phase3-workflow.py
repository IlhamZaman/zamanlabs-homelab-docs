#!/usr/bin/env python3
"""Ansible Configuration Revamp 3.5 | Align the project's update order.

Use as izaman on Alma-MGMT between jobs. No sudo.
plan (default): compare the two entry points, syntax-check and list targets.
apply: sync project maintenance.sh with the pinned deployment and derive
       update-all.yml from its platform calls. Make private originals first.
verify: require exact parity between the project, deployment and imports.
rollback: restore the two project originals if no unrelated edits intervene.

The verified installed launcher is the baseline for this migration. The
project shell script is its source copy for future reviewed deployments.
This tool never changes /usr/bin/maintenance or Harry's collector. It
doesn't run maintenance. It takes a helper lock, not a scheduled-job lock.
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

BASE = Path('/home/izaman/homelab')
ROOT = BASE/'ansible'
DEPLOYED = Path('/usr/bin/maintenance')
SAVE = BASE/'ansible-originals'/'phase3-workflow'
PIN = 'd5c195a6ab849a972b0eef92055fd04ce8e796c3794df4a45a3d94663949714a'
SCRIPT = 'scripts/maintenance.sh'
ALL = 'playbooks/update-all.yml'
OLD = {SCRIPT: 'a69566b631c4b493440a1aa72078068f49a85adade28c600dcfbd3c943bf9e5e',
       ALL: '14c07ff00d034e8929627d6eff680829e19e0680c6daef474d7f6cf33d7468af'}
PATH_LINE = b'export PATH="/home/izaman/.local/bin:$PATH"\n'

def require(ok, reason):
    if not ok:
        raise ValueError(reason)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def directory(path,private=False):
    st = path.lstat()
    require(path.resolve()==path and stat.S_ISDIR(st.st_mode) and st.st_uid==os.getuid()
            and not st.st_mode & (0o077 if private else 0o022),'Review directory '+str(path))

def read(path):
    st = path.lstat()
    require(path.resolve()==path and stat.S_ISREG(st.st_mode) and st.st_nlink==1 and
            st.st_uid==os.getuid() and not st.st_mode & 0o7022 and 0<st.st_size<500000,
            'Review permissions, owner or links for '+str(path))
    return path.read_bytes()

def launcher():
    st=DEPLOYED.lstat()
    require(DEPLOYED.resolve()==DEPLOYED and stat.S_ISREG(st.st_mode)
            and st.st_uid==st.st_gid==0 and stat.S_IMODE(st.st_mode)==0o755
            and st.st_size==1168,'Unexpected installed launcher metadata.')
    body=DEPLOYED.read_bytes()
    require(sha(body)==PIN,'Installed launcher changed. Review with Harry before continuing.')
    return body

def derive(body):
    require(body.count(PATH_LINE)==1 and sha(body.replace(PATH_LINE,b''))==OLD[SCRIPT],
            'The launcher differs by more than the known PATH setting.')
    calls=re.findall(r'^ansible-playbook playbooks/(update-[a-z]+\.yml)(?=\s|$)',body.decode(),re.M)
    require(len(calls)==len(set(calls))==6 and 'update-all.yml' not in calls
            and calls[-1]=='update-truenas.yml','Unexpected update sequence.')
    header=('---\n# Generated from scripts/maintenance.sh (Phase 3.5). Keep the import order in sync.\n'
            '# Updates only. The full maintenance launcher handles checks and backup.\n'
            '# TrueNAS apply and reboot overrides belong to full maintenance only.\n')
    imports=header+''.join('- import_playbook: '+p+'\n' for p in calls)
    return {SCRIPT:body,ALL:imports.encode()},calls

def check(new,calls):
    subprocess.run(['/bin/bash','-n'],input=new[SCRIPT],env={'PATH':'/usr/bin:/bin'},check=True,timeout=10)
    exe=shutil.which('ansible-playbook')
    require(exe,'ansible-playbook missing from PATH.')
    inventory=ROOT/'inventory.ini'
    read(inventory)
    print('Order: '+' -> '.join(p[7:-4] for p in calls),flush=True)
    with tempfile.TemporaryDirectory(prefix='workflow35-') as d:
        tmp=Path(d)
        (tmp/'ansible.cfg').write_text('[defaults]\nretry_files_enabled=False\n')
        (tmp/'update-all.yml').write_bytes(new[ALL])
        for name in calls:
            (tmp/name).write_bytes(read(ROOT/'playbooks'/name))
        env={k:v for k,v in os.environ.items() if not k.startswith('ANSIBLE_')}
        env.update(ANSIBLE_CONFIG=str(tmp/'ansible.cfg'),ANSIBLE_NOCOLOR='1',
                   ANSIBLE_LOCAL_TEMP=str(tmp/'local'),ANSIBLE_DEBUG='False')
        for option in ('--syntax-check','--list-hosts'):
            result=subprocess.run([exe,'-i',str(inventory),option,'update-all.yml'],
                    cwd=tmp,env=env,capture_output=True,text=True,timeout=120)
            require(result.returncode==0,'Check failed: '+option)
        groups=[int(n) for n in re.findall(r'^\s*hosts \((\d+)\):\s*$',result.stdout,re.M)]
        require(len(groups)==6 and all(groups),'Missing update targets or unrecognized list-hosts format.')
        require(groups[-2:]==[1,1],'Management and TrueNAS each require exactly one target.')
        print('Syntax OK. Target counts in order: '+' / '.join(map(str,groups)))
    print('No playbook tasks executed. No hosts contacted.')

def saved(current,create):
    for folder in (SAVE.parent,SAVE):
        if create:
            folder.mkdir(mode=0o700,exist_ok=True)
        directory(folder,True)
    originals={}
    for n,expected in OLD.items():
        path=SAVE/Path(n).name
        if create and not os.path.lexists(path):
            require(sha(current[n])==expected,'Missing clean original for '+n)
            with path.open('xb') as f:
                f.write(current[n])
                f.flush()
                os.fsync(f.fileno())
        originals[n]=read(path)
        require(sha(originals[n])==expected and not path.stat().st_mode & 0o077,
                'Review private original for '+n)
    return originals

def swap(n,old,new):
    path=ROOT/n
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix='.workflow35-')
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(new)
            f.flush()
            gid=path.stat().st_gid
            if os.fstat(fd).st_gid!=gid:
                os.fchown(fd,-1,gid)
            shutil.copystat(path,tmp,follow_symlinks=False)
            os.utime(tmp,None)
            if 'security.selinux' in os.listxattr(path):
                require(os.getxattr(path,'security.selinux')==os.getxattr(tmp,'security.selinux'),
                        'SELinux label mismatch on '+n)
            os.fsync(fd)
        require(read(Path(tmp))==new and read(path)==old,'Concurrent edit or staging failure: '+n)
        os.replace(tmp,path)
    finally:
        Path(tmp).unlink(missing_ok=True)

def install(current,target):
    done=[]
    try:
        for n in OLD:
            if current[n]!=target[n]:
                swap(n,current[n],target[n])
                done.append(n)
        require(all(read(ROOT/n)==target[n] for n in OLD),'Readback failed.')
        launcher()
    except BaseException:
        for n in reversed(done):
            swap(n,target[n],current[n])
        raise

def run(mode):
    for folder in (ROOT/'scripts', ROOT/'playbooks'):
        directory(folder)
    new,calls=derive(launcher())
    current={n:read(ROOT/n) for n in OLD}
    require(os.access(ROOT/SCRIPT,os.X_OK),'Project launcher is not executable.')
    for n in OLD:
        require(sha(current[n])==OLD[n] or current[n]==new[n],'Unrecognized changes in '+n)
        print(n, 'aligned' if current[n]==new[n] else 'original')
    print('Installed launcher matches the reviewed SHA-256 and mode. It will stay unchanged.')
    if mode=='rollback':
        if current!=new and all(sha(current[n])==OLD[n] for n in OLD):
            print('Both originals already in place.')
            return
        install(current,saved(current,False))
        print('Restored both original project files.')
        return
    if mode=='verify':
        require(current==new,'Project files are not yet aligned.')
    check(new,calls)
    if mode=='apply':
        saved(current,True)
        install(current,new)
        print('Project files aligned. Private originals:',SAVE)
    else:
        print(mode.upper()+' OK. No project files changed.')

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('mode',nargs='?',default='plan',choices=['plan','apply','verify','rollback'])
    mode=ap.parse_args().mode
    require(os.getuid()==os.geteuid()!=0 and pwd.getpwuid(os.getuid()).pw_name=='izaman'
            and socket.gethostname().split('.')[0]=='alma-mgmt','Run as izaman on Alma-MGMT without sudo.')
    os.umask(0o077)
    directory(BASE)
    directory(ROOT)
    fd=os.open(ROOT,os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX | fcntl.LOCK_NB)
        run(mode)
    finally:
        os.close(fd)

if __name__=='__main__':
    try:
        main()
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        sys.exit('Stopped. '+str(exc))
