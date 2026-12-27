#!/usr/bin/env python3
"""One-time, interactive v5 promotion on Alma-MGMT. No maintenance or snapshot pruning.
Run as izaman, with no maintenance/backup in progress. Enter PROMOTE to commit.
An existing lock stops the script. Never clear it without checking for other jobs.
"""
import hashlib
import json
import os
import pwd
import re
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

HOME = Path('/home/izaman/homelab')
PROJECT = HOME / 'ansible'
PLAYS = PROJECT / 'playbooks'
STAGE = HOME / 'ansible-backups'
OLD = HOME / 'ansible-originals'
REPO = HOME / 'restic-repo'
LOCK = STAGE / '.backup-active'
RUN = '20261224T124821Z-vi28ba5g'
NAMES = ['backup-configs.yml'] + [f'backup-configs-v{i}.yml' for i in range(2, 6)]
LIVE, V5 = PLAYS / NAMES[0], PLAYS / NAMES[-1]
V5_SHA = '1d7dc6fb821301cbc994d840d8a86aa493feb3b5038e8db7c143a52d9658e1ca'
ZIP_SHA = '2f87d046548f83ac1bcb72a7d99bf7ad1eb3d81ecfaa059a7464468271e5df86'
PASS_CMD = '/usr/bin/sudo -k -n /usr/bin/systemd-creds decrypt /etc/credstore.encrypted/restic-ansible -'
HOSTS = set('''cloudflare-gateway hermes-agent immich jellyfin jellyfin-k3s
jellyfin-k3s-ctrl-plane kuma-homepage management minecraft minecraft2
monitoring-lxc proxmox rocky-gitea technitium'''.split())
CANDIDATES = [
    STAGE / '20261224T092647Z-4nix5jy_', STAGE / '20261224T093058Z-lfgi_cxu',
    STAGE / '20261224T094905Z-mzbarpbp', STAGE / '20261224T122159Z-7jqbe62l',
    HOME / 'restore-test-UycEVluk', HOME / 'restore-test-u8CmgJqZ',
    HOME / 'ansible.zip',
]

def require(ok, msg):
    if not ok:
        raise ValueError(msg)

def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()

def validate(path, directory=False):
    s = path.lstat()
    right_kind = stat.S_ISDIR(s.st_mode) if directory else stat.S_ISREG(s.st_mode)
    require(path.resolve(strict=True) == path and right_kind and s.st_uid == os.getuid(),
            f'Unexpected path type, symlink or owner at {path}')
    require(directory or s.st_nlink == 1, f'Multiple links at {path}')
    return s

def tree(path):
    """Map each relative name to its digest, or None for directories."""
    result = {}
    def visit(p):
        directory = stat.S_ISDIR(p.lstat().st_mode)
        validate(p, directory)
        require(not p.is_mount(), f'Mount point inside cleanup set at {p}')
        result[p.relative_to(path)] = None if directory else digest(p)
        if directory:
            for child in p.iterdir():
                visit(child)
    visit(path)
    return result

def restic(*args):
    env = {k:v for k,v in os.environ.items() if not k.startswith('RESTIC_')}
    cmd = ['/usr/bin/restic', '-r', REPO, '--password-command', PASS_CMD, *args]
    return subprocess.run(cmd, cwd=HOME, env=env, stdin=subprocess.DEVNULL,
                          check=True, stdout=subprocess.PIPE, text=True).stdout

def restore(sid, tmp):
    require(re.fullmatch('[a-f0-9]{64}',sid), 'Expected a full snapshot ID')
    restic('restore',sid,'--target',tmp)

def check_v5():
    cfg = json.loads(restic('cat','config'))
    require(cfg['id'].startswith('fcd8a278'), 'Unexpected Restic repository')
    receipt = STAGE / (RUN + '.receipt')
    validate(receipt)
    # v5 block templates can leave literal backslash-n separators.
    lines = receipt.read_text().replace('\\n','\n').splitlines()
    require(len(lines)==16 and lines[1]=='Restore comparison passed' and set(lines[2:])==HOSTS,
            'Receipt does not confirm the expected 14 hosts')
    sid = lines[0].removeprefix('Snapshot ')
    require(sid.startswith('5d20beaa'), 'Unexpected v5 receipt')
    with tempfile.TemporaryDirectory(dir=STAGE, prefix='.proof-') as td:
        restore(sid, td)
        source = Path(td) / (STAGE / RUN).relative_to('/')
        require(set((source/'HOSTS').read_text().replace('\\n','\n').splitlines()) == HOSTS, 'Wrong host manifest')
        archive = source/'management/ansible-project-backup.tar.gz'
        with tarfile.open(archive, 'r:gz') as tf:
            for name in NAMES:
                p = PLAYS/name
                validate(p)
                member = tf.getmember('playbooks/'+name)
                require(member.isfile() and member.size < 1000000, f'Unexpected archive entry for {name}')
                require(tf.extractfile(member).read() == p.read_bytes(), f'{name} changed since the verified run')
    require(digest(V5)==V5_SHA, 'Different v5 source. Review the local edits first.')
    env = dict(os.environ, ANSIBLE_CONFIG=str(PROJECT/'ansible.cfg'))
    subprocess.run(['ansible-playbook','-i','inventory.ini','--syntax-check',str(V5)],
                   cwd=PROJECT,env=env,check=True)
    print('Verified the 14-host receipt, encrypted snapshot, playbook copies and syntax.')
    return {PLAYS/n:digest(PLAYS/n) for n in NAMES}

def legacy_snapshot(items):
    print('Saving the approved plaintext items to a separate phase1-legacy snapshot...')
    report = restic('backup','--json','--force','--tag','phase1-legacy',*items)
    summaries = [row for row in map(json.loads, report.splitlines()) if row.get('message_type')=='summary']
    require(len(summaries)==1, 'Missing Restic summary')
    sid = summaries[0]['snapshot_id']
    print('Recovery snapshot', sid)
    with tempfile.TemporaryDirectory(dir=STAGE, prefix='.legacy-test-') as td:
        restore(sid,td)
        for path, expected in items.items():
            require(tree(Path(td)/path.relative_to('/'))==expected, f'Restore mismatch for {path}')
    print('All archived paths and file contents matched.')
    return sid

def finish():
    if digest(LIVE)==V5_SHA and not V5.exists():
        print('v5 already installed. No changes made. Inspect previous output for any remaining cleanup.')
        return
    original = check_v5()
    items = {}
    for p in CANDIDATES:
        if not os.path.lexists(p):
            print('Absent, skipped',p)
            continue
        validate(p, p.name!='ansible.zip')
        if p.name=='ansible.zip' and digest(p)!=ZIP_SHA:
            print('Different ZIP, leaving untouched',p)
            continue
        items[p]=tree(p)
    print('Will keep a private rollback copy of all five playbooks, install v5 as')
    print(LIVE, 'and retire the versioned filenames from playbooks/.')
    print('Only these plaintext items will be removed, after encrypted backup and restore comparison:')
    for path, contents in items.items():
        print(' ',path, '(%d files)' % sum(v is not None for v in contents.values()))
    print('No Restic snapshots will be deleted. No maintenance or host changes will run.')
    if input('With other jobs stopped, type PROMOTE to continue, or press Enter to cancel: ').strip()!='PROMOTE':
        print('Cancelled. No promotion or cleanup.')
        return
    sid = legacy_snapshot(items) if items else None
    for p, expected in items.items():
        require(tree(p)==expected, f'Changed during backup: {p}')
    saved = Path(tempfile.mkdtemp(prefix='phase1-',dir=OLD))
    print('Rollback folder',saved)
    for p, value in original.items():
        validate(p)
        shutil.copyfile(p,saved/p.name)
        require(digest(saved/p.name)==value==digest(p), f'Playbook changed during promotion: {p}')
    if sid:
        (saved/'legacy-snapshot.txt').write_text(sid+'\n')
    os.replace(V5,LIVE)
    require(digest(LIVE)==V5_SHA, 'Installed file verification failed')
    print('Verified production backup-configs.yml. The rollback folder includes v4.')
    for name in NAMES[1:-1]:
        p = PLAYS/name
        validate(p)
        require(digest(p)==original[p], f'Changed, retained: {p}')
        p.unlink()
    for path, expected in items.items():
        require(tree(path)==expected, f'Changed, retained: {path}')
        # Remove verified entries individually. New or unrecognized files are never swept up.
        for rel in sorted(expected, key=lambda f:len(f.parts), reverse=True):
            p = path/rel
            if expected[rel] is None:
                p.rmdir()
            else:
                validate(p)
                require(digest(p)==expected[rel], f'Changed, retained: {p}')
                p.unlink()
        print('Retired',path)
    print('DONE. v5 is active. Retention remains preview-only.')
    print('For full configuration restores select snapshot 5d20beaa or filter by --tag ansible,homelab.')

def main():
    os.umask(0o077)
    require(socket.gethostname().split('.')[0]=='alma-mgmt' and pwd.getpwuid(os.getuid()).pw_name=='izaman',
            'Run as izaman on Alma-MGMT without sudo')
    for d in [HOME, PROJECT, PLAYS, OLD, STAGE, REPO]:
        validate(d,True)
    require(not (STAGE.stat().st_mode & 0o077),'Staging root must be private')
    require(not (OLD.stat().st_mode & 0o077),'Rollback root must be private')
    require(not os.path.lexists(LOCK),'Backup lock present. Wait for the job or investigate first.')
    LOCK.mkdir(mode=0o700)
    try:
        finish()
    finally:
        LOCK.rmdir()

if __name__=='__main__':
    try:
        main()
    except (Exception,KeyboardInterrupt) as err:
        print('STOPPED. Check the messages above before retrying.',err,file=sys.stderr)
        sys.exit(1)
