#!/usr/bin/env python3
"""Ansible Configuration Revamp 4.4.2, for izaman on Alma-MGMT.
plan runs offline in a temporary directory. apply, verify and rollback are explicit.
Keep ~/phase4-rolling-fix.py intact. apply adds a separate local rehearsal helper.
Use between jobs. The maintenance lock covers the launcher, not arbitrary ad hoc calls.
Replacement is atomic per file. After interruption keep maintenance paused and run
plan followed by apply or rollback. Original files and backups are never discarded.
"""
import argparse
import fcntl
from contextlib import contextmanager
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

BASE=Path('/home/izaman/homelab')
ROOT=BASE/'ansible'
SAVE=BASE/'ansible-originals'
LIVE=Path('/usr/bin/maintenance')

import ast

EXPECTED = {'inventory.ini': '2dbf598c2f948d56cce3c953e381f73f44a97121dffe22dc0859e7ddb3682378',
 'playbooks/backup-configs.yml': '1d7dc6fb821301cbc994d840d8a86aa493feb3b5038e8db7c143a52d9658e1ca',
 'playbooks/check-services.yml': '71bcc5cf632175f4dd609e9f610f726e445f71c7c85bd4702457da2bce43977b',
 'playbooks/health-check.yml': 'b6d267eff9a7bf10e224298d535b55cf0439b8537411bfbfe04551498de88ee3',
 'playbooks/install-ohmyzsh.yml': '7994a1de3137ee8b0eb6482069e7d548f4119f8d8ab3cedc5e4be08c4d7dfeac',
 'playbooks/maintenance-backup.yml': 'ffbf7ada59c1db84d8e5d3e631c299cae21cec4152ffb7224a8f2e4b76c971a6',
 'playbooks/maintenance-linux.yml': '8da83cbdba3e26f612458efda6c75655d02dbd9e9c6052afd38b9c8951c4b68b',
 'playbooks/maintenance-nas.yml': '0229121f8f5db0604d636dc5252b4a01e9a97323e9e53afd065c716a9640d1ab',
 'playbooks/reboot-hermes.yml': 'bc7fe69cba8069518319727aa5664fc4cfddaac0db41f1d4bf0c89a09206732f',
 'playbooks/reboot-management.yml': '4e2c5845299122194c7e939556c0193917578110dc4db0ff4f98b9317eac9724',
 'playbooks/reboot-proxmox.yml': '942e85523a26624f25baa5fde16eb603ecb6fab50611f44b18118fe4ad99b15f',
 'playbooks/reboot-report.yml': '6bdfe849b4f3f9e970e57565d26b6d217a0ab08851c374703db975be90ef875d',
 'playbooks/reboot-truenas.yml': '07b6a389bac769a5624efc40c4d1caae9bc7e1df08e200a1bc971ce13a98064c',
 'playbooks/reboot-vms.yml': 'a08590e5cd286f081a5436572839ac6f2bc8a30f2ffdc24db748f77e5092cb03',
 'playbooks/tasks/check-docker-application.yml': '2d2a435f9ff82f581683e7732fbc4c2b177c9177ecf620a65050bf3478f9bd05',
 'playbooks/truenas-health-check.yml': '6d03add0d4fbd6e77a68afaed0d6d53cab481d5f9f8b1c38de46b57a6cd388a4',
 'playbooks/update-all.yml': 'a093b2b945b4dea656a2b593931c19e9adee1b756c1cfdfc815d837bbd957b60',
 'playbooks/update-apt.yml': '353ebdb645eb0f5d92f23f2954c8c5b72b7418e71613ee2b72bfa35e0e534740',
 'playbooks/update-management.yml': 'ccf8b46700ea4b9c41820583f43cee05658c5bc6b241f72f5f810e6df55645c3',
 'playbooks/update-opensuse.yml': 'c8c66f3edca2ae58b24dee83d9a6bcc52833f924ab41e08612f95717b750d360',
 'playbooks/update-proxmox.yml': 'dc1fb176e6ca60ebbfe4a3115b53cd8d58c8e2895cd9f93fc19eafe758f19c33',
 'playbooks/update-redhat.yml': '9b530c4e8aeb34ec2e021ffad83af209b5421b5bb1a60169cff037eda1c54878',
 'playbooks/update-truenas.yml': '6068d5112ff65afe3483ac014508b990c65282d0bacf3a45722afa6440c5c631',
 'scripts/maintenance.sh': '4a5205b069bd7a424167298b435fc07d30533d7771d6eff3795edb3b1edd3aa6',
 'scripts/reboot-management.sh': '8220dbc0fa0c65293ff4edfdbb5114099125761b667714da462dacfb9adc9ed5',
 'scripts/reboot-pve.sh': 'bdfde9a5e7c9cbcccebde7ad5596c40f42f362c9c7216a0e42ff681f301f52c6',
 'scripts/reboot-truenas.sh': 'fa2f0efc59b61aa6e0473f9f4e8bdda237042fe3fdf6bbe531edb93ee154d9ab',
 'scripts/reboot-vms.sh': 'b5f487a8407b00961f0c27cde7b039cd8c817575fd5ea9288ffafb9d4ae2dbb8'}
GROUP = 'jellyfin_k3s_cluster'
NODES = ('jellyfin', 'jellyfin-k3s', 'jellyfin-k3s-ctrl-plane')

NEW = ('jellyfin-k3s-main','jellyfin-k3s-failover','jellyfin-k3s-control-plane')
RENAMES = dict(zip(NODES, NEW))
GATES = tuple('playbooks/maintenance-'+part+'.yml' for part in ('linux','nas','backup'))
BULK = ('playbooks/update-apt.yml','playbooks/reboot-vms.yml')
SERVICES = 'playbooks/check-services.yml'
SHELLS = 'playbooks/install-ohmyzsh.yml'
TARGETS = (*GATES, *BULK, SERVICES, SHELLS, 'inventory.ini')
BACKUP = SAVE/'phase4-names'
HELPER = BASE.parent/'phase4-rolling-fix.py'
NAMED = BASE.parent/'phase4-rolling-named.py'
def require(ok,reason):
    if not ok:
        raise ValueError(reason)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def local_pin():
    require(os.getuid()==os.geteuid()!=0 and pwd.getpwuid(os.getuid()).pw_name=='izaman'
            and socket.gethostname().split('.')[0]=='alma-mgmt','Run as izaman on Alma-MGMT without sudo.')
    machine=Path('/etc/machine-id').read_bytes().strip()
    require(re.fullmatch(b'[0-9a-f]{32}',machine) and machine!=b'0'*32,'Check local machine identity.')
    return sha(b'ansible-alma-mgmt-v1:'+machine).encode()

def read(p,private=False):
    s=p.lstat()
    require(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and p.resolve()==p and
            0<s.st_size<500000 and not s.st_mode & 0o7022,'Review file type or permissions: '+str(p))
    if p==LIVE:
        require(s.st_uid==s.st_gid==0 and stat.S_IMODE(s.st_mode)==0o755 and s.st_size==2624,
                'Installed launcher metadata mismatch.')
    else:
        require(s.st_uid==os.getuid(),'Check owner: '+str(p))
        if private:
            require(not s.st_mode & 0o077,'Check private mode: '+str(p))
        if p.suffix=='.sh' and p.parent==ROOT/'scripts':
            require(os.access(p,os.X_OK),'Missing execute permission: '+str(p))
    return p.read_bytes()

def check_dir(path, private=False):
    st = path.lstat()
    require(stat.S_ISDIR(st.st_mode) and path.resolve() == path and
            st.st_uid == os.getuid() and not st.st_mode & (0o077 if private else 0o022),
            'Check directory ownership, links or permissions at ' + str(path))


UPDATED = {'inventory.ini': '5c86202886f0b41d0f08624d84110e344f2f948f0952089b9d7761149e70af85',
 'playbooks/check-services.yml': '029c2bbd837783a2f549375d344f643e0f1f0a17acecbe9c749660f54fe2a41c',
 'playbooks/install-ohmyzsh.yml': '238b6462e7afa22fce17747e0c4739c838c1a42b869fe87c42e3ff4c112d499d',
 'playbooks/maintenance-backup.yml': '6a5ca60a5636ddebdbb0f49e1065d67df369d77367f7addeff58ae536f98c650',
 'playbooks/maintenance-linux.yml': '92803cfdc8cd3ee00705770cc5da8b10b1a6a2c5461706a609fd55874afe3e9a',
 'playbooks/maintenance-nas.yml': 'f4223b3f6fedfbd388d688e60b8979fbcbff7be481bbee4be135afbe6f1c740e',
 'playbooks/reboot-vms.yml': 'b1eb049b1e7665a4b73241658e8208b5e2aa13273c531e481ff72bd5cb594129',
 'playbooks/update-apt.yml': 'b0e1f4df8c8a97c8e2f2a2b97ec6492b212c28b0bf8f7d0ba44ee51d0b65f659'}
SOURCE_SHA = '1af46e661ab73ef25ecea81ff415f095e8df8d5f5d5f12edb66b96236412a90f'
NAMED_SHA = '0969b69ece41ed7200aa39da9701a342f72d7c9fad2a2f2dc2905d175a051318'

def convert(name, raw, forward):
    """Only edit fields referring to Ansible aliases. Keep accounts and K3s identifiers."""
    src,dst = (NODES,NEW) if forward else (NEW,NODES)
    body = raw.decode()
    def one(left,right):
        nonlocal body
        require(body.count(left)==1,'Unexpected field in '+name)
        body=body.replace(left,right)
    if name=='inventory.ini':
        for before,after,vm in zip(src,dst,(240,243,244)):
            tail=f' ansible_host=192.168.1.{vm} ansible_user=jellyfin\n'
            one('\n'+before+tail,'\n'+after+tail)
        def cluster(nodes):
            return '['+GROUP+']\n'+'\n'.join(nodes)+'\n'
        one(cluster(src),cluster(dst))
    elif name in GATES:
        def ordered(nodes):
            return ', '.join(map(repr,sorted(nodes)))
        one(ordered(src),ordered(dst))
    elif name in BULK:
        def exclusions(nodes):
            return ':!'+':!'.join((GROUP,*nodes))
        one(exclusions(src),exclusions(dst))
    elif name==SHELLS:
        for before,after in zip(src,dst):
            one('      '+before+':\n        - jellyfin\n','      '+after+':\n        - jellyfin\n')
    elif name==SERVICES:
        one('  hosts: '+src[2]+'\n','  hosts: '+dst[2]+'\n')
        def hosts(nodes):
            return '    jellyfin_k3s_inventory_hosts:\n'+''.join('      - '+x+'\n' for x in nodes)
        one(hosts(src),hosts(dst))
    else:
        raise ValueError('Unexpected file.')
    return body.encode()

def rewrite_helper(raw):
    text=raw.decode()
    for before,after in RENAMES.items():
        text=text.replace(repr(before),repr(after))
    text=text.replace('control = "jellyfin-k3s-ctrl-plane"', 'control = "'+NEW[2]+'"')
    for name in ('inventory.ini',*BULK,SERVICES):
        require(text.count(EXPECTED[name])==1,'Unexpected rehearsal hash entry.')
        text=text.replace(EXPECTED[name],UPDATED[name])
    text=text.replace('Phase 4.2 input','Phase 4.4.2 input').replace('Revamp 4.4.1.', 'Revamp 4.4.2.')
    compile(text,str(NAMED),'exec')
    return text.encode()

def extra_refs():
    # Do not print any contents from unreviewed project files.
    for base in ('playbooks','scripts','host_vars','group_vars','roles','files','templates'):
        p=ROOT/base
        if not os.path.lexists(p):
            continue
        check_dir(p)
        def stop(err):
            raise err
        for directory,dirs,files in os.walk(p,onerror=stop):
            here=Path(directory)
            for n in dirs+files:
                path=here/n
                rel=path.relative_to(ROOT).as_posix()
                require(not path.is_symlink(), 'Review linked path: '+rel)
                if rel in EXPECTED or '__pycache__' in path.parts:
                    continue
                require('jellyfin' not in n.lower(),'Review host-specific path: '+rel)
                if n in files and (path.suffix in ('.yml','.yaml','.sh','.j2','.py','.ini','.json','.cfg','')
                                   or base in ('host_vars','group_vars')):
                    st=path.lstat()
                    require(stat.S_ISREG(st.st_mode) and st.st_size<2000000, 'Review unscanned file: '+rel)
                    require(b'jellyfin' not in path.read_bytes().lower(),'Review additional Jellyfin reference: '+rel)

def audit():
    pin=local_pin()
    for p in (BASE.parent, BASE, ROOT, ROOT/'playbooks', ROOT/'scripts'):
        check_dir(p)
    check_dir(SAVE,True)
    data={}
    for name,expected in EXPECTED.items():
        path=ROOT/name
        body=read(path, name in GATES)
        data[name]=body
        if name in TARGETS:
            metadata(path)
            if sha(body)==UPDATED[name]:
                continue
        if name in ('playbooks/reboot-management.yml','playbooks/update-management.yml'):
            require(body.count(pin)==1,'Controller identity mismatch.')
            body=body.replace(pin,b'0'*64)
        require(sha(body)==expected,'Unreviewed file change: '+name)
    require(read(LIVE)==data['scripts/maintenance.sh'],'Launcher copies differ.')
    extra_refs()
    return data

def helper():
    src=read(HELPER)
    require(sha(src)==SOURCE_SHA,'Different phase4-rolling-fix.py. Keep your copy and review its checksum.')
    out=rewrite_helper(src)
    require(sha(out)==NAMED_SHA,'Unexpected new helper content.')
    if os.path.lexists(NAMED):
        require(read(NAMED,True)==out,'Existing named helper differs. Leave it in place for review.')
    return out

def syntax(data):
    ansible=shutil.which('ansible-playbook')
    require(ansible,'ansible-playbook missing from PATH.')
    env={'HOME':str(Path.home()),'PATH':os.environ['PATH'],'LANG':'C.UTF-8',
         'ANSIBLE_NOCOLOR':'1','ANSIBLE_DEBUG':'False','ANSIBLE_INVENTORY_ENABLED':'ini'}
    # All inventory and playbook checks are performed on copies. The real
    # ansible.cfg, plugins, roles, group_vars and host_vars are not loaded.
    with tempfile.TemporaryDirectory(prefix='aliases442-') as tmp:
        d=Path(tmp)
        (d/'ansible.cfg').write_text('[defaults]\nretry_files_enabled=False\n')
        env.update(HOME=tmp,ANSIBLE_CONFIG=str(d/'ansible.cfg'),ANSIBLE_LOCAL_TEMP=str(d/'tmp'))
        for n,b in data.items():
            if n.endswith('.sh'):
                res=subprocess.run(['/bin/bash','-n'],input=b,capture_output=True,env=env,cwd=d,timeout=10)
                require(res.returncode==0,'Shell syntax error: '+n)
            if n.endswith(('.yml','.ini')):
                path=d/n
                path.parent.mkdir(exist_ok=True,parents=True)
                path.write_bytes(b)
        books=['maintenance-linux','maintenance-nas','maintenance-backup','update-all',
               'check-services','reboot-report','reboot-management','reboot-proxmox',
               'reboot-truenas','reboot-vms','reboot-hermes','install-ohmyzsh']
        listing='---\n'+''.join('- import_playbook: playbooks/'+n+'.yml\n' for n in books)
        listing += '- hosts: ' + GROUP + '\n  gather_facts: false\n  tasks: []\n'
        (d/'validation.yml').write_text(listing)
        for flag in ('--syntax-check','--list-hosts'):
            r=subprocess.run([ansible,'-i','inventory.ini',flag,'validation.yml'],cwd=d,env=env,
                             capture_output=True,timeout=180,text=True)
            require(r.returncode==0,flag+' failed. Review local Ansible dependencies and inventory.')
        blocks=re.findall(r'^\s*hosts \((\d+)\):[ \t]*\n((?:[ \t]+[\w.-]+[ \t]*\n?)+)',r.stdout,re.M)
        require(all(int(n)==len(b.split()) for n,b in blocks),'Unexpected Ansible host list format.')
        return [sorted(b.split()) for n,b in blocks]

def compare(data, named):
    actual=syntax(data)
    local=['localhost']
    mgmt=['management']
    nas=['truenas']
    pve=['proxmox']
    rh=['kuma-homepage','rocky-gitea']
    suse=['technitium']
    apt='cloudflare-gateway hermes-agent immich jellyfin jellyfin-k3s jellyfin-k3s-ctrl-plane minecraft minecraft2 monitoring-lxc'.split()
    linux=sorted(pve+rh+suse+apt+mgmt)
    vm=sorted(rh+suse+[n for n in apt if n!='hermes-agent'])
    bulk = sorted(set(apt) - set(NODES))
    generic = sorted(set(vm) - set(NODES))
    expected={
        'Linux gate':[local,linux,local],
        'TrueNAS gate':[local,nas,local],
        'backup gate':[local,linux,local],
        'update order':[pve,rh,suse,bulk,mgmt,nas],
        'services':[pve,['cloudflare-gateway'],['hermes-agent','immich','kuma-homepage','rocky-gitea'],
                    ['monitoring-lxc'],['jellyfin-k3s-ctrl-plane'],suse,nas,mgmt],
        'reboot report':[pve,apt,rh,suse,nas,mgmt],
        'manual reboot playbooks':[mgmt,pve,nas,generic,['hermes-agent']],
        'Oh My Zsh':[linux],
        'cluster group':[sorted(NODES)]
    }
    names = RENAMES if named else {}
    expected_linux = sorted(names.get(n,n) for n in linux)
    for gate in GATES:
        prefix = "groups['linux_maintenance_targets'] | sort == "
        rows = [line.split(prefix)[1] for line in data[gate].decode().splitlines() if prefix in line]
        require(len(rows)==1 and ast.literal_eval(rows[0])==expected_linux, 'Unexpected target check in '+gate)
    cursor=0
    for label,plays in expected.items():
        plays = [sorted(names.get(n,n) for n in hosts) for hosts in plays]
        require(actual[cursor:cursor+len(plays)]==plays,'Unexpected target membership or order: '+label)
        cursor+=len(plays)
    require(cursor==len(actual),'Unexpected extra plays.')

    print('PASS: syntax, exact aliases across 35 plays and the three-node K3s group.')
    print(f'APT: {len(bulk)}. Generic VM/LXC reboot: {len(generic)}. Linux health and backup: {len(linux)} each.')
    print('All three nodes retained in the Linux checks, backups and reboot report.')
    print('PASS: all three maintenance target lists match. K3s excluded from both generic paths.')

def metadata(path):
    st = path.lstat()
    require(stat.S_IMODE(st.st_mode) in (0o600,0o640,0o644), 'Unexpected playbook mode.')
    require(not (set(os.listxattr(path)) - {'security.selinux'}), 'Review custom playbook attributes.')
    return st

def install(path, before, after):
    st = metadata(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.aliases442-', delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(after)
            f.flush()
            if os.fstat(f.fileno()).st_gid != st.st_gid:
                os.fchown(f.fileno(), -1, st.st_gid)
            os.fchmod(f.fileno(), stat.S_IMODE(st.st_mode))
            os.fsync(f.fileno())
            if 'security.selinux' in os.listxattr(path):
                require(os.getxattr(tmp,'security.selinux') == os.getxattr(path,'security.selinux'),
                        'Playbook SELinux context would change.')
            require(read(tmp) == after and read(path) == before and os.path.samestat(path.lstat(), st) and path.lstat().st_ctime_ns == st.st_ctime_ns,
                    'Playbook changed during preparation.')
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    require(read(path) == after, 'Playbook readback failed. Inspect the private original.')

@contextmanager
def project_lock(root):
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit('STOP: maintenance project lock busy.')
        yield
    finally:
        os.close(fd)


def originals(old, create=False):
    if create:
        BACKUP.mkdir(mode=0o700, exist_ok=True)
    check_dir(BACKUP, True)
    for name in TARGETS:
        p = BACKUP/Path(name).name
        if create and not os.path.lexists(p):
            with p.open('xb') as f:
                f.write(old[name])
                f.flush()
                os.fsync(f.fileno())
        require(read(p, True) == old[name], 'Unexpected private original: ' + name)
    print('Verified private originals:', BACKUP)

def idle():
    require(not os.path.lexists(BASE/'ansible-backups'/'.backup-active'), 'Backup lock present.')
    # The launcher takes the same directory lock. Also check standalone local invocations.
    for entry in Path('/proc').iterdir():
        if not entry.name.isdecimal():
            continue
        try:
            comm = (entry/'comm').read_bytes().strip()
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
        require(comm not in (b'ansible', b'ansible-playboo', b'ansible-playbook', b'maintenance',
                            b'maintenance.sh', b'restic'), 'Ansible, maintenance or Restic appears active.')

def run(mode):
    current=audit()
    old, new = dict(current),dict(current)
    for n in TARGETS:
        if sha(current[n])==UPDATED[n]:
            old[n]=convert(n,current[n],False)
        else:
            new[n]=convert(n,current[n],True)
        require(sha(old[n])==EXPECTED[n] and sha(new[n])==UPDATED[n], 'Conversion mismatch: '+n)
    count=sum(current[n]==new[n] for n in TARGETS)
    print(f'Installed aliases in {count}/{len(TARGETS)} files.')
    if 0<count<len(TARGETS):
        print('Partial migration. Keep maintenance paused until apply or rollback succeeds.')
    if mode=='verify':
        require(current==new,'Aliases not fully installed.')
    if count or os.path.lexists(BACKUP):
        originals(old)
    named=mode!='rollback'
    if named:
        out=helper()
        if mode=='verify':
            require(os.path.lexists(NAMED),'Missing named rehearsal helper.')
    for vm,src,dst in zip((240,243,244),NODES,NEW):
        print('VM',vm, src+' -> '+dst if named else dst+' -> '+src)
    goal=new if named else old
    compare(goal,named)
    require(audit()==current,'Project changed during validation.')
    if mode in ('plan','verify'):
        if named:
            print('PASS: original rehearsal and proposed named helper match reviewed checksums.')
        if mode=='plan':
            print('Scope:', ', '.join(TARGETS), 'and', NAMED)
        print(mode.upper()+' OK. No project or helper writes.')
    else:
        with project_lock(ROOT):
            idle()
            require(audit()==current,'Project changed before installation.')
            if current!=goal:
                originals(old,create=not count)
            if named:
                require(helper()==out,'Rehearsal changed.')
                if not os.path.lexists(NAMED):
                    with NAMED.open('xb') as f:
                        f.write(out)
                        f.flush()
                        os.fsync(f.fileno())
                require(read(NAMED,True)==out,'Rehearsal readback failed.')
            # All three gates fail closed on a mismatched list. Change them
            # before switching inventory, under the launcher's directory lock.
            try:
                for n in TARGETS:
                    if current[n]!=goal[n]:
                        install(ROOT/n,current[n],goal[n])
                        print('Installed',n,flush=True)
                require(audit()==goal,'Project readback mismatch.')
            except BaseException:
                print('STOP: keep maintenance paused. Check plan before resuming or rolling back.',file=sys.stderr)
                raise
            print(mode.upper()+' OK. All eight files verified.')
            if not named:
                print('Original aliases restored. Use phase4-rolling-fix.py. Any named helper stays inactive.')
    print('Launchers unchanged. No Ansible tasks, remote connections, updates or reboots.')

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', nargs='?', default='plan', choices=['plan','apply','verify','rollback'])
    args = parser.parse_args()
    os.umask(0o077)
    try:
        run(args.mode)
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        raise SystemExit('STOP: ' + str(exc))
