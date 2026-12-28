#!/usr/bin/env python3
"""Ansible Configuration Revamp 4.3. Run as izaman on Alma-MGMT.
plan checks the local inputs, syntax and target list. preview also runs read-only
probes on the three K3s nodes and requests the public Jellyfin health endpoint.
No install, repair, drain, package update or reboot mode. A single point-in-time
sample cannot establish etcd membership, failover success or media readability.
"""
import argparse
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import signal
import socket
import stat
import subprocess
import tempfile

ROOT = Path('/home/izaman/homelab/ansible')
GROUP = 'jellyfin_k3s_cluster'
NODES = {
    'jellyfin': ('jellyfin-main', '192.168.1.240'),
    'jellyfin-k3s': ('jellyfin-failover', '192.168.1.243'),
    'jellyfin-k3s-ctrl-plane': ('jellyfin-k3s-control-plane', '192.168.1.244'),
}
PINS = {
    'inventory.ini': '2dbf598c2f948d56cce3c953e381f73f44a97121dffe22dc0859e7ddb3682378',
    'playbooks/update-apt.yml': '353ebdb645eb0f5d92f23f2954c8c5b72b7418e71613ee2b72bfa35e0e534740',
    'playbooks/reboot-vms.yml': 'a08590e5cd286f081a5436572839ac6f2bc8a30f2ffdc24db748f77e5092cb03',
    'playbooks/check-services.yml': '71bcc5cf632175f4dd609e9f610f726e445f71c7c85bd4702457da2bce43977b',
}
# Remote Python only emits a fixed status. No Kubernetes objects are returned.
PROBE = r'''
import json, re, subprocess, sys
from pathlib import Path

def need(test):
    if not test:
        raise ValueError()

def command(*argv):
    return subprocess.run(argv, check=True, timeout=12, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout.strip()

def kube(*args):
    return command("k3s", "kubectl", "--request-timeout=8s", "get", *args)

def get(*args):
    return json.loads(kube(*args, "-o", "json"))

def active(obj):
    return not obj["metadata"].get("deletionTimestamp")

def condition(obj, key, wanted):
    values = [c["status"] for c in obj["status"]["conditions"] if c["type"] == key]
    return values == [wanted]

def mounted():
    for row in Path("/proc/1/mountinfo").read_text().splitlines():
        before, _, after = row.partition(" - ")
        if before.split()[4] == "/media/Network" and after.split()[:2] == ["cifs", "//192.168.1.253/samba"]:
            return True
    return False

def probe(alias, nodes):
    global stage
    control = "jellyfin-k3s-ctrl-plane"
    storage = {v[0] for k, v in nodes.items() if k != control}
    stage = "SERVICE"
    need(command("systemctl", "is-active", "k3s") == b"active")
    stage = "API"
    need(kube("--raw=/readyz") == b"ok")
    if alias != control:
        stage = "MOUNT"
        need(mounted())
        return "MOUNT_OK"
    stage = "NODES"
    items = get("nodes")["items"]
    expected = dict(nodes.values())
    need(len(items) == 3 and {i["metadata"]["name"] for i in items} == set(expected))
    for obj in items:
        name = obj["metadata"]["name"]
        need(active(obj) and condition(obj, "Ready", "True"))
        need(expected[name] in [a["address"] for a in obj["status"]["addresses"] if a["type"] == "InternalIP"])
        need(not obj["spec"].get("unschedulable", False))
        for pressure in ("DiskPressure", "MemoryPressure", "PIDPressure"):
            need(condition(obj, pressure, "False"))
        labels = obj["metadata"]["labels"]
        need(all("node-role.kubernetes.io/"+role in labels for role in ("control-plane", "etcd")))
        need((labels.get("jellyfin-capable") == "true") == (name in storage))
        blocking = [t for t in obj["spec"].get("taints", []) if t["effect"] in ("NoSchedule", "NoExecute")]
        if name in storage:
            need(not blocking)
        else:
            need(any(t["key"] == "dedicated" and t.get("value") == "control-plane"
                     and t["effect"] == "NoSchedule" for t in blocking))

    stage = "DEPLOYMENT"
    dep = get("deployment", "jellyfin", "-n", "media")
    st = dep["status"]
    need(active(dep) and dep["spec"]["replicas"] == 1 and not dep["spec"].get("paused"))
    need(st["observedGeneration"] == dep["metadata"]["generation"])
    need(all(st[k] == 1 for k in ("replicas", "updatedReplicas", "readyReplicas", "availableReplicas")))
    need(st.get("unavailableReplicas", 0) == 0)
    stage = "POD"
    pods = get("pods", "-n", "media", "-l", "app=jellyfin")["items"]
    need(len(pods) == 1)
    pod = pods[0]
    need(active(pod) and pod["status"]["phase"] == "Running" and condition(pod, "Ready", "True"))
    host = pod["spec"]["nodeName"]
    need(host in storage)
    need(any(v.get("persistentVolumeClaim", {}).get("claimName") == "jellyfin-state"
             for v in pod["spec"]["volumes"]))
    stage = "PVC"
    pvc = get("pvc", "jellyfin-state", "-n", "media")
    need(active(pvc) and pvc["status"]["phase"] == "Bound")
    vol = pvc["spec"]["volumeName"]
    need(re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,252}", vol))
    stage = "VOLUME"
    volume = get("volumes.longhorn.io", vol, "-n", "longhorn-system")
    status = volume["status"]
    need(active(volume) and volume["spec"]["numberOfReplicas"] == 2)
    need(status["state"] == "attached" and status["robustness"] == "healthy")
    need(status["currentNodeID"] == host)
    stage = "REPLICAS"
    replicas = get("replicas.longhorn.io", "-n", "longhorn-system")["items"]
    copies = [r for r in replicas if r["spec"].get("volumeName") == vol]
    need(len(copies) == 2 and {r["spec"]["nodeID"] for r in copies} == storage)
    for r in copies:
        need(active(r) and r["status"]["currentState"] == "running")
        need(not r["spec"].get("failedAt") and r["spec"].get("healthyAt"))
    return "MAIN_OK" if host == "jellyfin-main" else "FAILOVER_OK"

stage = "PROBE"
try:
    print(probe(alias, nodes))
except Exception:
    print("BLOCK_" + stage)
    sys.exit(1)
'''

def need(ok, reason):
    if not ok:
        raise SystemExit('STOP: ' + reason)

def local_inputs():
    need(os.geteuid() == os.getuid() != 0 and pwd.getpwuid(os.getuid()).pw_name == 'izaman'
         and socket.gethostname().split('.')[0] == 'alma-mgmt', 'Run as izaman on Alma-MGMT without sudo.')
    for path in (ROOT, ROOT/'playbooks'):
        s = path.lstat()
        need(path.resolve()==path and stat.S_ISDIR(s.st_mode) and s.st_uid==os.getuid()
             and not s.st_mode & 0o022, 'Review project directory permissions.')
    for name, digest in PINS.items():
        path = ROOT/name
        st = path.lstat()
        need(stat.S_ISREG(st.st_mode) and st.st_uid==os.getuid() and not st.st_mode & 0o022
             and st.st_nlink==1, 'Review permissions or links on '+name)
        data = path.read_bytes()
        need(hashlib.sha256(data).hexdigest() == digest, 'Unexpected Phase 4.2 input: '+name)
        if name == 'inventory.ini':
            inventory = data
    return inventory

CONFIG = """[defaults]
host_key_checking = True
retry_files_enabled = False
stdout_callback = default
timeout = 12
forks = 3
[ssh_connection]
ssh_args = -o ControlMaster=no -o ControlPath=none -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/home/izaman/.ssh/known_hosts_ansible -o ConnectTimeout=10 -o ConnectionAttempts=1 -o ServerAliveInterval=10 -o ServerAliveCountMax=2
"""

def playbook():
    # All remote code and aliases are constants. Use raw to avoid remote module files.
    tasks = []
    allowed = ['MAIN_OK', 'FAILOVER_OK', 'MOUNT_OK'] + ['BLOCK_'+s for s in
              'SERVICE API MOUNT NODES DEPLOYMENT POD PVC VOLUME REPLICAS PROBE'.split()]
    for alias in NODES:
        script = 'alias = '+repr(alias)+'\nnodes = '+repr(NODES)+'\n'+PROBE
        compile(script, '<probe>', 'exec')
        need(not any(x in script for x in ('{{','{%','{#')), 'Unexpected template syntax.')
        cmd = "/usr/bin/timeout -k 3s 110s /usr/bin/python3 -I -B - <<'K3S43'\n"+script+"\nK3S43\n"
        tag = 'result'+str(len(tasks))
        tasks.append({'name':'Check '+alias, 'when':"inventory_hostname == '"+alias+"'",
                      'ansible.builtin.raw':cmd, 'register':tag, 'changed_when':False,
                      'failed_when':False, 'no_log':True, 'diff':False})
        filtered = ('{{ ('+tag+'.stdout | trim) if ('+tag+'.stdout | trim) in '
                    +repr(allowed)+' else "UNKNOWN" }}')
        tasks.append({'name':'Return check category for '+alias, 'when':"inventory_hostname == '"+alias+"'",
                      'ansible.builtin.debug':{'msg': 'K43 '+alias+' {{ '+tag+'.rc }} '+filtered}})
    return [{'name':'Jellyfin K3s health sample','hosts':GROUP,'become':True,
             'gather_facts':False, 'tasks':tasks}]

def execute(cmd, d, env, timeout):
    proc = subprocess.Popen(cmd, cwd=d, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, start_new_session=True)
    try:
        output, _ = proc.communicate(timeout=timeout)
    except BaseException:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.communicate()
        raise
    return proc.returncode, output.decode('utf-8', errors='replace')

def report(rc, text):
    need(rc != 250, 'Ansible controller error. No valid health result.')
    errors = []
    for alias in NODES:
        matches = re.findall(r'"msg"\s*:\s*"K43 '+re.escape(alias)+r' ([0-9]+) ([A-Z_]+)"', text)
        if len(matches)!=1:
            errors.append(alias+' connection, sudo, timeout or incomplete output')
            continue
        code, state = matches[0]
        allowed = {'MAIN_OK','FAILOVER_OK'} if alias == 'jellyfin-k3s-ctrl-plane' else {'MOUNT_OK'}
        if code!='0' or state not in allowed:
            detail = state[6:] if state in {'BLOCK_'+s for s in
                      'SERVICE API MOUNT NODES DEPLOYMENT POD PVC VOLUME REPLICAS PROBE'.split()} else 'probe execution'
            errors.append(alias+' '+detail)
        elif state == 'MOUNT_OK':
            print('PASS:',alias,'K3s active, API ready, expected SMB mount registered.')
        else:
            print('PASS: control-plane K3s and API, three Ready servers, node and scheduling checks.')
            print('PASS: 1/1 Jellyfin on', 'jellyfin-main' if state=='MAIN_OK' else 'jellyfin-failover',
                  'with bound PVC, healthy attached volume and two running Longhorn replicas.')
    need(not errors and rc==0, ', '.join(errors) or 'Ansible did not complete successfully.')

def public_health():
    client = http.client.HTTPSConnection('jf.zaman-labs.dev', timeout=10)
    try:
        client.request('GET', '/health', headers={'Cache-Control':'no-cache', 'Connection':'close'})
        response = client.getresponse()
        need(response.status==200, 'Jellyfin /health HTTP '+str(response.status)+'. Check the proxy and application.')
        need(response.read(128).strip()==b'Healthy', 'Jellyfin /health returned an unexpected body.')
    finally:
        client.close()
    print('PASS: https://jf.zaman-labs.dev/health HTTP 200 Healthy.')

def run(mode):
    inventory = local_inputs()
    binary = shutil.which('ansible-playbook')
    need(binary, 'ansible-playbook is missing from PATH.')
    with tempfile.TemporaryDirectory(prefix='k3s43-') as tmp:
        d = Path(tmp)
        (d/'inventory.ini').write_bytes(inventory)
        (d/'ansible.cfg').write_text(CONFIG)
        (d/'probe.yml').write_text(json.dumps(playbook()))
        env = dict(PATH=os.environ['PATH'], HOME=str(Path.home()), LANG='C.UTF-8',
                   ANSIBLE_CONFIG=str(d/'ansible.cfg'), ANSIBLE_NOCOLOR='1', ANSIBLE_DEBUG='False',
                   ANSIBLE_INVENTORY_ENABLED='ini', ANSIBLE_LOCAL_TEMP=str(d/'tmp'))
        cmd = [binary,'-i','inventory.ini','probe.yml','--limit',','.join(NODES)]
        for flag in ('--syntax-check','--list-hosts'):
            rc, out = execute(cmd+[flag],d,env,60)
            need(rc==0, 'Local Ansible '+flag+' failed.')
        hosts = re.findall(r'^\s*hosts \(3\):[ \t]*\n((?:[ \t]+[\w.-]+[ \t]*\n?)+)',out,re.M)
        need(len(hosts)==1 and sorted(hosts[0].split())==sorted(NODES), 'Unexpected inventory targets.')
        print('PASS: Phase 4.2 inputs, syntax and exactly three Jellyfin hosts.',flush=True)
        if mode=='plan':
            print('PLAN OK. No remote connections. No files installed.')
            return
        need(mode=='preview' and local_inputs()==inventory, 'Unexpected mode or changed inventory.')
        lock = os.open(ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH|fcntl.LOCK_NB)
            except BlockingIOError:
                raise SystemExit('STOP: maintenance project lock is busy.')
            need(not os.path.lexists(ROOT.parent/'ansible-backups'/'.backup-active'), 'Backup lock present.')
            print('Read-only preview. Probing the three nodes and public Jellyfin health.',flush=True)
            report(*execute(cmd,d,env,160))
            public_health()
        finally:
            os.close(lock)
    print('PREVIEW OK. No updates, reboots, drains, repairs or project changes.')

if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=('plan','preview'),nargs='?',default='plan')
    opts=parser.parse_args()
    os.umask(0o077)
    try:
        run(opts.mode)
    except subprocess.TimeoutExpired:
        raise SystemExit('STOP: timed out waiting for Ansible. Health remains unverified.')
    except (OSError, http.client.HTTPException):
        raise SystemExit('STOP: local file, connection, TLS or HTTP error. Health remains unverified.')
