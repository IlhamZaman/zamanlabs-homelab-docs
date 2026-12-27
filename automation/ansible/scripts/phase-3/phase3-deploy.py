#!/usr/bin/env python3
"""Ansible Configuration Revamp 3.6, Alma-MGMT deployment.

Run as izaman between jobs, outside the weekly launch window. Never run this
script with sudo. Only the root-owned launcher swap needs sudo. No scheduler,
collector, claims, SSH, Restic, maintenance or playbook tasks are invoked.

plan       Validate privately staged sources and exact inventory (default).
apply      Repeat checks, save rollback copies, then install. Verify readback.
verify     Check actual installation and run isolated syntax/list-host checks.
rollback   Restore both originals and remove only the exact added gate files.
           Also usable after interruption. Coordinate collector pins separately.

Do not start Harry or maintenance during the change. After apply AND verify,
review and update the collector size and digest before using either collector
path. On rollback use the original pins. Never bypass the collector check.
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
ROOT = BASE / 'ansible'
LIVE = Path('/usr/bin/maintenance')
SCRIPT = ROOT / 'scripts/maintenance.sh'
PLAYS = ROOT / 'playbooks'
ORIG = BASE / 'ansible-originals'
REVIEW = ORIG / 'phase3-safeguards-review'
SAVE = ORIG / 'phase3-safeguards'
BACKUPS = BASE / 'ansible-backups'
OLD = 'd5c195a6ab849a972b0eef92055fd04ce8e796c3794df4a45a3d94663949714a'
NEW = '4a5205b069bd7a424167298b435fc07d30533d7771d6eff3795edb3b1edd3aa6'
GATES = {
    'maintenance-linux.yml': '8da83cbdba3e26f612458efda6c75655d02dbd9e9c6052afd38b9c8951c4b68b',
    'maintenance-nas.yml': '0229121f8f5db0604d636dc5252b4a01e9a97323e9e53afd065c716a9640d1ab',
    'maintenance-backup.yml': 'ffbf7ada59c1db84d8e5d3e631c299cae21cec4152ffb7224a8f2e4b76c971a6',
}
PINS = {
    'health-check.yml': 'b6d267eff9a7bf10e224298d535b55cf0439b8537411bfbfe04551498de88ee3',
    'truenas-health-check.yml': '6d03add0d4fbd6e77a68afaed0d6d53cab481d5f9f8b1c38de46b57a6cd388a4',
    'backup-configs.yml': '1d7dc6fb821301cbc994d840d8a86aa493feb3b5038e8db7c143a52d9658e1ca',
    'update-truenas.yml': '6068d5112ff65afe3483ac014508b990c65282d0bacf3a45722afa6440c5c631',
}
LINUX = sorted('''cloudflare-gateway hermes-agent immich jellyfin jellyfin-k3s
jellyfin-k3s-ctrl-plane kuma-homepage management minecraft minecraft2
monitoring-lxc proxmox rocky-gitea technitium'''.split())
STEPS = [('linux',None,None),('nas',None,None),('backup',None,None)]
SUDO = '/usr/bin/sudo'

def require(ok, msg):
    if not ok:
        raise ValueError(msg)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def exists(p):
    return os.path.lexists(p)

def directory(p, private=False):
    s=p.lstat()
    require(p.resolve()==p and stat.S_ISDIR(s.st_mode) and s.st_uid==os.getuid()
            and not s.st_mode & 0o022 and (not private or stat.S_IMODE(s.st_mode)==0o700),
            'Review directory: '+str(p))

def read(p, digest=None, mode=None, system=False):
    s=p.lstat()
    require(p.resolve()==p and stat.S_ISREG(s.st_mode) and s.st_nlink==1
            and 0<s.st_size<500000 and not s.st_mode & 0o7022
            and (s.st_uid==s.st_gid==0 if system else s.st_uid==os.getuid())
            and (mode is None or stat.S_IMODE(s.st_mode)==mode),
            'Unexpected file owner, mode, size or link: '+str(p))
    b=p.read_bytes()
    require(digest is None or sha(b)==digest,'Unexpected contents: '+str(p))
    return b

def launcher(p=None):
    if p is None:
        p=LIVE
    data=read(p,mode=0o755,system=True)
    require((len(data),sha(data)) in ((1168,OLD),(2624,NEW)), 'Unrecognized installed launcher.')
    return data

def project():
    b=read(SCRIPT)
    require(sha(b) in (OLD,NEW) and os.access(SCRIPT,os.X_OK),'Review project launcher.')
    return b

def originals():
    directory(SAVE,True)
    a=read(SAVE/'maintenance',OLD,0o600)
    b=read(SAVE/'maintenance.sh',OLD,0o600)
    require(a==b,'Originals disagree.')
    return a

def sync_dir(p):
    fd=os.open(p,os.O_RDONLY|os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)

def create(p,data):
    with p.open('xb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    require(read(p,mode=0o600)==data,'Readback failed: '+str(p))

def save():
    if not exists(SAVE):
        with tempfile.TemporaryDirectory(dir=ORIG,prefix='.save36-') as tmp:
            d=Path(tmp)/'originals'
            d.mkdir(mode=0o700)
            create(d/'maintenance',launcher())
            create(d/'maintenance.sh',project())
            require(sha(read(d/'maintenance'))==sha(read(d/'maintenance.sh'))==OLD,
                    'Cannot save modified launchers.')
            sync_dir(d)
            require(not exists(SAVE),'Existing backup appeared.')
            d.rename(SAVE)
            sync_dir(ORIG)
    return originals()

def dependencies():
    return ({n:read(PLAYS/n,pin) for n,pin in PINS.items()}, read(ROOT/'inventory.ini'))

def gates():
    return {n:read(PLAYS/n,h,0o600) for n,h in GATES.items() if exists(PLAYS/n)}

def staged():
    directory(REVIEW,True)
    expected={**GATES,'maintenance.sh':NEW}
    require({p.name for p in REVIEW.iterdir()}==set(expected),'Review directory contents changed.')
    return {n:read(REVIEW/n,h,0o600) for n,h in expected.items()}

def deployed():
    originals()
    require(sha(launcher())==NEW and project()==launcher(),'Launcher verification failed.')
    g=gates()
    require(set(g)==set(GATES),'Missing installed gate.')
    return {**g,'maintenance.sh':project()}

def idle():
    require(not exists(BACKUPS/'.backup-active'),'Backup lock present. Inspect before proceeding.')
    # Supplement the directory lock for the previous version, which does not
    # participate. This is only a best-effort process check on this controller.
    for p in Path('/proc').iterdir():
        if not p.name.isdigit() or int(p.name)==os.getpid():
            continue
        try:
            if p.stat().st_uid!=os.getuid():
                continue
            parts=(p/'cmdline').read_bytes().split(b'\0')[:5]
        except (FileNotFoundError, ProcessLookupError):
            continue
        if any(os.path.basename(x) in (b'maintenance',b'maintenance.sh',b'ansible-playbook',b'ansible')
               for x in parts):
            raise ValueError('Ansible or maintenance appears active. Wait for it to finish.')

def label(p):
    return os.getxattr(p,'security.selinux') if 'security.selinux' in os.listxattr(p) else None

def replace_project(before,after):
    require(project()==before,'Concurrent project edit.')
    st=SCRIPT.lstat()
    fd,name=tempfile.mkstemp(dir=SCRIPT.parent,prefix='.swap36-')
    tmp=Path(name)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(after)
            f.flush()
            if st.st_gid!=os.fstat(fd).st_gid:
                os.fchown(fd,-1,st.st_gid)
            shutil.copystat(SCRIPT,tmp,follow_symlinks=False)
            os.utime(tmp,None)
            os.fsync(fd)
        require(read(tmp,mode=stat.S_IMODE(st.st_mode))==after and
                label(tmp)==label(SCRIPT) and project()==before,'Project staging check failed.')
        os.replace(tmp,SCRIPT)
        sync_dir(SCRIPT.parent)
    finally:
        tmp.unlink(missing_ok=True)

def root_tool(name,*args,data=b''):
    # Pass the reviewed bytes over stdin. No elevated interpreter, user file
    # argument, shell expansion, executable lookup or dynamic command string.
    require(name in ('mktemp','tee','chmod','chcon','mv','rm'),'Unexpected tool.')
    cmd=[SUDO,'-n','/usr/bin/'+name,*map(str,args)]
    return subprocess.run(cmd,input=data,stdout=subprocess.PIPE,check=True,
                          cwd='/',timeout=30).stdout

def swap_system(before,after):
    require(launcher()==before and {sha(before),sha(after)}=={OLD,NEW},'Unexpected system transition.')
    context=label(LIVE)
    tmp=Path(root_tool('mktemp',str(LIVE.parent/'.maintenance36-XXXXXXXXXX')).decode().strip())
    require(tmp.parent==LIVE.parent and re.fullmatch(r'[.]maintenance36-[a-zA-Z0-9]{10}',tmp.name),
            'Unexpected root staging path.')
    try:
        st=tmp.lstat()
        require(stat.S_ISREG(st.st_mode) and st.st_uid==st.st_gid==0
                and st.st_nlink==1 and stat.S_IMODE(st.st_mode)==0o600,
                'Review root temporary file metadata.')
        require(root_tool('tee','--',tmp,data=after)==after,'System staging write failed.')
        root_tool('chmod','0755','--',tmp)
        if context and label(tmp)!=context:
            root_tool('chcon','--reference='+str(LIVE),'--',tmp)
        require(launcher(tmp)==after and context==label(tmp) and launcher()==before,
                'System readback, label or concurrency check failed.')
        idle()
        root_tool('mv','-fT','--',tmp,LIVE)
        require(launcher()==after and label(LIVE)==context,'Verify installed launcher and SELinux label.')
    finally:
        if exists(tmp):
            root_tool('rm','-f','--',tmp)

def restore():
    original=originals()
    current=launcher()
    local=project()
    added=gates()  # Reject edits before touching either launcher.
    if current!=original:
        swap_system(current,original)
    if local!=original:
        replace_project(local,original)
    require(launcher()==project()==original,'Check rollback launchers.')
    for n,b in added.items():
        p=PLAYS/n
        require(read(p,mode=0o600)==b,'Concurrent gate edit.')
        p.unlink()
    sync_dir(PLAYS)
    require(not gates(),'Rollback incomplete.')
    print('ROLLED BACK. Launcher bytes 1168, SHA256',OLD)
    print('Use the original collector pins. No collector changes made.')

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

def authorize():
    subprocess.run([SUDO,'-v'],check=True,cwd='/')

def run(action):
    idle()
    if action=='rollback':
        originals()
        if sha(launcher())==NEW:
            authorize()
        idle()
        restore()
        return
    installed=sha(launcher())==NEW
    if action=='verify' or installed:
        out=deployed()
    else:
        require(sha(project())==OLD and not gates(),'Partial installation. Check state and use rollback.')
        if exists(SAVE):
            originals()
        out=staged()
    inputs=dependencies()
    checks(inputs[0],out,inputs[1])
    require(dependencies()==inputs,'Inventory or dependency changed during validation.')
    if installed:
        require(deployed()==out,'Deployment changed during verification.')
    elif action=='plan':
        print('PLAN OK. Original launchers active. No project changes.')
        return
    else:
        print('Ready to install three gate playbooks and replace both launchers.',flush=True)
        authorize()
        idle()
        require(launcher()==project() and sha(launcher())==OLD and staged()==out and not gates()
                and dependencies()==inputs,'Concurrent edit. No deployment.')
        old=save()
        print('Verified private originals:',SAVE,flush=True)
        try:
            for n in GATES:
                create(PLAYS/n,out[n])
            sync_dir(PLAYS)
            replace_project(old,out['maintenance.sh'])
            require(gates()=={n:out[n] for n in GATES} and project()==out['maintenance.sh']
                    and dependencies()==inputs,'Project readback failed.')
            swap_system(old,out['maintenance.sh'])
            require(deployed()==out,'Final verification failed.')
        except BaseException:
            print('Installation interrupted. Checking for safe rollback.',file=sys.stderr)
            try:
                restore()
            except BaseException as exc:
                sys.exit('STOP: rollback needs review. Keep maintenance idle. '+str(exc))
            raise
    print(action.upper()+' OK. Both launchers and all three gates verified.')
    print('Installed: root:root 0755, 2624 bytes, SHA256',NEW)
    print('Collector unchanged. Coordinate its two pins before the next run.')

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['plan','apply','verify','rollback'],nargs='?',default='plan')
    args=parser.parse_args()
    os.umask(0o077)
    require(os.getuid()==os.geteuid()!=0 and pwd.getpwuid(os.getuid()).pw_name=='izaman'
            and socket.gethostname().split('.')[0]=='alma-mgmt','Use izaman on Alma-MGMT without sudo.')
    for p in (BASE,ROOT,PLAYS,SCRIPT.parent,ORIG,BACKUPS):
        directory(p,p in (ORIG,BACKUPS))
    fd=os.open(ROOT,os.O_RDONLY|os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('Project lock busy. Wait for maintenance or another helper to finish.')
        run(args.action)
    finally:
        os.close(fd)
    print('No maintenance or playbook tasks executed. No managed hosts contacted.')

if __name__=='__main__':
    try:
        main()
    except (OSError,ValueError,subprocess.SubprocessError) as e:
        sys.exit('STOP: '+str(e))
