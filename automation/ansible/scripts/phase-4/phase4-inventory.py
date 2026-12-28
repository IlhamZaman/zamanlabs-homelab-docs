#!/usr/bin/env python3
"""Ansible Configuration Revamp 4.1. Run as izaman on Alma-MGMT.
plan (default) checks private temporary copies. apply adds one inventory group.
verify checks the installed result. rollback restores only an exact 4.1 edit.
No playbook tasks, package changes, host probes or maintenance commands.
This step intentionally keeps the Phase 3 APT and reboot selections intact.
"""
import argparse
from contextlib import contextmanager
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
import tempfile

BASE = Path('/home/izaman/homelab')
GROUP = 'jellyfin_k3s_cluster'
NODES = ('jellyfin', 'jellyfin-k3s', 'jellyfin-k3s-ctrl-plane')
ADD = ('\n[' + GROUP + ']\n' + '\n'.join(NODES) + '\n').encode()
ORIGINAL = 'fc15cb69d84b6a74293d79b6129ade21c347bd047a40a750eab077219852f5b4'
PINS = {
    'update-apt': '97eb1af544d90b69a656ff5e5c33be7f9e9d2c7dd02507bf2e75962b31f6709a',
    'reboot-vms': '0c9dff8176523b5dfb15c8ce611cf0e7c93657fc6767a59aa6e0296209c15d41',
    'backup-configs': '1d7dc6fb821301cbc994d840d8a86aa493feb3b5038e8db7c143a52d9658e1ca',
    'reboot-report': '6bdfe849b4f3f9e970e57565d26b6d217a0ab08851c374703db975be90ef875d',
}

def require(ok, why):
    if not ok:
        raise SystemExit('STOP: ' + why)

def check_dir(path, private=False):
    st = path.lstat()
    require(stat.S_ISDIR(st.st_mode) and path.resolve() == path and
            st.st_uid == os.getuid() and not st.st_mode & (0o077 if private else 0o022),
            'Check directory ownership, links or permissions at ' + str(path))

def read(path, private=False):
    st = path.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == os.getuid()
            and not st.st_mode & (0o077 if private else 0o022),
            'Unsafe file type, links, owner or permissions at ' + str(path))
    return path.read_bytes()

def inputs(root):
    check_dir(root/'playbooks')
    for parent in (root, root/'playbooks'):
        gv = parent/'group_vars'
        if os.path.lexists(gv):
            require(gv.is_dir() and not gv.is_symlink() and
                    not any(p.name.split('.')[0] == GROUP for p in gv.iterdir()),
                    'Review existing group_vars for the proposed group.')
    books = {}
    for name, expected in PINS.items():
        data = read(root/'playbooks'/(name+'.yml'))
        require(hashlib.sha256(data).hexdigest() == expected,
                name + '.yml differs from Phase 3. Review it before proceeding.')
        books[name] = data
    return books

def check_selection(original, books):
    binary = shutil.which('ansible-playbook')
    require(binary, 'ansible-playbook is missing from PATH.')
    apt = set(NODES) | set('cloudflare-gateway hermes-agent immich minecraft minecraft2 monitoring-lxc'.split())
    redhat = {'kuma-homepage', 'rocky-gitea'}
    vm = (apt - {'hermes-agent'}) | redhat | {'technitium'}
    linux = vm | {'proxmox','management','hermes-agent'}
    report = [{'proxmox'}, apt, redhat, {'technitium'}, {'truenas'}, {'management'}]
    expected = [apt, vm, linux] + report
    with tempfile.TemporaryDirectory(prefix='inventory41-') as tmp:
        d = Path(tmp)
        (d/'ansible.cfg').write_text('[defaults]\nretry_files_enabled=False\n')
        env = dict(PATH=os.environ['PATH'], HOME=tmp, LANG='C.UTF-8',
                   ANSIBLE_CONFIG=str(d/'ansible.cfg'), ANSIBLE_NOCOLOR='1',
                   ANSIBLE_INVENTORY_ENABLED='ini', ANSIBLE_LOCAL_TEMP=str(d/'tmp'))
        listing = '---\n'
        for name, body in books.items():
            (d/(name+'.yml')).write_bytes(body)
            listing += '- import_playbook: ' + name + '.yml\n'
        for candidate in (False, True):
            (d/'inventory.ini').write_bytes(original + (ADD if candidate else b''))
            extra = ('- hosts: ' + GROUP + '\n  gather_facts: false\n  tasks: []\n') if candidate else ''
            (d/'selection.yml').write_text(listing + extra)
            result = subprocess.run([binary, '-i', 'inventory.ini', '--list-hosts', 'selection.yml'],
                                    cwd=d, env=env, stdin=subprocess.DEVNULL,
                                    capture_output=True, text=True, timeout=60)
            require(result.returncode == 0, 'Ansible could not list targets on a temporary copy.')
            blocks = re.findall(r'^\s*hosts \((\d+)\):[ \t]*\n((?:[ \t]+[\w.-]+[ \t]*\n?)+)',
                                result.stdout, re.M)
            want = expected + ([set(NODES)] if candidate else [])
            require(len(blocks)==len(want) and all(int(n)==len(w)==len(names.split())
                    and set(names.split())==w for (n,names),w in zip(blocks,want)),
                    'Unexpected host membership or Ansible listing format.')
    print('PASS: ' + GROUP + ' = ' + ', '.join(NODES))
    print('PASS: unchanged APT (9), VM/LXC reboot (11), backups (14) and all six reboot-report plays.')
    print('All three nodes remain eligible for bulk APT and generic VM reboot until 4.2.')

def save_copy(folder, original, create):
    check_dir(folder.parent, private=True)
    if create:
        folder.mkdir(mode=0o700, exist_ok=True)
    check_dir(folder, private=True)
    path = folder/'inventory.ini'
    if create and not os.path.lexists(path):
        with path.open('xb') as f:
            f.write(original)
            f.flush()
            os.fsync(f.fileno())
    require(read(path, private=True) == original, 'Private inventory backup differs.')
    print('Verified private original:', path)

def install(path, before, after):
    st = path.lstat()
    require(stat.S_IMODE(st.st_mode) in (0o600,0o640,0o644), 'Unexpected inventory mode.')
    require(not (set(os.listxattr(path)) - {'security.selinux'}), 'Review custom inventory attributes.')
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.inventory41-', delete=False) as f:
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
                        'Inventory SELinux context would change.')
            require(read(tmp) == after and read(path) == before and os.path.samestat(path.lstat(), st) and path.lstat().st_ctime_ns == st.st_ctime_ns,
                    'Inventory changed during preparation.')
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    require(read(path) == after, 'Inventory readback failed. Inspect the private original.')

def run(base, mode):
    root = base/'ansible'
    check_dir(base)
    check_dir(root)
    path = root/'inventory.ini'
    folder = base/'ansible-originals'/'phase4-inventory'
    current = read(path)
    installed = current.endswith(ADD)
    original = current[:-len(ADD)] if installed else current
    require(hashlib.sha256(original).hexdigest() == ORIGINAL,
            'inventory.ini differs from the reviewed inventory. Keep your local edits and review the difference.')
    require(installed or mode not in ('verify','rollback'), 'The 4.1 group is not installed.')
    books = inputs(root)
    check_selection(original, books)
    require(read(path) == current, 'Inventory changed during checks.')
    if mode == 'plan':
        print('PLAN OK. ' + ('Group already installed.' if installed else 'Would append one group to inventory.ini.'))
        print('No project files changed.')
    elif mode == 'verify' or (mode == 'apply' and installed):
        save_copy(folder, original, False)
        print('VERIFY OK. Group installed. No project files changed.')
    else:
        with project_lock(root):
            require(not os.path.lexists(base/'ansible-backups'/'.backup-active'), 'Backup lock present.')
            require(read(path) == current and inputs(root) == books, 'Inputs changed during checks.')
            save_copy(folder, original, mode == 'apply')
            install(path, current, original+ADD if mode == 'apply' else original)
        print(mode.upper() + ' OK. Verified inventory.ini.')
    print('No managed hosts contacted. No tasks, updates or reboots run.')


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

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', nargs='?', default='plan', choices=['plan','apply','verify','rollback'])
    args = parser.parse_args()
    os.umask(0o077)
    require(pwd.getpwuid(os.getuid()).pw_name == 'izaman' and os.geteuid()==os.getuid()
            and socket.gethostname().split('.')[0] == 'alma-mgmt', 'Run as izaman on Alma-MGMT without sudo.')
    try:
        run(BASE, args.mode)
    except subprocess.TimeoutExpired:
        raise SystemExit('STOP: Ansible list-hosts timed out.')
    except OSError as e:
        raise SystemExit('STOP: ' + str(e))
