#!/usr/bin/env python3
"""Ansible Configuration Revamp 4.4.2. Run as izaman on Alma-MGMT.
plan is local. diagnose only probes embedded etcd, with no APT or Jellyfin checks. preview checks live 4.3 conditions and embedded etcd on all three
servers, simulates APT one at a time, then samples health again. Read-only.
No package-list refresh, install, drain, restart, uncordon, reboot or schedule edit.
The two maintenance RPCs on the etcd JSON gateway only read status and membership.
A rehearsal is not authorization for unattended maintenance or proof of recovery.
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
    p = subprocess.run(["/usr/bin/apt-get","--simulate","--no-remove","dist-upgrade"],
                       stdin=subprocess.DEVNULL, capture_output=True,timeout=55,env=env)
    if p.returncode or any(line.startswith((b"Remv ", b"Purg ")) for line in p.stdout.splitlines()):
        stop("APT_REVIEW")
except (subprocess.TimeoutExpired,OSError):
    stop("APT_ERROR")
print("SIMULATED")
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

def serial_play(order):
    compile(SIMULATE, '<simulate>', 'exec')
    cmd="/usr/bin/timeout -k 3s 65s /usr/bin/python3 -I -B - <<'APT44'\n"+SIMULATE+"\nAPT44\n"
    allowed = ['SIMULATED','REBOOT_PENDING','NO_INDEX','APT_REVIEW','APT_ERROR']
    msg = "BATCH44 {{ inventory_hostname }} {{ (sim.stdout | trim) if (sim.stdout | trim) in "+repr(allowed)+" else 'UNKNOWN' }}"
    return [{'name':'Read-only sequential APT rehearsal', 'hosts':GROUP, 'order':'inventory',
             'serial':1, 'strategy':'linear','any_errors_fatal':True, 'gather_facts':False, 'become':True,
             'tasks':[
                 {'name':'Validate exact order and single-host batch', 'ansible.builtin.assert':{
                     'that':['ansible_play_hosts_all == '+repr(order),'ansible_play_batch == [inventory_hostname]'],
                     'quiet':True}},
                 {'name':'Simulate dist-upgrade without removals', 'ansible.builtin.raw':cmd,
                  'register':'sim', 'no_log':True,'changed_when':False, 'failed_when':False},
                 {'name':'Report fixed category only','ansible.builtin.debug':{'msg':msg}},
                 {'name':'Stop before advancing on any non-success', 'ansible.builtin.assert':{
                      'that':["sim.rc == 0", "(sim.stdout | trim) == 'SIMULATED'"], 'quiet':True}, 'no_log':True}
             ]}]

def prepare(d,env,binary,inventory,active):
    order=order_for(active)
    (d/'ordered.ini').write_text(ordered_inventory(inventory,order))
    (d/'serial.yml').write_text(json.dumps(serial_play(order)))
    cmd=[binary,'-i','ordered.ini','serial.yml']
    for flag in ('--syntax-check','--list-hosts'):
        rc,out=execute(cmd+[flag],d,env,60)
        need(rc==0,'Serial play '+flag+' failed.')
    hostlist=re.findall(r'^\s*hosts \(3\):[ \t]*\n((?:[ \t]+[\w.-]+[ \t]*\n?)+)',out,re.M)
    need(len(hostlist)==1 and sorted(hostlist[0].split())==sorted(order),'Unexpected serial aliases.')
    return order, cmd

def batch_result(order,rc,out):
    events=re.findall(r'"msg"\s*:\s*"BATCH44 ([a-z0-9-]+) ([A-Z_]+)"',out)
    for i, (alias, state) in enumerate(events):
        need(i < len(order) and order[i]==alias, 'Unexpected batch ordering.')
        if state=='REBOOT_PENDING':
            raise SystemExit('STOP: '+alias+' reports a pending reboot. Separate approval required.')
        need(state=='SIMULATED',alias+' '+(state if state in ('APT_ERROR','APT_REVIEW','NO_INDEX') else 'incomplete batch'))
        print('SIMULATED:',alias)
    need(not rc and len(events)==3, 'Incomplete serial rehearsal. Check connectivity or sudo.')

def run(mode):
    inventory = local_inputs()
    binary = shutil.which('ansible-playbook')
    need(binary, 'ansible-playbook is missing from PATH.')
    with tempfile.TemporaryDirectory(prefix='k3s44-') as tmp:
        d = Path(tmp)
        (d/'inventory.ini').write_bytes(inventory)
        (d/'ansible.cfg').write_text(CONFIG)
        (d/'probe.yml').write_text(json.dumps(playbook(mode=='diagnose')))
        env = dict(PATH=os.environ['PATH'], HOME=str(Path.home()), LANG='C.UTF-8',
                   ANSIBLE_CONFIG=str(d/'ansible.cfg'), ANSIBLE_NOCOLOR='1', ANSIBLE_DEBUG='False',
                   ANSIBLE_INVENTORY_ENABLED='ini', ANSIBLE_LOCAL_TEMP=str(d/'tmp'))
        cmd = [binary,'-i','inventory.ini','probe.yml','--limit',','.join(NODES)]
        for flag in ('--syntax-check','--list-hosts'):
            rc, out = execute(cmd+[flag],d,env,60)
            need(rc==0, 'Local Ansible '+flag+' failed.')
        hosts = re.findall(r'^\s*hosts \(3\):[ \t]*\n((?:[ \t]+[\w.-]+[ \t]*\n?)+)',out,re.M)
        need(len(hosts)==1 and sorted(hosts[0].split())==sorted(NODES), 'Unexpected inventory targets.')
        print('PASS: Phase 4.4.2 inputs, syntax and exactly three Jellyfin hosts.',flush=True)
        if mode=='plan':
            for active in ('jellyfin-k3s-main','jellyfin-k3s-failover'):
                order,_=prepare(d,env,binary,inventory,active)
                print('Candidate if active on '+active+': '+' -> '.join(order))
            print('PASS: serial 1 and any_errors_fatal. Simulation only.')
            print('PLAN OK. No remote connections. No files installed.')
            return
        need(mode in ('preview','diagnose') and local_inputs()==inventory, 'Unexpected mode or changed inventory.')
        lock = os.open(ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                raise SystemExit('STOP: maintenance project lock is busy.')
            need(not os.path.lexists(ROOT.parent/'ansible-backups'/'.backup-active'), 'Backup lock present.')
            if mode=='diagnose':
                print('Read-only etcd check. No APT simulation.',flush=True)
                report(*execute(cmd,d,env,120), diagnostic=True)
                print('DIAGNOSIS OK. No project changes.')
                return
            print('Read-only preview. Probing the three nodes and public Jellyfin health.',flush=True)
            before = report(*execute(cmd,d,env,180))
            public_health()
            order, serial = prepare(d,env,binary,inventory,before[0])
            need(local_inputs()==inventory, 'Project changed during preflight.')
            print('APT simulation using cached indexes: '+' -> '.join(order),flush=True)
            batch_result(order,*execute(serial,d,env,260))
            after = report(*execute(cmd,d,env,180))
            public_health()
            need(before==after, 'Jellyfin placement, etcd leadership or membership changed during rehearsal.')
        finally:
            os.close(lock)
    print('PREVIEW OK. No updates, reboots, drains, repairs or project changes.')

if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=('plan','diagnose','preview'),nargs='?',default='plan')
    opts=parser.parse_args()
    os.umask(0o077)
    try:
        run(opts.mode)
    except subprocess.TimeoutExpired:
        raise SystemExit('STOP: timed out waiting for Ansible. Health remains unverified.')
    except (OSError, http.client.HTTPException):
        raise SystemExit('STOP: local file, connection, TLS or HTTP error. Health remains unverified.')
