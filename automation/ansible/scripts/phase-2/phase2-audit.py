#!/usr/bin/env python3
"""Ansible Configuration Revamp, Phase 2.1. Run as izaman on Alma-MGMT.
Read-only checks of the live project and the Homepage configuration on kuma-homepage.
No password requests, decryption, credential tests, remote file downloads or reports on disk.
Only fixed classifications, counts and permission bits are printed. Source checks are heuristic.
"""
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

PROJECT = Path("/home/izaman/homelab/ansible")
V5 = "1d7dc6fb821301cbc994d840d8a86aa493feb3b5038e8db7c143a52d9658e1ca"

# Detect likely assignments. Deliberately skip comments, empty values, paths to
# SSH identities, and Ansible Vault headers. Never output matching text or names.
ASSIGN = re.compile(r"""(?ix)(?:^|[\s,{])["']?[a-z0-9_.-]*?
    (?:password|passwd|passphrase|api[_-]?key|access[_-]?key|secret|token|ansible_(?:ssh_|become_)?pass|authorization|webhook)
    ["']?\s*[:=]\s*(.+)""")
MARKER = re.compile(r"-----BEGIN [ A-Z0-9]*PRIVATE KEY-----|https?://[^/\s:@]+:[^/\s@]+@|\b(?:gh[pousr]_|github_pat_|sk-)[a-zA-Z0-9_-]{20,}")
SKIP = {".git", "backups", "ansible-backups", "restic-repo", ".venv", "venv",
        ".ansible", "__pycache__", "node_modules", ".cache"}
ARCHIVE = (".tar", ".gz", ".zip", ".xz", ".bz2", ".7z", ".tgz", ".zst")

def file_mode(p):
    try:
        info = p.lstat()
        if not stat.S_ISREG(info.st_mode):
            return "not-regular"
        return format(stat.S_IMODE(info.st_mode), "04o")
    except FileNotFoundError:
        return "absent"
    except OSError:
        return "unknown"

def classify(text):
    vault = "$ANSIBLE_VAULT;" in text or "!vault" in text
    hits = 0
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith(("#", ";")):
            continue
        if MARKER.search(s):
            hits += 1
            continue
        for m in ASSIGN.finditer(s):
            v = m.group(1).strip().strip("'\"")
            if not v or v.startswith(("#", "!vault", "$ANSIBLE_VAULT;", "{{", "${", "lookup(")):
                continue
            if v.lower() not in ("false", "true", "null", "none", "~"):
                hits += 1
    return hits, vault

def local_scan(base):
    counts = dict(scanned=0, review_files=0, review_matches=0, vault_files=0,
                  env_files=0, vault_password_files=0, skipped=0, unreadable=0)
    def inaccessible(_):
        counts["unreadable"] += 1
    for folder, dirs, files in os.walk(base, followlinks=False, onerror=inaccessible):
        for d in list(dirs):
            if d in SKIP or (Path(folder) / d).is_symlink():
                dirs.remove(d)
                counts["skipped"] += 1
        for name in files:
            p = Path(folder) / name
            if name.startswith(".env") or name.endswith(".env"):
                counts["env_files"] += 1
            if name.startswith((".vault_pass", ".vault-pass", "vault_pass", "vault-pass")):
                counts["vault_password_files"] += 1
                continue
            try:
                info = p.lstat()
                if (not stat.S_ISREG(info.st_mode) or info.st_size > 2_000_000
                        or name.lower().endswith(ARCHIVE)):
                    counts["skipped"] += 1
                    continue
                with p.open("rb") as f:
                    data = f.read(2_000_001)
                if len(data) > 2_000_000 or b"\0" in data:
                    counts["skipped"] += 1
                    continue
                hits, vault = classify(data.decode("utf-8", "replace"))
                counts["scanned"] += 1
                counts["review_files"] += int(hits > 0)
                counts["review_matches"] += hits
                counts["vault_files"] += int(vault)
            except OSError:
                counts["unreadable"] += 1
    return counts

# This code runs on kuma-homepage. Query only the live config mount, read the
# two widget field types locally on that host, and stat the env file. Do not
# read its contents or return services.yaml, raw Docker data or exception text.
PROBE = r"""
from pathlib import Path
import re, stat, subprocess
base = Path('/opt/homepage-docker/app')
def mode(p):
    try:
        st = p.lstat()
        return format(stat.S_IMODE(st.st_mode), '04o') if stat.S_ISREG(st.st_mode) else 'unknown'
    except FileNotFoundError:
        return 'absent'
    except OSError:
        return 'unknown'

def widget(lines, app, key):
    # Only recognize the simple indented widget mappings used by this lab.
    found = []
    for i, line in enumerate(lines):
        if not re.fullmatch(r' *widget:\s*(?:#.*)?', line):
            continue
        indent = len(line) - len(line.lstrip())
        fields = {}
        depth = None
        for item in lines[i+1:]:
            if not item.strip() or item.lstrip().startswith('#'):
                continue
            width = len(item) - len(item.lstrip())
            if width <= indent:
                break
            if depth is None:
                depth = width
            if width != depth:
                continue
            k, sep, val = item.strip().partition(':')
            if sep:
                fields.setdefault(k, []).append(re.split(r'\s+#', val.strip(), 1)[0].strip().strip(chr(39)+chr(34)))
        if fields.get('type') == [app]:
            found.append(fields.get(key, []))
    if not found:
        return 'unrecognized'
    if len(found) != 1 or len(found[0]) > 1:
        return 'ambiguous'
    if not found[0]:
        return 'missing'
    v = found[0][0]
    if v.lower() in ('', 'null', '~'):
        return 'empty'
    prefix = chr(123)*2
    if v.startswith(prefix) and v.endswith(chr(125)*2):
        ref = v[2:-2].strip()
        if re.fullmatch(r'HOMEPAGE_FILE_[A-Za-z0-9_]+',ref):
            return 'file-reference'
        if re.fullmatch(r'HOMEPAGE_VAR_[A-Za-z0-9_]+',ref):
            return 'variable-reference'
        return 'other-reference'
    if v[0] in '|>*!&$%[{' or v.upper().startswith(('YOUR_', 'REPLACE_')):
        return 'review'
    return 'literal-candidate'

def mount():
    try:
        fmt = chr(123)*2 + 'json .Mounts' + chr(125)*2
        import json
        data = subprocess.check_output(['docker','inspect','--type','container','--format',fmt,'homepage'],
                                       stderr=subprocess.DEVNULL,timeout=10)
        paths = [m.get('Source') for m in json.loads(data) if m.get('Destination') == '/app/config']
        return 'expected' if paths == [str(base/'config')] else 'mismatch'
    except Exception:
        return 'unknown'

def audit():
    state = mount()
    if state != 'expected' or base.resolve() != base or (base/'config').is_symlink():
        print('P2CHECK',state,'unknown','unknown','unknown','unknown')
        return
    p = base/'config/services.yaml'
    sm = mode(p)
    values = ['unknown','unknown']
    if sm.isdigit() and p.stat().st_size <= 1000000:
        lines = p.read_text(encoding='utf-8').splitlines()
        values = [widget(lines,'proxmox','password'),widget(lines,'truenas','key')]
    print('P2CHECK',state,sm,mode(base/'homepage.env'),*values)
try:
    audit()
except Exception:
    print('P2CHECK unknown unknown unknown unknown unknown')
"""

def read_result(out):
    mode = r"(?:[0-7]{4}|absent|unknown)"
    kind = r"(?:unknown|unrecognized|ambiguous|missing|empty|file-reference|variable-reference|other-reference|review|literal-candidate)"
    matches = re.findall(r"P2CHECK (expected|mismatch|unknown) ("+mode+r") ("+mode+r") ("+kind+r") ("+kind+r")(?![a-zA-Z0-9_-])",out)
    return matches[0] if len(matches)==1 else None

def main():
    if (socket.gethostname().split('.')[0] != 'alma-mgmt' or
        pwd.getpwuid(os.getuid()).pw_name != 'izaman' or PROJECT.resolve()!=PROJECT or not PROJECT.is_dir()):
        sys.exit("Run as izaman on alma-mgmt without sudo, with the original project in place.")
    os.chdir(PROJECT)
    for f in ('ansible.cfg','inventory.ini'):
        if not file_mode(Path(f)).isdigit():
            sys.exit("Expected regular inventory.ini and ansible.cfg files. Stopped.")
    print("PHASE 2.1 / LOCAL PROJECT")
    print(" ".join(f"{k}={v}" for k,v in local_scan(PROJECT).items()))
    p = PROJECT/'playbooks/backup-configs.yml'
    same = file_mode(p).isdigit() and p.stat().st_size < 1000000 and hashlib.sha256(p.read_bytes()).hexdigest()==V5
    print("backup_playbook=" + ("matches-v5" if same else "different-or-missing"))
    print("alma_mgmt_key_mode=" + file_mode(Path('/home/izaman/.ssh/alma_mgmt')))
    print("PHASE 2.1 / KUMA-HOMEPAGE")
    exe = shutil.which('ansible')
    if not exe:
        sys.exit("Ansible unavailable. Check the pipx PATH.")
    env = os.environ.copy()
    env.update(ANSIBLE_CONFIG=str(PROJECT/'ansible.cfg'),ANSIBLE_NOCOLOR='1',
               ANSIBLE_HOST_KEY_CHECKING='True',ANSIBLE_LOG_PATH='/dev/null',
               ANSIBLE_RETRY_FILES_ENABLED='False',ANSIBLE_DEBUG='False',
               ANSIBLE_LOAD_CALLBACK_PLUGINS='False',ANSIBLE_VERBOSITY='0')
    # The raw module may report changed even though all operations are reads.
    cmd = [exe,'kuma-homepage','-i','inventory.ini','--limit','kuma-homepage',
           '-b','-m','ansible.builtin.raw','-a',"python3 -I -B - <<'PHASETWO'\n"+PROBE+"\nPHASETWO"]
    try:
        result = subprocess.run(cmd,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                     stderr=subprocess.DEVNULL,timeout=65,text=True,errors='replace')
    except subprocess.TimeoutExpired:
        sys.exit("Homepage check timed out. No remote result.")
    values = read_result(result.stdout) if result.returncode==0 else None
    if not values:
        sys.exit("No validated Homepage result. Check inventory, SSH, sudo and Python access.")
    print(" ".join(f"{k}={v}" for k,v in zip(['mount','services_mode','env_mode','proxmox','truenas'],values)))
    if values[0]!='expected' or 'unknown' in values:
        sys.exit("Incomplete Homepage check. Confirm the container name and mount before proceeding.")

if __name__ == '__main__':
    try:
        main()
    except (OSError,ValueError,KeyError):
        sys.exit("Incomplete local check. Confirm project files and permissions.")
