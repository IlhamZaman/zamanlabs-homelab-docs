#!/usr/bin/env python3
"""Ansible Configuration Revamp 4.2. Run as izaman on Alma-MGMT.
plan (default) checks the proposed change in a private temporary directory.
apply installs the two exclusions between jobs. verify checks the installed files.
rollback explicitly restores both original selectors, making K3s eligible again.
Each file is replaced atomically. After interruption, inspect plan and re-run apply.
No actual playbook tasks, service calls, maintenance, package actions or reboots.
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

# The two controller playbooks use a per-machine value. Compare the real
# value first, then normalize only that exact field for the file digests.
EXPECTED = {'playbooks/backup-configs.yml': '1d7dc6fb821301cbc994d840d8a86aa493feb3b5038e8db7c143a52d9658e1ca',
 'playbooks/check-services.yml': '71bcc5cf632175f4dd609e9f610f726e445f71c7c85bd4702457da2bce43977b',
 'playbooks/health-check.yml': 'b6d267eff9a7bf10e224298d535b55cf0439b8537411bfbfe04551498de88ee3',
 'playbooks/maintenance-backup.yml': 'ffbf7ada59c1db84d8e5d3e631c299cae21cec4152ffb7224a8f2e4b76c971a6',
 'playbooks/maintenance-linux.yml': '8da83cbdba3e26f612458efda6c75655d02dbd9e9c6052afd38b9c8951c4b68b',
 'playbooks/maintenance-nas.yml': '0229121f8f5db0604d636dc5252b4a01e9a97323e9e53afd065c716a9640d1ab',
 'playbooks/reboot-hermes.yml': 'bc7fe69cba8069518319727aa5664fc4cfddaac0db41f1d4bf0c89a09206732f',
 'playbooks/reboot-management.yml': '4e2c5845299122194c7e939556c0193917578110dc4db0ff4f98b9317eac9724',
 'playbooks/reboot-proxmox.yml': '942e85523a26624f25baa5fde16eb603ecb6fab50611f44b18118fe4ad99b15f',
 'playbooks/reboot-report.yml': '6bdfe849b4f3f9e970e57565d26b6d217a0ab08851c374703db975be90ef875d',
 'playbooks/reboot-truenas.yml': '07b6a389bac769a5624efc40c4d1caae9bc7e1df08e200a1bc971ce13a98064c',
 'playbooks/reboot-vms.yml': '0c9dff8176523b5dfb15c8ce611cf0e7c93657fc6767a59aa6e0296209c15d41',
 'playbooks/tasks/check-docker-application.yml': '2d2a435f9ff82f581683e7732fbc4c2b177c9177ecf620a65050bf3478f9bd05',
 'playbooks/truenas-health-check.yml': '6d03add0d4fbd6e77a68afaed0d6d53cab481d5f9f8b1c38de46b57a6cd388a4',
 'playbooks/update-all.yml': 'a093b2b945b4dea656a2b593931c19e9adee1b756c1cfdfc815d837bbd957b60',
 'playbooks/update-apt.yml': '97eb1af544d90b69a656ff5e5c33be7f9e9d2c7dd02507bf2e75962b31f6709a',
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
ADD = ('\n[' + GROUP + ']\n' + '\n'.join(NODES) + '\n').encode()
ORIGINAL = 'fc15cb69d84b6a74293d79b6129ade21c347bd047a40a750eab077219852f5b4'

TARGETS = ('playbooks/update-apt.yml', 'playbooks/reboot-vms.yml')
# Keep literal exclusions even if an alternate inventory omits the group.
SUFFIX = (':!' + ':!'.join((GROUP, *NODES))).encode()
BACKUP = SAVE/'phase4-exclusions'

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


def selector(data, protected):
    lines = data.splitlines(keepends=True)
    indices = [i for i, line in enumerate(lines) if line.startswith(b'  hosts: ')]
    require(len(indices) == 1, 'Expected one host selector.')
    i = indices[0]
    pattern = lines[i].rstrip(b'\n').removesuffix(SUFFIX)
    lines[i] = pattern + (SUFFIX if protected else b'') + b'\n'
    return b''.join(lines)

def audit():
    pin = local_pin()
    for p in (BASE, ROOT, ROOT/'playbooks', ROOT/'scripts'):
        check_dir(p)
    check_dir(SAVE, True)
    inventory = read(ROOT/'inventory.ini')
    require(inventory.endswith(ADD) and sha(inventory[:-len(ADD)]) == ORIGINAL,
            'Expected the exact Phase 4.1 inventory. Review changes without overwriting them.')
    data = {'inventory.ini': inventory}
    for name, expected in EXPECTED.items():
        body = read(ROOT/name, name.startswith('playbooks/maintenance-'))
        data[name] = body
        if name in TARGETS:
            old = selector(body, False)
            require(body in (old, selector(old, True)), 'Unexpected edit: ' + name)
            body = old
        if name in ('playbooks/reboot-management.yml','playbooks/update-management.yml'):
            require(body.count(pin) == 1, 'Enrolled controller identity mismatch.')
            body = body.replace(pin, b'0'*64)
        require(sha(body) == expected, 'Reviewed file differs: ' + name)
    require(read(LIVE) == data['scripts/maintenance.sh'], 'Launcher copies differ.')
    return data

def syntax(data):
    ansible=shutil.which('ansible-playbook')
    require(ansible,'ansible-playbook missing from PATH.')
    env={'HOME':str(Path.home()),'PATH':os.environ['PATH'],'LANG':'C.UTF-8',
         'ANSIBLE_NOCOLOR':'1','ANSIBLE_DEBUG':'False','ANSIBLE_INVENTORY_ENABLED':'ini'}
    # All inventory and playbook checks are performed on copies. The real
    # ansible.cfg, plugins, roles, group_vars and host_vars are not loaded.
    with tempfile.TemporaryDirectory(prefix='preview42-') as tmp:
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
               'reboot-truenas','reboot-vms','reboot-hermes']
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

def compare(actual, protected):
    local=['localhost']
    mgmt=['management']
    nas=['truenas']
    pve=['proxmox']
    rh=['kuma-homepage','rocky-gitea']
    suse=['technitium']
    apt='cloudflare-gateway hermes-agent immich jellyfin jellyfin-k3s jellyfin-k3s-ctrl-plane minecraft minecraft2 monitoring-lxc'.split()
    linux=sorted(pve+rh+suse+apt+mgmt)
    vm=sorted(rh+suse+[n for n in apt if n!='hermes-agent'])
    bulk = sorted(set(apt) - set(NODES)) if protected else apt
    generic = sorted(set(vm) - set(NODES)) if protected else vm
    expected={
        'Linux gate':[local,linux,local],
        'TrueNAS gate':[local,nas,local],
        'backup gate':[local,linux,local],
        'update order':[pve,rh,suse,bulk,mgmt,nas],
        'services':[pve,['cloudflare-gateway'],['hermes-agent','immich','kuma-homepage','rocky-gitea'],
                    ['monitoring-lxc'],['jellyfin-k3s-ctrl-plane'],suse,nas,mgmt],
        'reboot report':[pve,apt,rh,suse,nas,mgmt],
        'manual reboot playbooks':[mgmt,pve,nas,generic,['hermes-agent']],
        'cluster group':[sorted(NODES)]
    }
    cursor=0
    for label,plays in expected.items():
        require(actual[cursor:cursor+len(plays)]==plays,'Unexpected target membership or order: '+label)
        cursor+=len(plays)
    require(cursor==len(actual),'Unexpected extra plays.')

    print('PASS: syntax, exact aliases across 34 plays and the three-node K3s group.')
    print(f'APT: {len(bulk)}. Generic VM/LXC reboot: {len(generic)}. Linux health and backup: {len(linux)} each.')
    print('All three nodes retained in the Linux checks, backups and reboot report.')
    print('K3s ' + ('excluded from both generic paths.' if protected else 'ELIGIBLE for generic APT and reboot again.'))

def install(path, before, after):
    st = path.lstat()
    require(stat.S_IMODE(st.st_mode) in (0o600,0o640,0o644), 'Unexpected playbook mode.')
    require(not (set(os.listxattr(path)) - {'security.selinux'}), 'Review custom playbook attributes.')
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.exclude42-', delete=False) as f:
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
    current = audit()
    old, proposed = {}, {}
    for name in TARGETS:
        old[name] = selector(current[name], False)
        proposed[name] = selector(old[name], True)
        print(name, 'original' if current[name] == old[name] else 'excluded')
    started = any(current[n] != old[n] for n in TARGETS)
    if mode == 'verify':
        require(all(current[n] == proposed[n] for n in TARGETS), 'Both exclusions must be installed.')
    if mode == 'rollback':
        require(started, 'Both playbooks already have their original selectors.')
    if started or os.path.lexists(BACKUP):
        originals(old)
    protected = mode != 'rollback'
    goal = dict(current)
    goal.update(proposed if protected else old)
    compare(syntax(goal), protected)
    require(audit() == current, 'Files changed during validation. Run plan again.')
    if mode in ('plan', 'verify'):
        print(mode.upper() + ' OK. No project changes.')
    else:
        with project_lock(ROOT):
            idle()
            require(audit() == current, 'Project changed before installation.')
            if not started:
                originals(old, create=True)
            else:
                originals(old)
            for name in TARGETS:
                if goal[name] != current[name]:
                    install(ROOT/name, current[name], goal[name])
                    print('Installed', name, flush=True)
            require(audit() == goal, 'Readback mismatch. Review both playbooks before maintenance.')
            print(mode.upper() + ' OK. Both playbooks verified.')
    print('Launchers and inventory unchanged. No tasks, remote connections or reboots.')

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', nargs='?', default='plan', choices=['plan','apply','verify','rollback'])
    args = parser.parse_args()
    os.umask(0o077)
    try:
        run(args.mode)
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        raise SystemExit('STOP: ' + str(exc))
