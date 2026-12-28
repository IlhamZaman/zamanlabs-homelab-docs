#!/usr/bin/env python3
"""Ansible Configuration Revamp 4.4.3. Run as izaman on Alma-MGMT.
plan (default): local validation and simulated recovery failures.
test-stop: read-only checks, one APT simulation, then inject an unhealthy result
on the controller. Actual probe failures are never counted as injected failures.
preview: one cached-index simulation per host, each followed by cluster checks.
The package change candidate is for syntax/target review only. No apply mode.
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
    'jellyfin-k3s-main': ('jellyfin-main', '192.168.1.240'),
    'jellyfin-k3s-failover': ('jellyfin-failover', '192.168.1.243'),
    'jellyfin-k3s-control-plane': ('jellyfin-k3s-control-plane', '192.168.1.244'),
}
PINS = {
    'inventory.ini': '5c86202886f0b41d0f08624d84110e344f2f948f0952089b9d7761149e70af85',
    'playbooks/update-apt.yml': 'b0e1f4df8c8a97c8e2f2a2b97ec6492b212c28b0bf8f7d0ba44ee51d0b65f659',
    'playbooks/reboot-vms.yml': 'b1eb049b1e7665a4b73241658e8208b5e2aa13273c531e481ff72bd5cb594129',
    'playbooks/check-services.yml': '029c2bbd837783a2f549375d344f643e0f1f0a17acecbe9c749660f54fe2a41c',
}
PINS.update({'playbooks/maintenance-linux.yml': '92803cfdc8cd3ee00705770cc5da8b10b1a6a2c5461706a609fd55874afe3e9a', 'playbooks/maintenance-nas.yml': 'f4223b3f6fedfbd388d688e60b8979fbcbff7be481bbee4be135afbe6f1c740e', 'playbooks/maintenance-backup.yml': '6a5ca60a5636ddebdbb0f49e1065d67df369d77367f7addeff58ae536f98c650'})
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

import ssl, http.client, hashlib
from urllib.parse import urlsplit

# Only allow the two known K3s loopback listeners. Never follow redirects or
# send the client certificate to an address read from the config file.
def ports(text):
    def read_setting(key, required):
        lines = [s for s in text.splitlines() if s.strip().startswith(key+":")]
        if not lines and not required:
            return []
        need(len(lines)==1)
        value=lines[0].split(":",1)[1].strip()
        if value.startswith(('"',"'")):
            need(value[-1]==value[0])
            value=value[1:-1]
        return [item.strip() for item in value.split(",") if item.strip()]
    need("https://127.0.0.1:2379" in read_setting("listen-client-urls",True))
    http_urls = read_setting("listen-client-http-urls",False)
    if not http_urls:
        return 2379
    need(http_urls==["https://127.0.0.1:2382"])
    return 2382

def positive(obj,*keys):
    values = [obj[k] for k in keys if k in obj]
    need(len(values)==1 and type(values[0]) in (int,str) and str(values[0]).isdigit())
    number = int(values[0])
    need(0 < number < 2**64)
    return number

def etcd_view(alias, nodes, status, listing):
    h = status["header"]
    cluster = positive(h,"cluster_id","clusterId")
    local = positive(h,"member_id","memberId")
    leader = positive(status,"leader")
    need(not status.get("errors") and status.get("isLearner",False) is False)
    need(cluster == positive(listing["header"],"cluster_id","clusterId"))
    members = listing["members"]
    need(len(members) == 3)
    peers = {}
    for m in members:
        need(m["name"] and m.get("isLearner",False) is False and len(m["peerURLs"])==1)
        addr = urlsplit(m["peerURLs"][0])
        need(addr.scheme == "https" and addr.port == 2380)
        peers[addr.hostname] = positive(m,"ID","id")
    need(set(peers) == {v[1] for v in nodes.values()} and len(set(peers.values())) == 3)
    need(local == peers[nodes[alias][1]] and leader in peers.values())
    return hashlib.sha256(json.dumps([cluster,leader,sorted(peers.items())]).encode()).hexdigest()

def reason(error):
    if isinstance(error,ssl.SSLCertVerificationError):
        return "CERT_" + str(error.verify_code) if type(getattr(error,"verify_code",None)) == int else "CERT"
    if isinstance(error,ssl.SSLError): return "TLS"
    if isinstance(error,ConnectionRefusedError): return "REFUSED"
    if isinstance(error,TimeoutError) or isinstance(error,subprocess.TimeoutExpired): return "TIMEOUT"
    if isinstance(error,ConnectionError): return "DISCONNECTED"
    if isinstance(error,http.client.HTTPException): return "PROTOCOL"
    if isinstance(error,FileNotFoundError): return "MISSING"
    if isinstance(error,PermissionError): return "PERMISSION"
    if isinstance(error,json.JSONDecodeError): return "INVALID_JSON"
    if isinstance(error,subprocess.CalledProcessError): return "COMMAND_FAILED"
    if isinstance(error,OSError): return "IO"
    return "UNEXPECTED"

def etcd(alias, nodes):
    global stage, endpoint
    stage = "ETCD_CONFIG"
    endpoint = str(ports(Path("/var/lib/rancher/k3s/server/db/etcd/config").read_text()))
    stage = "ETCD_TLS"
    base = Path("/var/lib/rancher/k3s/server/tls/etcd")
    ca, cert, key = [str(base/f) for f in ("server-ca.crt","client.crt","client.key")]
    ctx = ssl.create_default_context(cafile=ca)
    ctx.load_cert_chain(cert,key)
    def request(path, data=None):
        global stage
        c = http.client.HTTPSConnection("127.0.0.1",int(endpoint),timeout=6,context=ctx)
        try:
            headers = {} if data is None else {"Content-Type":"application/json"}
            c.request("GET" if data is None else "POST",path,body=data,headers=headers)
            r = c.getresponse()
            if r.status != 200:
                stage += "_HTTP_" + str(r.status)
                raise ValueError()
            body = r.read(65537)
            need(len(body)<=65536)
            return body
        finally:
            c.close()
    stage = "ETCD_HEALTH"
    health = json.loads(request("/health"))["health"]
    if health is not True and health != "true":
        stage = "ETCD_HEALTH_NEGATIVE"
        raise ValueError()
    stage = "ETCD_READY"
    ready = request("/readyz?verbose")
    need(b"[+]linearizable_read ok" in ready.splitlines() and b"[-]" not in ready)
    tool = next((p for p in ("/usr/bin/etcdctl","/usr/local/bin/etcdctl") if Path(p).is_file()),None)
    if tool:
        stage = "ETCD_CLI_STATUS_2379"
        argv = [tool,"--endpoints=https://127.0.0.1:2379","--cacert="+ca,"--cert="+cert,
                "--key="+key,"--command-timeout=6s","--write-out=json"]
        status = json.loads(command(*argv,"endpoint","status"))[0]["Status"]
        stage = "ETCD_CLI_LIST_2379"
        listing = json.loads(command(*argv,"member","list"))
    else:
        stage = "ETCD_GATEWAY_STATUS"
        status = json.loads(request("/v3/maintenance/status", b"{}"))
        stage = "ETCD_GATEWAY_LIST"
        listing = json.loads(request("/v3/cluster/member/list", b'{"linearizable":true}'))
    stage = "ETCD_MEMBERS"
    return etcd_view(alias,nodes,status,listing)

def probe(alias, nodes):
    global stage
    control = "jellyfin-k3s-control-plane"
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
endpoint = "NA"
try:
    state = "ETCD_OK" if diagnostic else probe(alias, nodes)
    digest = etcd(alias, nodes)
    print(state + ":" + endpoint + ":" + digest)
except Exception as error:
    if stage.startswith("ETCD_") and "_HTTP_" not in stage and not stage.endswith("_NEGATIVE"):
        stage += "_" + reason(error)
    print("BLOCK_" + stage + ":" + endpoint)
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
        need(hashlib.sha256(data).hexdigest() == digest, 'Unexpected Phase 4.4.2 input: '+name)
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

def playbook(diagnostic=False):
    # All remote code and aliases are constants. Use raw to avoid remote module files.
    tasks = []
    token = r"^((ETCD_OK|MAIN_OK|FAILOVER_OK|MOUNT_OK):(2379|2382):[a-f0-9]{64}|BLOCK_[A-Z0-9_]{1,80}:(NA|2379|2382))$"
    for alias in NODES:
        script = 'diagnostic = '+repr(diagnostic)+'\nalias = '+repr(alias)+'\nnodes = '+repr(NODES)+'\n'+PROBE
        compile(script, '<probe>', 'exec')
        need(not any(x in script for x in ('{{','{%','{#')), 'Unexpected template syntax.')
        cmd = "/usr/bin/timeout -k 3s 145s /usr/bin/python3 -I -B - <<'K3S44'\n"+script+"\nK3S44\n"
        tag = 'result'+str(len(tasks))
        tasks.append({'name':'Check '+alias, 'when':"inventory_hostname == '"+alias+"'",
                      'ansible.builtin.raw':cmd, 'register':tag, 'changed_when':False,
                      'failed_when':False, 'no_log':True, 'diff':False})
        filtered = ('{{ ('+tag+'.stdout | trim) if ('+tag+'.stdout | trim) is match("'+token+'") else "UNKNOWN" }}')
        tasks.append({'name':'Return check category for '+alias, 'when':"inventory_hostname == '"+alias+"'",
                      'ansible.builtin.debug':{'msg': 'K44 '+alias+' {{ '+tag+'.rc }} '+filtered}})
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

def report(rc, text, diagnostic=False):
    need(rc != 250, 'Ansible controller error. No valid health result.')
    errors, views, active = [], set(), None
    for alias in NODES:
        matches = re.findall(r'"msg"\s*:\s*"K44 '+re.escape(alias)+r' ([0-9]+) ([A-Z0-9_]{1,86}):(NA|2379|2382)(?::([0-9a-f]{64}))?"', text)
        if len(matches)!=1:
            errors.append(alias+' connection, sudo, timeout or incomplete output')
            continue
        code, state, port, fingerprint = matches[0]
        views.add(fingerprint)
        allowed = {'MAIN_OK','FAILOVER_OK'} if alias == 'jellyfin-k3s-control-plane' else {'MOUNT_OK'}
        if diagnostic:
            allowed={'ETCD_OK'}
        if code!='0' or state not in allowed or port=='NA' or not fingerprint:
            detail=state.removeprefix('BLOCK_') if state.startswith('BLOCK_') else 'probe execution'
            errors.append(alias+' [HTTP listener '+port+'] '+detail)
            continue
        print('PASS:',alias,'etcd HTTPS on loopback port',port,'health, readiness and membership.')
        if diagnostic:
            continue
        if state == 'MOUNT_OK':
            print('PASS:',alias,'K3s active, API ready, expected SMB mount registered.')
        else:
            active = 'jellyfin-k3s-main' if state=='MAIN_OK' else 'jellyfin-k3s-failover'
            print('PASS: control-plane K3s and API, three Ready servers, node and scheduling checks.')
            print('PASS: 1/1 Jellyfin on', 'jellyfin-main' if state=='MAIN_OK' else 'jellyfin-failover',
                  'with bound PVC, healthy attached volume and two running Longhorn replicas.')
    need(not errors and rc==0, ', '.join(errors) or 'Ansible did not complete successfully.')

    need(len(views)==1 and '' not in views, 'etcd membership or leader disagreement. Recheck before proceeding.')
    print('PASS: three healthy etcd voters, consistent cluster and leader, linearizable reads.')
    return active, views.pop()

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

# Each run uses the installed package indexes. No apt update, downloads or installation.
SIMULATE = r"""
import os, subprocess, sys
from pathlib import Path
def stop(reason):
    print(reason)
    sys.exit(1)
if any(os.path.lexists(p) for p in ("/run/reboot-required", "/var/run/reboot-required")):
    stop("REBOOT_PENDING")
if not any(Path("/var/lib/apt/lists").glob("*_Packages*")):
    stop("NO_INDEX")
try:
    env = dict(os.environ, LC_ALL="C",LANG="C")
    audit = subprocess.run(["/usr/bin/dpkg","--audit"],stdin=subprocess.DEVNULL,
                           capture_output=True,timeout=12,env=env)
    if audit.returncode or audit.stdout.strip() or audit.stderr.strip():
        stop("DPKG_REVIEW")
    p = subprocess.run(["/usr/bin/apt-get","--simulate","--no-remove","dist-upgrade"],
                       stdin=subprocess.DEVNULL, capture_output=True,timeout=55,env=env)
    if p.returncode or any(line.startswith((b"Remv ", b"Purg ")) for line in p.stdout.splitlines()):
        stop("APT_REVIEW")
except (subprocess.TimeoutExpired,OSError):
    stop("APT_ERROR")
lines = p.stdout.splitlines()
summary = [line for line in lines if b' upgraded,' in line and b' newly installed,' in line]
if len(summary)!=1 or b", 0 to remove and " not in summary[0]:
    stop("APT_REVIEW")
print("SIMULATED_"+str(sum(line.startswith(b"Inst ") for line in lines)))
"""

def order_for(active):
    need(active in ('jellyfin-k3s-main','jellyfin-k3s-failover'), 'Unknown Jellyfin placement.')
    inactive = 'jellyfin-k3s-failover' if active=='jellyfin-k3s-main' else 'jellyfin-k3s-main'
    return ['jellyfin-k3s-control-plane',inactive,active]

def ordered_inventory(inventory, order):
    need(len(order)==3 and set(order)==set(NODES), 'Invalid batch membership.')
    lines=inventory.decode().splitlines()
    body=['['+GROUP+']']
    for host in order:
        row, = [l for l in lines if l.startswith(host+' ansible_host=')]
        need(row.split()==[host,'ansible_host='+NODES[host][1],'ansible_user=jellyfin'], 'Host mapping changed.')
        body.append(row)
    body += ['', '[all:vars]', 'ansible_ssh_private_key_file=~/.ssh/alma_mgmt']
    return '\n'.join(body)+'\n'

def package_play(review=False):
    """A fixed one-host limit is also enforced by the controller."""
    compile(SIMULATE,'<apt rehearsal>','exec')
    cmd="/usr/bin/timeout -k 3s 85s /usr/bin/python3 -I -B - <<'APT443'\n"+SIMULATE+"\nAPT443\n"
    token="^(SIMULATED_[0-9]{1,6}|REBOOT_PENDING|NO_INDEX|DPKG_REVIEW|APT_REVIEW|APT_ERROR)$"
    filtered="{{ (sim.stdout | trim) if (sim.stdout | trim) is match('"+token+"') else 'UNKNOWN' }}"
    tasks=[
        {'name':'Require one literal target and the exact cluster',
         'ansible.builtin.assert':{'that':[
             'ansible_play_hosts_all == [inventory_hostname]',
             'ansible_play_batch == [inventory_hostname]',
             'ansible_limit == inventory_hostname',
             "groups['"+GROUP+"'] | sort == "+repr(sorted(NODES)),
             'ansible_host == ('+repr({a:v[1] for a,v in NODES.items()})+')[inventory_hostname]',
             "ansible_user == 'jellyfin'"],'quiet':True}},
        {'name':'Check dpkg and simulate APT without removals',
         'ansible.builtin.raw':cmd,'register':'sim','changed_when':False,
         'failed_when':False,'no_log':True,'diff':False},
        {'name':'Report fixed category only','ansible.builtin.debug':{
            'msg':'STEP443 {{ inventory_hostname }} '+filtered}},
        {'name':'Require successful simulation','ansible.builtin.assert':{
            'that':['sim.rc == 0',"(sim.stdout | trim) is match('^SIMULATED_[0-9]{1,6}$')"],
            'quiet':True},'no_log':True}]
    if review:
        # This branch is only rendered in a private directory for local syntax and target checks.
        # The hard stop protects against using the draft outside the controller.
        tasks.extend([
            {'name':'Block direct package execution in the review build',
             'ansible.builtin.fail':{'msg':'Review only. Package updates disabled.'}},
            {'name':'Proposed Debian update on one approved node',
             'ansible.builtin.apt':{'upgrade':'dist','force_apt_get':True,
                 'update_cache':False,'autoremove':False,'fail_on_autoremove':True,
                 'allow_downgrade':False,'allow_unauthenticated':False,'lock_timeout':30,
                 'auto_install_module_deps':False},'no_log':True,'diff':False},
            {'name':'Hold for separate reboot approval if requested',
             'ansible.builtin.raw':'test ! -e /run/reboot-required && test ! -e /var/run/reboot-required',
             'changed_when':False}])
    return [{'name':'Jellyfin K3s single-node package step','hosts':GROUP,'order':'inventory',
             'serial':1,'strategy':'linear','any_errors_fatal':True,'gather_facts':False,
             'become':True,'tasks':tasks}]

def result(target,rc,text):
    rows=re.findall(r'"msg"\s*:\s*"STEP443 ([a-z0-9-]+) ([A-Z0-9_]+)"',text)
    need(len(rows)==1 and rows[0][0]==target,target+' incomplete or unexpected Ansible response.')
    category=rows[0][1]
    reasons={'REBOOT_PENDING':'pending reboot. Separate approval required.',
             'APT_REVIEW':'APT failed or proposed removals. Review the package plan.',
             'APT_ERROR':'APT inspection timed out or could not run.',
             'DPKG_REVIEW':'dpkg audit was not clean. Inspect it separately.',
             'NO_INDEX':'missing cached indexes. No automatic refresh.'}
    need(rc==0 and re.fullmatch(r'SIMULATED_[0-9]{1,6}',category),
         target+' '+reasons.get(category,'unverified package simulation.'))
    print('SIMULATED:',target,'planned package installs/upgrades:',int(category.split('_')[1]),flush=True)

class RecoveryFailure(Exception):
    def __init__(self, node):
        self.node=node
        super().__init__('cluster state changed after '+node)

def sequence(sample,step,attempts):
    # Never schedule the next package task until a full fresh sample passes.
    # There is no retry after transport failure, state drift or partial output.
    baseline=sample(None)
    order=order_for(baseline[0])
    need(len(order)==3 and set(order)==set(NODES),'Unexpected order.')
    for target in order:
        attempts.append(target)
        step(target)
        recovered=sample(target)
        if recovered!=baseline:
            raise RecoveryFailure(target)
    return order

def prove_stop(sample,step,index):
    # Only alter the in-memory comparison AFTER a successful real (or fixture)
    # sample. Never catch or relabel a real health failure as a successful test.
    calls=[]
    seen=[]
    def inject(last):
        value=sample(last)
        if last is None:
            seen.append(value)
        elif len(calls)==index:
            need(value==seen[0],'Real placement or etcd drift during the test.')
            return (value[0],'INJECTED_MISMATCH')
        return value
    try:
        sequence(inject,step,calls)
    except RecoveryFailure as problem:
        want=order_for(seen[0][0])[:index]
        need(calls==want and problem.node==want[-1], 'Unexpected stop position.')
        return calls
    raise SystemExit('STOP: failed recovery did not stop the rollout.')

def tests():
    for active in tuple(NODES)[:2]:
        expected=order_for(active)
        need(expected[0]==tuple(NODES)[2] and expected[-1]==active and set(expected)==set(NODES),
             'Unsafe order.')
        for position in (1,2,3):
            invoked=[]
            prove_stop(lambda _: (active,'fixture'),invoked.append,position)
            need(invoked==expected[:position],'A later package step was called.')
        invoked=[]
        samples=[]
        def good(last):
            samples.append(last)
            return active,'fixture'
        sequence(good,invoked.append,[])
        need(invoked==expected and samples==[None]+expected,'Missing per-node recovery check.')
        print('Order if active on '+active+': '+' -> '.join(expected))
    print('PASS: two healthy sequences and six injected recovery failures. No later package steps.')

def checked(binary, d, env, book, expected, limit=None, syntax=True):
    cmd=[binary,'-i','inventory.ini',book]
    if limit is not None:
        need(limit in NODES, 'Invalid target.')
        cmd+=['--limit',limit]
    for flag in (['--syntax-check','--list-hosts'] if syntax else ['--list-hosts']):
        rc,out=execute(cmd+[flag],d,env,60)
        need(rc==0,book+' '+flag+' failed.')
    blocks=re.findall(r'^\s*hosts \(([0-9]+)\):[ \t]*\n((?:[ \t]+[\w.-]+[ \t]*\n?)+)',out,re.M)
    need(len(blocks)==1 and int(blocks[0][0])==len(expected)
         and sorted(blocks[0][1].split())==sorted(expected),book+' incorrect hosts.')
    return cmd

def run(mode):
    need(mode in ('plan','test-stop','preview'),'Only read-only modes are available.')
    inventory=local_inputs()
    binary=shutil.which('ansible-playbook')
    need(binary,'ansible-playbook missing from PATH.')
    tests()
    with tempfile.TemporaryDirectory(prefix='k3s443-') as tmp:
        d=Path(tmp)
        env=dict(PATH=os.environ['PATH'],HOME=str(Path.home()),LANG='C.UTF-8',
                 ANSIBLE_CONFIG=str(d/'ansible.cfg'),ANSIBLE_NOCOLOR='1',ANSIBLE_DEBUG='False',
                 ANSIBLE_INVENTORY_ENABLED='ini',ANSIBLE_LOCAL_TEMP=str(d/'tmp'))
        files={'ansible.cfg':CONFIG.encode(),'inventory.ini':inventory,
               'probe.yml':json.dumps(playbook()).encode(),
               'simulate.yml':json.dumps(package_play()).encode()}
        for name,data in files.items():
            (d/name).write_bytes(data)
        probe=checked(binary,d,env,'probe.yml',NODES)
        packages={}
        for i,alias in enumerate(NODES):
            packages[alias]=checked(binary,d,env,'simulate.yml',[alias],alias,i==0)
        print('PASS: exact three-node probe and three isolated one-host simulations.',flush=True)
        if mode=='plan':
            (d/'review.yml').write_text(json.dumps(package_play(True)))
            for i,alias in enumerate(NODES):
                checked(binary,d,env,'review.yml',[alias],alias,i==0)
            print('PASS: proposed update syntax and limits. Execution disabled.')
            print('PLAN OK. Temporary files only. No remote connections or Ansible tasks.')
            return
        lock=os.open(ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        attempts=[]
        try:
            try:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                raise SystemExit('STOP: maintenance project lock is busy.')
            def guard():
                need(not os.path.lexists(ROOT.parent/'ansible-backups'/'.backup-active'),'Backup lock present.')
                need(local_inputs()==inventory,'Project changed during the run.')
                need(all((d/n).read_bytes()==v for n,v in files.items()),'Temporary input changed.')
            def sample(last):
                guard()
                print('Checking all three nodes and Jellyfin '+('before the first step' if last is None
                      else 'after '+last)+'.',flush=True)
                view=report(*execute(probe,d,env,180))
                public_health()
                guard()
                return view
            def step(alias):
                guard()
                result(alias,*execute(packages[alias],d,env,120))
            if mode=='test-stop':
                attempts=prove_stop(sample,step,1)
                print('TEST-STOP OK. Injected mismatch after '+attempts[0]+'. No second APT simulation.')
            else:
                sequence(sample,step,attempts)
                print('PREVIEW OK. Three one-at-a-time APT simulations and four full health samples.')
        except RecoveryFailure as exc:
            raise SystemExit('STOP: '+str(exc)+'. Review placement and etcd leadership or membership.')
        finally:
            os.close(lock)
    print('No package changes, index refresh, drains, reboots, repairs or project edits.')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=('plan','test-stop','preview'),nargs='?',default='plan')
    args=parser.parse_args()
    os.umask(0o077)
    try:
        run(args.mode)
    except subprocess.TimeoutExpired:
        raise SystemExit('STOP: Ansible timeout. No further package steps.')
    except (OSError,http.client.HTTPException):
        raise SystemExit('STOP: local file, connection, TLS or HTTP error. No further package steps.')
