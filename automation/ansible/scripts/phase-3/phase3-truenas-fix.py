#!/usr/bin/env python3
"""Ansible Configuration Revamp 3.3, TrueNAS update safeguards for Alma-MGMT.

Use as izaman, between maintenance jobs. No sudo.
plan (default) checks the source and syntax locally, using temporary files.
preview runs only the read-only part of the candidate against truenas.
apply installs one playbook for subsequent maintenance. No play execution.
rollback restores Phase 2.4 from the private original if the installed file is unchanged.
Rollback cannot undo an OS update. Roll back in reverse order by phase.
"""
import argparse
import fcntl
import hashlib
import os
import pwd
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

BASE = Path('/home/izaman/homelab')
ROOT = BASE/'ansible'
FILE = ROOT/'playbooks/update-truenas.yml'
BACKUP = BASE/'ansible-originals/phase3-truenas'/FILE.name
OLD = 'ea0e6d6bf62f59d0ab2c59c1b3fdb7d41fdad53b6e0d025fb3fb3068dcd8ef85'
BROKEN = '51cc914d59446b40f126d638131455b71646c01166a02070bb1f41d3dde6ac72'
NEW = '6068d5112ff65afe3483ac014508b990c65282d0bacf3a45722afa6440c5c631'
PLAY = r"""---
- name: TrueNAS update maintenance
  hosts: truenas_servers
  gather_facts: false
  become: true
  serial: 1
  vars:
    truenas_apply_updates: false
    truenas_reboot_after_update: true
    truenas_reboot_timeout_seconds: 7200

    # Only a short summary leaves the NAS. Keep the raw results out of logs.
    tn_common_code: |
      import hashlib, json, re, subprocess, sys, uuid
      from pathlib import Path

      def call(method, *params):
          args = ["/usr/bin/midclt", "call", method] + [json.dumps(p) for p in params]
          return subprocess.check_output(args, timeout=60, text=True,
                                         stderr=subprocess.DEVNULL).strip()

      def query(method, *params):
          return json.loads(call(method, *params))

      def stop(reason):
          print(reason)
          sys.exit(0)

      def normalize(version):
          if not isinstance(version, str):
              stop("BAD_VERSION")
          v = re.sub(r"^TrueNAS-(?:SCALE-)?", "", version.strip())
          if not re.fullmatch(r"[0-9]+(?:[.][0-9]+)+(?:[-+][a-zA-Z0-9._-]+)?", v):
              stop("BAD_VERSION")
          return v

      def health():
          pools = query("pool.query")
          if not isinstance(pools, list) or not pools:
              stop("POOL_LIST_UNKNOWN")
          ids = []
          for pool in pools:
              if pool.get("status") != "ONLINE" or pool.get("healthy") is not True:
                  stop("POOL_UNHEALTHY")
              guid = str(pool.get("guid", ""))
              if not guid.isdigit() or guid in ids:
                  stop("POOL_ID_UNKNOWN")
              ids.append(guid)
          alerts = query("alert.list")
          if not isinstance(alerts, list):
              stop("ALERT_LIST_UNKNOWN")
          for alert in alerts:
              level = alert.get("level")
              if level in ("CRITICAL", "ALERT", "EMERGENCY"):
                  stop("CRITICAL_ALERT")
              if level not in ("INFO", "NOTICE", "WARNING"):
                  stop("ALERT_LEVEL_UNKNOWN")
          fingerprint = hashlib.sha256(",".join(sorted(ids)).encode()).hexdigest()
          return fingerprint, len(ids), len(alerts)

      def ready():
          return call("system.ready").lower() == "true"

    tn_inspect_code: |
      def probe():
          action = sys.argv[1]
          boot = str(uuid.UUID(Path("/proc/sys/kernel/random/boot_id").read_text().strip()))
          if not ready():
              stop("NOT_READY")
          current = normalize(call("system.version"))
          status = query("update.status")
          if status.get("code") != "NORMAL" or status.get("error") is not None:
              stop("STATUS_ERROR")
          detail = status.get("status")
          if not isinstance(detail, dict) or "new_version" not in detail:
              stop("STATUS_UNKNOWN")
          candidate = detail["new_version"]
          if candidate is not None and not isinstance(candidate, dict):
              stop("STATUS_UNKNOWN")
          target = normalize(candidate.get("version")) if candidate is not None else ""
          if target == current:
              stop("SAME_VERSION")
          fingerprint, count, alerts = health()
          jobs = query("core.get_jobs", [["method", "=", "update.run"]])
          if not isinstance(jobs, list) or any(j.get("state") not in
                  ("SUCCESS", "ABORTED", "FAILED") for j in jobs):
              stop("JOB_BUSY_OR_UNKNOWN")

          stop(json.dumps(dict(boot=boot, current=current, target=target,
                               pools=count, fingerprint=fingerprint, alerts=alerts)))


      try:
          probe()
      except Exception:
          stop("PROBE_ERROR")

    tn_submit_code: |
      def probe():
          action = sys.argv[1]
          boot = str(uuid.UUID(Path("/proc/sys/kernel/random/boot_id").read_text().strip()))
          if not ready():
              stop("NOT_READY")
          current = normalize(call("system.version"))
          status = query("update.status")
          if status.get("code") != "NORMAL" or status.get("error") is not None:
              stop("STATUS_ERROR")
          detail = status.get("status")
          if not isinstance(detail, dict) or "new_version" not in detail:
              stop("STATUS_UNKNOWN")
          candidate = detail["new_version"]
          if candidate is not None and not isinstance(candidate, dict):
              stop("STATUS_UNKNOWN")
          target = normalize(candidate.get("version")) if candidate is not None else ""
          if target == current:
              stop("SAME_VERSION")
          fingerprint, count, alerts = health()
          jobs = query("core.get_jobs", [["method", "=", "update.run"]])
          if not isinstance(jobs, list) or any(j.get("state") not in
                  ("SUCCESS", "ABORTED", "FAILED") for j in jobs):
              stop("JOB_BUSY_OR_UNKNOWN")
          if action != "submit" or not target or sys.argv[2:6] != [boot, current, target, fingerprint]:
              stop("STATE_CHANGED")
          if sys.argv[6:] not in (["yes"], ["no"]):
              stop("BAD_POLICY")
          job = query("update.run", {"reboot": sys.argv[6] == "yes", "version": candidate["version"]})
          if isinstance(job, dict):
              job = job.get("job_id")
          if type(job) is not int or job < 1:
              stop("SUBMISSION_UNKNOWN")
          stop(str(job))

      try:
          probe()
      except Exception:
          stop("PROBE_ERROR")

    tn_watch_code: |
      def probe():
          action = sys.argv[1]
          boot = str(uuid.UUID(Path("/proc/sys/kernel/random/boot_id").read_text().strip()))

          old, version, fingerprint, job, reboot = sys.argv[2:]
          if boot != old:
              if not ready():
                  stop("WAIT")
              if normalize(call("system.version")) != version:
                  stop("VERSION_MISMATCH")
              if health()[0] != fingerprint:
                  stop("POOL_SET_CHANGED")
              stop("VERIFIED" if reboot == "yes" else "UNEXPECTED_REBOOT")
          rows = query("core.get_jobs", [["id", "=", int(job)]])
          if len(rows) != 1 or rows[0].get("method") != "update.run":
              stop("JOB_UNKNOWN")
          state = rows[0].get("state")
          if state in ("FAILED", "ABORTED"):
              stop("JOB_FAILED")
          if state == "SUCCESS":
              stop("WAIT" if reboot == "yes" else "STAGED")
          stop("WAIT" if state in ("WAITING", "RUNNING") else "JOB_UNKNOWN")


      try:
          probe()
      except Exception:
          stop("PROBE_ERROR")

  tasks:
    - name: Require the expected single remote target and supported Ansible
      ansible.builtin.assert:
        that:
          - ansible_version.full is version('2.18', '>=')
          - ansible_play_hosts_all == ['truenas']
          - inventory_hostname == 'truenas'
          - ansible_connection | default('ssh') in ['ssh', 'paramiko', 'paramiko_ssh', 'smart']
          - (truenas_apply_updates | string | lower) in ['true', 'false']
          - (truenas_reboot_after_update | string | lower) in ['true', 'false']
          - 20 <= (truenas_reboot_timeout_seconds | int) <= 14400
        quiet: true

    - name: Wait for TrueNAS middleware to become ready
      ansible.builtin.raw: /usr/bin/midclt call system.ready
      check_mode: false
      register: tn_ready
      until: (tn_ready.stdout | default('') | trim | lower) == 'true'
      retries: 30
      delay: 10
      changed_when: false
      no_log: true
      diff: false

    - name: Check TrueNAS storage, alerts, update jobs and available release
      ansible.builtin.raw: |
        python3 -I -B - inspect <<'TN_PY'
        {{ tn_common_code }}
        {{ tn_inspect_code }}
        TN_PY
      register: tn_check
      failed_when: false
      check_mode: false
      changed_when: false
      no_log: true
      diff: false

    - name: Check the probe exit code without printing remote output
      ansible.builtin.assert:
        that: tn_check.rc | default(-1) == 0
        quiet: true
        fail_msg: >-
          TrueNAS probe failed rc={{ tn_check.rc | default(-1) | int }}
          category={{ 'python-syntax' if 'SyntaxError' in tn_err or 'IndentationError' in tn_err
          else 'command-length' if 'too long' in tn_err or 'too large' in tn_err
          else 'permission' if 'Permission denied' in tn_err
          else 'missing-command' if 'not found' in tn_err
          else 'remote-command' }}
      vars:
        tn_err: "{{ (tn_check.stderr | default('')) ~ (tn_check.stdout | default('')) }}"

    - name: Stop on an unsafe or indeterminate TrueNAS state
      ansible.builtin.assert:
        that: (tn_check.stdout | trim).startswith('{')
        fail_msg: >-
          TrueNAS preflight stopped ({{ (tn_check.stdout | trim) if
          (tn_check.stdout | trim) is match('^[A-Z_]{2,32}$') else 'UNKNOWN' }}).
          Check the NAS privately.
        quiet: true

    - name: Save the checked release and storage identity
      ansible.builtin.set_fact:
        tn_before: "{{ tn_check.stdout | trim | from_json }}"
        tn_reboot: "{{ 'yes' if truenas_reboot_after_update | bool else 'no' }}"
      no_log: true
      diff: false

    - name: Show TrueNAS update status
      ansible.builtin.debug:
        msg:
          - "Current TrueNAS version: TrueNAS-{{ tn_before.current }}"
          - "Available update: {{ tn_before.target or 'none' }}"
          - "Update available: {{ tn_before.target | length > 0 }}"
          - "Apply updates enabled: {{ (truenas_apply_updates | bool) and not ansible_check_mode }}"
          - "Reboot after update enabled: {{ truenas_reboot_after_update | bool }}"
          - "Healthy online pools: {{ tn_before.pools }}. Alerts: {{ tn_before.alerts }}."

    - name: Apply only the checked release when enabled
      when:
        - not ansible_check_mode
        - truenas_apply_updates | bool
        - tn_before.target | length > 0
      block:
        - name: Submit the job once without retrying an ambiguous response
          ansible.builtin.raw: |
            python3 -I -B - submit {{ tn_before.boot | quote }} {{ tn_before.current | quote }} {{ tn_before.target | quote }} {{ tn_before.fingerprint | quote }} {{ tn_reboot | quote }} <<'TN_PY'
            {{ tn_common_code }}
            {{ tn_submit_code }}
            TN_PY
          register: tn_start
          changed_when: (tn_start.stdout | trim) is match('^[1-9][0-9]*$')
          no_log: true
          diff: false

        - name: Require a valid job ID
          ansible.builtin.assert:
            that: (tn_start.stdout | trim) is match('^[1-9][0-9]*$')
            fail_msg: "No update job ID confirmed. Inspect TrueNAS jobs before any retry."
            quiet: true

        - name: Record a polling deadline on Alma-MGMT
          ansible.builtin.set_fact:
            tn_deadline: "{{ (now(utc=true, fmt='%s') | int) + (truenas_reboot_timeout_seconds | int) }}"

        - name: Poll the update job and verify recovery across SSH interruptions
          ansible.builtin.raw: |
            python3 -I -B - poll {{ tn_before.boot | quote }} {{ tn_before.target | quote }} {{ tn_before.fingerprint | quote }} {{ tn_start.stdout | trim | quote }} {{ tn_reboot | quote }} <<'TN_PY'
            {{ tn_common_code }}
            {{ tn_watch_code }}
            TN_PY
          register: tn_poll
          loop: "{{ range(0, (truenas_reboot_timeout_seconds | int) // 15 + 2) | list }}"
          loop_control:
            pause: 15
            break_when:
              - >-
                (tn_poll.skipped | default(false)) or
                (now(utc=true, fmt='%s') | int) >= (tn_deadline | default(0) | int) or
                (tn_poll.rc | default(1) == 0 and
                (tn_poll.stdout | default('') | trim) not in ['', 'WAIT', 'PROBE_ERROR'])
          changed_when: false
          ignore_unreachable: true
          failed_when: false
          no_log: true
          diff: false

        - name: Record the last verification result
          ansible.builtin.set_fact:
            tn_final: "{{ tn_poll.results | last }}"
          no_log: true

        - name: Fail on job errors, timeouts, missing reboot or failed checks
          ansible.builtin.assert:
            that:
              - tn_final.rc | default(1) == 0
              - (tn_final.stdout | default('') | trim) == ('VERIFIED' if tn_reboot == 'yes' else 'STAGED')
            fail_msg: >-
              TrueNAS update unverified
              ({{ (tn_final.stdout | default('') | trim) if (tn_final.stdout | default('') | trim)
              in ['JOB_FAILED','JOB_UNKNOWN','VERSION_MISMATCH','POOL_UNHEALTHY','POOL_SET_CHANGED',
              'CRITICAL_ALERT','UNEXPECTED_REBOOT','ALERT_LEVEL_UNKNOWN'] else 'TIMEOUT_OR_UNKNOWN' }}).
              Check the NAS privately before retrying.
            quiet: true

        - name: Confirm TrueNAS update result
          ansible.builtin.debug:
            msg: >-
              {{ 'TrueNAS final version: TrueNAS-' ~ tn_before.target ~ '. Reboot and storage verified.'
              if tn_reboot == 'yes' else 'Update job succeeded. Reboot disabled. Running version unverified.' }}
""".encode()

def require(ok, reason):
    if not ok:
        raise ValueError(reason)

def digest(data):
    return hashlib.sha256(data).hexdigest()

def directory(path, private=False):
    s = path.lstat()
    require(path.resolve()==path and stat.S_ISDIR(s.st_mode) and
            s.st_uid==os.getuid() and not s.st_mode & (0o077 if private else 0o022),
            'Review directory permissions and ownership: '+str(path))

def read(path):
    s = path.lstat()
    require(path.resolve()==path and stat.S_ISREG(s.st_mode) and s.st_nlink==1 and
            s.st_uid==os.getuid() and not s.st_mode & 0o7022 and s.st_size < 500000,
            'Review file permissions or type: '+str(path))
    return path.read_bytes()

def verify_and_preview(preview):
    with tempfile.TemporaryDirectory(prefix='truenas33-') as d:
        tmp = Path(d)
        play = tmp/FILE.name
        play.write_bytes(PLAY)
        config = tmp/'ansible.cfg'
        config.write_text('[defaults]\nretry_files_enabled = False\n')
        inventory = tmp/'inventory.ini'
        inventory.write_text('[truenas_servers]\ntruenas\n')
        env = {k:v for k,v in os.environ.items() if not k.startswith('ANSIBLE_')}
        env.update(ANSIBLE_CONFIG=str(config), ANSIBLE_NOCOLOR='1',
                   ANSIBLE_LOCAL_TEMP=str(tmp/'local'),ANSIBLE_DEBUG='False',
                   ANSIBLE_HOST_KEY_CHECKING='True')
        subprocess.run(['ansible-playbook','--syntax-check','-i',str(inventory),str(play)],
                       check=True,env=env,cwd=d,timeout=90)
        print('Syntax OK. Checked the full proposed playbook locally.',flush=True)
        if not preview:
            return
        for f in ('ansible.cfg','inventory.ini'):
            require(read(ROOT/f), 'Missing or empty '+f)
        env['ANSIBLE_CONFIG'] = str(ROOT/'ansible.cfg')
        print('Read-only preview on truenas. Exact playbook, --check, both update flags disabled.',flush=True)
        result = subprocess.run(['ansible-playbook','-i',str(ROOT/'inventory.ini'),str(play),
                    '--limit','truenas','--check','-e','truenas_apply_updates=false',
                    '-e','truenas_reboot_after_update=false'],env=env,cwd=ROOT,
                    stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=600)
        text = result.stdout.decode(errors='replace')
        import re
        failure = re.search(r'TrueNAS probe failed rc=-?[0-9]+ category=[a-z-]+', text)
        if failure:
            print(failure.group())
        for line in text.splitlines():
            if any(k in line for k in ('Current TrueNAS version:', 'Available update:',
                    'Update available:', 'Healthy online pools:', 'TrueNAS preflight stopped (',
                    'changed=0')):
                print(line.strip()[:180])
        require(result.returncode==0 and 'Healthy online pools:' in text and 'changed=0' in text,
                'Preview did not verify. Check the inventory, NAS health and Ansible version privately.')
        print('PREVIEW OK. No update or reboot requested. No project files changed.')

def saved(current,create):
    if create:
        for path in (BACKUP.parent.parent, BACKUP.parent):
            path.mkdir(mode=0o700, exist_ok=True)
            directory(path,True)
        if not os.path.lexists(BACKUP):
            require(digest(current)==OLD,'Original unavailable.')
            with BACKUP.open('xb') as f:
                f.write(current)
                f.flush()
                os.fsync(f.fileno())
    for p in (BACKUP.parent.parent, BACKUP.parent):
        directory(p,True)
    original = read(BACKUP)
    require(not BACKUP.stat().st_mode & 0o077 and digest(original)==OLD,'Invalid backup.')
    return original

def replace(before,after):
    st = FILE.stat()
    fd,name = tempfile.mkstemp(dir=FILE.parent,prefix='.tn33-')
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(after)
            f.flush()
            if os.fstat(fd).st_gid!=st.st_gid:
                os.fchown(fd,-1,st.st_gid)
            shutil.copystat(FILE,name,follow_symlinks=False)
            os.utime(name,None)
            if 'security.selinux' in os.listxattr(FILE):
                require(os.getxattr(name,'security.selinux')==os.getxattr(FILE,'security.selinux'),
                        'Unexpected SELinux label.')
            os.fsync(fd)
        require(read(Path(name))==after and read(FILE)==before, 'Concurrent edit or staging failure.')
        os.replace(name,FILE)
        require(read(FILE)==after,'Review installed file and private backup. Readback failed.')
    finally:
        Path(name).unlink(missing_ok=True)

def operate(mode):
    current=read(FILE)
    require(digest(PLAY)==NEW,'Installer content changed. Download the original file again.')
    require(digest(current) in (OLD,BROKEN,NEW),'Unrecognized update-truenas.yml. No overwrite.')
    active=current==PLAY
    print('Live playbook matches '+('Phase 3.3.' if active else ('first Phase 3.3 release.' if digest(current)==BROKEN else 'Phase 2.4.')),flush=True)
    if mode=='rollback':
        if digest(current)!=OLD:
            replace(current,saved(current,False))
        print('Phase 2.4 playbook in place. No host contacted.')
        return
    verify_and_preview(mode=='preview')
    if mode=='plan':
        print('PLAN OK. Only playbooks/update-truenas.yml is in scope. No hosts contacted.')
    elif mode=='apply':
        saved(current,digest(current)==OLD)
        if not active:
            replace(current,PLAY)
        print('Verified Phase 3.3.1. No hosts contacted. Private original:', BACKUP)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('mode',nargs='?',default='plan',choices=['plan','preview','apply','rollback'])
    args=ap.parse_args()
    require(os.getuid()==os.geteuid()!=0 and pwd.getpwuid(os.getuid()).pw_name=='izaman'
            and socket.gethostname().split('.')[0]=='alma-mgmt','Use izaman on Alma-MGMT without sudo.')
    os.umask(0o077)
    for p in (BASE, ROOT, FILE.parent):
        directory(p)
    fd=os.open(ROOT,os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        operate(args.mode)
    finally:
        os.close(fd)

if __name__=='__main__':
    try:
        main()
    except (ValueError,OSError,subprocess.SubprocessError) as e:
        sys.exit('Stopped. '+str(e))
