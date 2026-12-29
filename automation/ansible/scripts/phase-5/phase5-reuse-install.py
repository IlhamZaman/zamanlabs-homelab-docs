#!/usr/bin/env python3
"""Ansible Configuration Revamp, step 5.5. Install the standalone health rehearsal.

Run as izaman on Alma-MGMT. Default plan only. Apply includes a local preflight
and verification. Verify works even if the original download has been archived.
This installer only invokes the reviewed health checker with the literal mode 'plan'.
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

HOME = Path('/home/izaman')
ROOT = HOME / 'homelab/ansible'
DIRECTORY = ROOT / 'scripts'
SOURCE = HOME / 'phase5-reuse-v2.py'
TARGET = DIRECTORY / 'check-maintenance-health.py'
LAUNCHER = Path('/usr/bin/maintenance')
BACKUP_LOCK = ROOT.parent / 'ansible-backups/.backup-active'
SCRIPT_SHA = '6c00444408ea2709a0375114343fb89826237fceadc24dfa5db231c309b0ebd9'
K3S_SHA = '63d13bf05d78525098fb8f84835ac366845dc858aba84c0cadafd3f4237191de'
SERVICE_SHA = '83d27fb2017a8dacd97ffb45c77ae640ade8bbd6c3bdba13287cbe5f79536d1e'
CLIENT_SHA = 'e85e25ab3775fb2f8d5b309d18d9ea365eed0ada846a6a8a86761a1d18b446ad'
LAUNCHER_SHA = '4a5205b069bd7a424167298b435fc07d30533d7771d6eff3795edb3b1edd3aa6'


def require(ok, message):
    if not ok:
        raise SystemExit('STOP: ' + message)


def controller():
    require(os.getuid() == os.geteuid() != 0 and
            pwd.getpwuid(os.getuid()).pw_name == 'izaman' and
            socket.gethostname().split('.')[0] == 'alma-mgmt',
            'Run on Alma-MGMT as izaman without sudo.')
    for directory in (HOME, ROOT.parent, ROOT, DIRECTORY):
        st = directory.lstat()
        require(stat.S_ISDIR(st.st_mode) and directory.resolve() == directory and
                st.st_uid == os.getuid() and not st.st_mode & 0o022,
                'Check directory ownership, permissions or links: ' + str(directory))


def reviewed(path, digest, mode=None):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as handle:
        st = os.fstat(handle.fileno())
        owner = 0 if path == LAUNCHER else os.getuid()
        require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and
                st.st_uid == owner and not st.st_mode & 0o7022 and
                0 < st.st_size < 200000 and (path != LAUNCHER or st.st_gid == 0),
                'Unexpected type, links, ownership or permissions: ' + str(path))
        require(mode is None or stat.S_IMODE(st.st_mode) == mode, 'Unexpected mode: ' + str(path))
        data = handle.read()
    require(hashlib.sha256(data).hexdigest() == digest,
            'Checksum mismatch for ' + str(path) + '. Preserve it and review before continuing.')
    return data


def guards():
    require(not os.path.lexists(BACKUP_LOCK), 'Backup lock present. Leave it in place.')
    reviewed(LAUNCHER, LAUNCHER_SHA, 0o755)
    reviewed(DIRECTORY / 'maintenance.sh', LAUNCHER_SHA)
    reviewed(DIRECTORY / 'maintenance-k3s.py', K3S_SHA, 0o700)
    reviewed(DIRECTORY / 'check-service-policy.py', SERVICE_SHA, 0o700)
    reviewed(DIRECTORY / 'check-client-endpoints.py', CLIENT_SHA, 0o700)


def local_plan(path):
    body = reviewed(path, SCRIPT_SHA, 0o700 if path == TARGET else None)
    print('Local syntax and target checks using ' + str(path), flush=True)
    # Use the verified bytes so a later rename cannot change the program we execute.
    result = subprocess.run([sys.executable, '-I', '-B', '-', 'plan'],
                            cwd=HOME, input=body, timeout=480)
    require(result.returncode == 0, 'Local plan failed. Review the output before continuing.')


def publish(data):
    # A hard link publishes a complete file and cannot replace an existing name.
    with tempfile.NamedTemporaryFile(dir=DIRECTORY, prefix='.health55-', delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fchmod(f.fileno(), 0o700)
            os.fsync(f.fileno())
            reviewed(temp, SCRIPT_SHA, 0o700)
            guards()
            os.link(temp, TARGET, follow_symlinks=False)
        finally:
            temp.unlink(missing_ok=True)
    fd = os.open(DIRECTORY, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def run(mode):
    require(mode in ('plan','apply','verify'), 'Unsupported installer mode.')
    controller()
    fd = os.open(ROOT, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit('STOP: project maintenance lock is busy.')
        guards()
        exists = os.path.lexists(TARGET)
        require(exists or mode != 'verify', 'No installed health rehearsal.')
        if exists:
            reviewed(TARGET, SCRIPT_SHA, 0o700)
            print('Already installed. No replacement needed.')
            local_plan(TARGET)
        else:
            data = reviewed(SOURCE, SCRIPT_SHA)
            local_plan(SOURCE)
            require(reviewed(SOURCE, SCRIPT_SHA) == data, 'Source changed during plan.')
            guards()
            if mode == 'apply':
                publish(data)
                print('Installed ' + str(TARGET) + '. Checking the installed copy.', flush=True)
                local_plan(TARGET)
            else:
                print('Would add ' + str(TARGET) + ' with mode 0700.')
        guards()
        if exists or mode == 'apply':
            reviewed(TARGET, SCRIPT_SHA, 0o700)
            print('Verified exact Phase 5.5 helper, mode 0700, both weekly launchers and all three existing helpers.')
        print(mode.upper()+' OK. No managed host contact, package operations, reboots or schedule changes.')
    finally:
        os.close(fd)


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', nargs='?', choices=('plan','apply','verify'), default='plan')
    try:
        run(parser.parse_args().mode)
    except subprocess.TimeoutExpired:
        raise SystemExit('STOP: Local plan timed out. Check the destination before retrying.')
    except OSError as error:
        raise SystemExit('STOP: ' + str(error) + '. Check the destination before retrying.')
