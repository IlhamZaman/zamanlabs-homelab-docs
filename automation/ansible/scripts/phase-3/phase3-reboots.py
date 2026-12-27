#!/usr/bin/env python3
"""Ansible Configuration Revamp, Phase 3.2. Run on Alma-MGMT as izaman.

  python3 -I phase3-reboots.py plan       # read-only inventory of local files
  python3 -I phase3-reboots.py apply      # replace only four standalone wrappers
  python3 -I phase3-reboots.py rollback   # restore the exact original wrappers

This installer never runs an Ansible playbook, maintenance or a reboot.
Run apply/rollback between jobs. A rollback restores the former auto-approvals.
The installed scripts accept --plan HOST or --confirm HOST. Only the latter
requests a reboot. Harry must receive a separate instruction for each host.
These checks prevent accidents. Anyone with direct playbook access can still
run the playbooks separately. The TrueNAS update path is unaffected.
"""
import argparse
import fcntl
import hashlib
import os
from pathlib import Path
import pwd
import socket
import stat
import subprocess
import sys
import tempfile

BASE = Path('/home/izaman/homelab')
ROOT = BASE / 'ansible'
BIN = ROOT / 'scripts'
SAVE = BASE / 'ansible-originals' / 'phase3-reboots'
LAUNCH = Path('/usr/bin/maintenance')
LAUNCH_HASH = 'd5c195a6ab849a972b0eef92055fd04ce8e796c3794df4a45a3d94663949714a'

# Reviewed filenames and full digests from the export with Phase 2.4 applied.
EXPECTED = {'playbooks/reboot-hermes.yml': 'bc7fe69cba8069518319727aa5664fc4cfddaac0db41f1d4bf0c89a09206732f',
 'playbooks/reboot-management.yml': '5c8874be7832a0c0405c587772f95ce7dd04d126ef6ee9e216906a246eb2b377',
 'playbooks/reboot-proxmox.yml': '942e85523a26624f25baa5fde16eb603ecb6fab50611f44b18118fe4ad99b15f',
 'playbooks/reboot-report.yml': '6bdfe849b4f3f9e970e57565d26b6d217a0ab08851c374703db975be90ef875d',
 'playbooks/reboot-truenas.yml': '07b6a389bac769a5624efc40c4d1caae9bc7e1df08e200a1bc971ce13a98064c',
 'playbooks/reboot-vms.yml': '0c9dff8176523b5dfb15c8ce611cf0e7c93657fc6767a59aa6e0296209c15d41',
 'playbooks/update-all.yml': '14c07ff00d034e8929627d6eff680829e19e0680c6daef474d7f6cf33d7468af',
 'playbooks/update-apt.yml': '97eb1af544d90b69a656ff5e5c33be7f9e9d2c7dd02507bf2e75962b31f6709a',
 'playbooks/update-management.yml': '19fb119facc65c74073c09a57abd152ec31e6cb8fa6abc925b4e7b3e2cdc2f78',
 'playbooks/update-opensuse.yml': 'c8c66f3edca2ae58b24dee83d9a6bcc52833f924ab41e08612f95717b750d360',
 'playbooks/update-proxmox.yml': 'dc1fb176e6ca60ebbfe4a3115b53cd8d58c8e2895cd9f93fc19eafe758f19c33',
 'playbooks/update-redhat.yml': '9b530c4e8aeb34ec2e021ffad83af209b5421b5bb1a60169cff037eda1c54878',
 'playbooks/update-truenas.yml': 'ea0e6d6bf62f59d0ab2c59c1b3fdb7d41fdad53b6e0d025fb3fb3068dcd8ef85',
 'scripts/maintenance.sh': 'a69566b631c4b493440a1aa72078068f49a85adade28c600dcfbd3c943bf9e5e',
 'scripts/reboot-management.sh': '6f0ce7d61997634f00f2f70a1957fc8da0541f558347f373f9f6784c8a7f5d60',
 'scripts/reboot-pve.sh': '4a54c632678491cf42a5aba0799ba97c836905deca133674b9ad76da6ffea4ae',
 'scripts/reboot-truenas.sh': 'f596c6e0c09d947a03d7c142390378476d6c86e6233122d43c4c17d7fca64c9f',
 'scripts/reboot-vms.sh': '142ae9880a6408ce39b0a0244c9c459ce34bfa4d40d1b8e1e84c436ee6a40b73'}

# Wrapper name, existing playbook, exact confirmation variable, fixed alias if any.
ROUTES = {
    'reboot-vms.sh': ('reboot-vms.yml', 'confirm_vm_reboot', ''),
    'reboot-pve.sh': ('reboot-proxmox.yml', 'confirm_proxmox_reboot', 'proxmox'),
    'reboot-management.sh': ('reboot-management.yml', 'confirm_management_reboot', 'management'),
    'reboot-truenas.sh': ('reboot-truenas.yml', 'confirm_truenas_reboot', 'truenas'),
}

TEMPLATE = r"""#!/bin/bash
# Ansible Configuration Revamp 3.2. One explicit target per request.
set -euo pipefail
refuse() { printf '%s\n' "$1" >&2; exit 2; }
if [[ $# != 2 || ( $1 != --plan && $1 != --confirm ) ]]; then
    refuse "Usage: $0 --plan HOST  or  $0 --confirm HOST. Only --confirm reboots."
fi
target=$2
fixed='@fixed@'
[[ $target =~ ^[a-z0-9][a-z0-9_-]*$ && $target != all && $target != ungrouped ]] ||
    refuse "Use one literal inventory hostname."
[[ -z $fixed || $target == "$fixed" ]] || refuse "This script only accepts $fixed."
[[ $(/usr/bin/id -un) == izaman && $(/usr/bin/hostname -s) == alma-mgmt ]] ||
    refuse "Run as izaman on Alma-MGMT."
cd /home/izaman/homelab/ansible
export PATH="/home/izaman/.local/bin:$PATH"
export ANSIBLE_CONFIG="$PWD/ansible.cfg"
export ANSIBLE_NOCOLOR=1
[[ -f inventory.ini && -f ansible.cfg ]] || refuse "Missing inventory or configuration."
args=(-i inventory.ini playbooks/@book@ --limit "$target")
# Require one play and one exact alias. A group matching one host is insufficient.
listing=$(ansible-playbook "${args[@]}" --list-hosts) || refuse "Unable to resolve target."
printf '%s\n' "$listing" | /usr/bin/awk -v wanted="$target" '
    /^[[:space:]]*play #[0-9]+ / { plays++ }
    /^[[:space:]]*hosts \([0-9]+\):[[:space:]]*$/ {
        blocks++
        if ($2 != "(1):" || getline <= 0 || NF != 1 || $1 != wanted) bad=1
    }
    END { exit (plays != 1 || blocks != 1 || bad) }
' || refuse "Expected exactly one matching inventory host. Stopped."
printf 'Selected %s for @book@.\n' "$target"
if [[ $1 == --plan ]]; then
    printf 'Preview only. No reboot requested.\n'
    exit 0
fi
exec ansible-playbook "${args[@]}" -e '@confirm@=true'
"""

def wrapper(name):
    book, flag, fixed = ROUTES[name]
    return TEMPLATE.replace('@book@', book).replace('@confirm@', flag).replace('@fixed@', fixed).encode()

NEW = {name: wrapper(name) for name in ROUTES}

def check(test, why):
    if not test:
        raise ValueError(why)

def digest(data):
    return hashlib.sha256(data).hexdigest()

def directory(path, private=False):
    st = path.lstat()
    check(stat.S_ISDIR(st.st_mode) and path.resolve() == path and
          st.st_uid == os.getuid() and not st.st_mode & (0o077 if private else 0o022),
          'Check directory ownership, permissions or symlinks at ' + str(path))

def read(path):
    st = path.lstat()
    check(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == os.getuid()
          and not st.st_mode & 0o7022 and st.st_size < 500000, 'Review ' + str(path))
    return path.read_bytes()

def audit():
    for p in (BASE, ROOT, BIN, ROOT/'playbooks'):
        directory(p)
    st = LAUNCH.lstat()
    check(stat.S_ISREG(st.st_mode) and st.st_uid == st.st_gid == 0
          and stat.S_IMODE(st.st_mode) == 0o755 and digest(LAUNCH.read_bytes()) == LAUNCH_HASH,
          'Installed maintenance launcher differs from the reviewed version.')
    for p in (ROOT/'ansible.cfg', ROOT/'inventory.ini'):
        check(read(p), 'Missing or empty ' + str(p))
    states = {}
    issues = []
    for rel, expected in EXPECTED.items():
        p = ROOT/rel
        data = read(p)
        if p.name in NEW and p.parent == BIN:
            check(os.access(p, os.X_OK), 'Missing execute permission on ' + p.name)
            if data == NEW[p.name]:
                states[p.name] = 'guarded'
                continue
            states[p.name] = 'original'
        if digest(data) != expected:
            issues.append(rel)
    check(not issues, 'Changed files require review: ' + ', '.join(issues))
    for name, body in NEW.items():
        subprocess.run(['/bin/bash', '-n'], input=body, env={'PATH':'/usr/bin:/bin'}, check=True)
    print('Verified installed launcher, 18 project files and four proposed Bash scripts.')
    for name, state in states.items():
        print(name, state, '->', ROUTES[name][2] or 'one VM or LXC alias')
    return states

def originals(create=False):
    if create:
        if not SAVE.parent.exists():
            SAVE.parent.mkdir(mode=0o700)
        directory(SAVE.parent, True)
        SAVE.mkdir(mode=0o700, exist_ok=True)
    directory(SAVE.parent, True)
    directory(SAVE, True)
    result = {}
    for name in ROUTES:
        dest = SAVE/name
        wanted = EXPECTED['scripts/'+name]
        if create and not os.path.lexists(dest):
            body = read(BIN/name)
            check(digest(body)==wanted, 'Missing clean original for ' + name)
            with dest.open('xb') as f:
                f.write(body)
                f.flush()
                os.fsync(f.fileno())
        result[name] = read(dest)
        check(digest(result[name])==wanted and not dest.stat().st_mode & 0o077,
              'Review saved original for ' + name)
    return result

def swap(name, before, after):
    target = BIN/name
    st = target.lstat()
    with tempfile.NamedTemporaryFile(dir=BIN, prefix='.phase3-', delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(after)
            f.flush()
            if os.fstat(f.fileno()).st_gid != st.st_gid:
                os.fchown(f.fileno(), -1, st.st_gid)
            os.fchmod(f.fileno(), stat.S_IMODE(st.st_mode))
            os.fsync(f.fileno())
            check(read(temp)==after and read(target)==before, 'Concurrent edit or write failure on ' + name)
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)

def change(mode):
    states = audit()
    if mode == 'plan':
        print('PLAN OK. No files changed. No hosts contacted. No maintenance or reboot.')
        return
    goal = 'guarded' if mode=='apply' else 'original'
    if all(s == goal for s in states.values()):
        print('Already', goal, '- no changes.')
        return
    saved = originals(mode=='apply')
    old, new = (saved, NEW) if mode=='apply' else (NEW, saved)
    changed = []
    try:
        for name, state in states.items():
            if state != goal:
                swap(name, old[name], new[name])
                changed.append(name)
        check(all(s == goal for s in audit().values()), 'Verification failed.')
    except BaseException:
        for name in reversed(changed):
            try:
                swap(name, new[name], old[name])
            except Exception:
                print('Manual review needed for', name, file=sys.stderr)
        raise
    print('Verified', goal, 'scripts. Private originals:', SAVE)
    print('Maintenance launchers and playbooks unchanged. No hosts contacted.')

def main():
    ap=argparse.ArgumentParser(description='Phase 3.2 local reboot wrapper installer')
    ap.add_argument('mode', choices=['plan','apply','rollback'], nargs='?', default='plan')
    mode=ap.parse_args().mode
    check(os.getuid()==os.geteuid()!=0 and pwd.getpwuid(os.getuid()).pw_name=='izaman'
          and socket.gethostname().split('.')[0]=='alma-mgmt', 'Run as izaman on Alma-MGMT without sudo.')
    os.umask(0o077)
    directory(ROOT)
    fd = os.open(ROOT, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        change(mode)
    finally:
        os.close(fd)

if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as e:
        sys.exit('Stopped. ' + str(e))
