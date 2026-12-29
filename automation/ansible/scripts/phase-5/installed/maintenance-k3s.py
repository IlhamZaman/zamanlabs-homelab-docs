#!/usr/bin/env python3
"""Ansible Configuration Revamp 4.4.4. Manual only, as izaman on Alma-MGMT.
plan: offline syntax, target and stop tests.
refresh: update indexes and simulate only. APT may run configured update hooks.
patch: start a new fresh review. Requires per-host approval in a terminal, after
confirming a recovery copy. Package scripts can restart services. Use a maintenance
window. Check the results before proceeding or retrying an interrupted step.
No drain, reboot command, autoremove, K3s upgrade command or scheduler integration.
"""
import time
import sys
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
    'playbooks/check-services.yml': '595cca65182f896c21cea5d48720ce4d84dccdf31e103765529638aa5cfd4d69',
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

def order_for(active):
    need(active in ('jellyfin-k3s-main','jellyfin-k3s-failover'), 'Unknown Jellyfin placement.')
    inactive = 'jellyfin-k3s-failover' if active=='jellyfin-k3s-main' else 'jellyfin-k3s-main'
    return ['jellyfin-k3s-control-plane',inactive,active]

# The verifier receives the archive list from APT before dpkg is invoked.
# Never include repository URLs, keys or raw subprocess output in the recap.
VERIFY_DEBS=r"""
import hashlib,sys,subprocess
items=[]
for line in sys.stdin.buffer:
    path=line.rstrip(b"\n")
    if not path.startswith(b"/") or not path.endswith(b".deb"):
        sys.exit(1)
    def field(name):
        return subprocess.check_output(["/usr/bin/dpkg-deb","--field",path,name],timeout=10).decode("ascii").strip()
    items.append(field("Package")+"="+field("Version")+"@"+field("Architecture"))
if not items or hashlib.sha256(",".join(sorted(items)).encode()).hexdigest()!=sys.argv[1]:
    sys.exit(1)
"""
COMMON=r"""
import os,subprocess,re,sys,hashlib
from pathlib import Path
env=dict(os.environ,LC_ALL="C",LANG="C",DEBIAN_FRONTEND="noninteractive")
apt=["/usr/bin/apt-get","-o","Acquire::Retries=1","-o","Acquire::http::Timeout=20",
     "-o","Acquire::https::Timeout=20","-o","DPkg::Lock::Timeout=15"]
def stop(reason):
    print(reason,flush=True)
    raise SystemExit(1)
def invoke(args,reason,seconds):
    try:
        p=subprocess.run(args,stdin=subprocess.DEVNULL,capture_output=True,env=env,timeout=seconds)
    except (OSError,subprocess.TimeoutExpired):
        stop(reason)
    if p.returncode:
        stop(reason)
    return p
def audit():
    p=invoke(["/usr/bin/dpkg","--audit"],"DPKG_REVIEW",20)
    if p.stdout.strip() or p.stderr.strip():
        stop("DPKG_REVIEW")
def pending():
    return any(os.path.lexists(p) for p in ("/run/reboot-required","/var/run/reboot-required"))
def inspect():
    audit()
    if pending():
        stop("REBOOT_PENDING")
    if not any(Path("/var/lib/apt/lists").glob("*_Packages*")):
        stop("NO_INDEX")
    p=invoke(apt+["--simulate","--no-remove","dist-upgrade"],"APT_REVIEW",70)
    if p.stderr.strip():
        stop("APT_WARNING")
    changes=[]
    counts=[]
    for raw in p.stdout.splitlines():
        row=raw.decode("ascii","replace")
        if row.startswith(("Remv ","Purg ","Del ")) or "DOWNGRADED" in row:
            stop("APT_REVIEW")
        match=re.fullmatch(r"([0-9]+) upgraded, ([0-9]+) newly installed, ([0-9]+) to remove and ([0-9]+) not upgraded\.",row)
        if match:
            counts.append(tuple(map(int,match.groups())))
        if row.startswith("Inst "):
            m=re.fullmatch(r"Inst ([a-z0-9][a-z0-9+.-]*)(?::[a-z0-9-]+)? (?:\[[^\]]+\] )?\(([0-9a-zA-Z.+:~_-]+) .*\[([a-z0-9-]+)\]\)(?: .*)?",row)
            if not m:
                stop("APT_FORMAT")
            changes.append(m[1]+"="+m[2]+"@"+m[3])
    if len(counts)!=1:
        stop("APT_FORMAT")
    up,new,removed,kept=counts[0]
    if removed or up+new!=len(changes) or len(changes)!=len(set(changes)):
        stop("APT_REVIEW")
    plan=",".join(sorted(changes))
    if len(plan)>24000:
        stop("LARGE_PLAN")
    return plan,kept
if pending():
    stop("REBOOT_PENDING")
audit()
"""
REFRESH=r"""
p=invoke(apt+["--error-on=any","update"],"INDEX_FAILED",240)
if any(line.startswith((b"Err:",b"W:",b"E:")) for line in (p.stderr+b"\n"+p.stdout).splitlines()):
    stop("INDEX_WARNING")
plan,kept=inspect()
print("FRESH:"+str(kept)+":"+(plan or "NONE"))
"""
# Included in the remote payload only for an explicitly approved package step.
PATCH=r"""
import shlex
plan,kept=inspect()
if kept or not plan or hashlib.sha256(plan.encode()).hexdigest()!=approved:
    stop("PLAN_CHANGED")
hook="/usr/bin/python3 -I -B -c "+shlex.quote(verifier)+" "+approved
args=apt+["--no-remove","--assume-yes","-o","APT::Get::allow-Downgrades=false",
          "-o","APT::Get::allow-change-held-packages=false","-o","APT::Get::AllowUnauthenticated=false",
          "-o","Dpkg::Options::=--force-confdef","-o","Dpkg::Options::=--force-confold",
          "-o","DPkg::Pre-Install-Pkgs::="+hook,"dist-upgrade"]
# Never send a timeout signal to dpkg. A controller disconnect requires manual review.
p=subprocess.run(args,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=env)
if p.returncode:
    stop("PATCH_FAILED")
audit()
if pending():
    print("REBOOT_REQUIRED")
else:
    remaining,kept=inspect()
    if remaining or kept:
        stop("POST_REVIEW")
    print("PATCHED")
"""
def package_play(approved=None):
    patch=approved is not None
    if patch:
        need(bool(re.fullmatch('[0-9a-f]{64}',approved)),'Missing approval digest.')
        compile(VERIFY_DEBS,'<deb check>','exec')
        body=COMMON+'\napproved='+repr(approved)+'\nverifier='+repr(VERIFY_DEBS)+'\n'+PATCH
    else:
        body=COMMON+REFRESH
    compile(body,'<apt>','exec')
    need(not any(x in body for x in ('{{','{%','{#')), 'Unexpected template syntax.')
    cmd="/usr/bin/python3 -I -B - <<'APT444'\n"+body+"\nAPT444\n"
    allowed=r'^[a-zA-Z0-9_:+.,@=~-]{1,24100}$'
    filtered="{{ (res.stdout | trim) if (res.stdout | trim) is match('"+allowed+"') else 'UNKNOWN' }}"
    tasks=[
        {'name':'Require a single exact host with the reviewed connection settings',
         'ansible.builtin.assert':{'that':[
             'ansible_play_hosts_all == [inventory_hostname]',
             'ansible_play_batch == [inventory_hostname]',
             'ansible_limit == inventory_hostname',
             "groups['"+GROUP+"'] | sort == "+repr(sorted(NODES)),
             'ansible_host == ('+repr({a:v[1] for a,v in NODES.items()})+')[inventory_hostname]',
             "ansible_user == 'jellyfin'"],'quiet':True}},
        {'name':'Run approved transaction' if patch else 'Refresh package lists and simulate only',
         'ansible.builtin.raw':cmd,'register':'res','failed_when':False,'no_log':True,'diff':False},
        {'name':'Show restricted result','ansible.builtin.debug':{
            'msg':'APT444 {{ inventory_hostname }} '+filtered}},
        {'name':'Stop on any error','ansible.builtin.assert':{
            'that':['res.rc == 0'],'quiet':True},'no_log':True}]
    return [{'name':'Jellyfin K3s controlled APT step','hosts':GROUP,'order':'inventory',
             'serial':1,'strategy':'linear','any_errors_fatal':True,'gather_facts':False,
             'become':True,'tasks':tasks}]

def result(target,rc,text,patch=False):
    rows=re.findall(r'"msg"\s*:\s*"APT444 ([a-z0-9-]+) ([A-Za-z0-9_:+.,@=~-]+)"',text)
    need(len(rows)==1 and rows[0][0]==target,target+' missing or unexpected response.')
    value=rows[0][1]
    errors={'REBOOT_PENDING','INDEX_FAILED','INDEX_WARNING','DPKG_REVIEW','NO_INDEX','APT_FORMAT',
            'APT_WARNING','APT_REVIEW','LARGE_PLAN','PLAN_CHANGED','PATCH_FAILED','POST_REVIEW'}
    need(rc==0,target+' '+(value if value in errors else 'Ansible failure')+'. Review this node before continuing.')
    if patch:
        need(value in ('PATCHED','REBOOT_REQUIRED'),target+' unverified package result.')
        return value
    kind,sep,rest=value.partition(':')
    held,sep2,plan=rest.partition(':')
    need(kind=='FRESH' and sep and sep2 and held.isdigit() and len(held)<=6,'Unexpected APT summary.')
    records=[] if plan=='NONE' else plan.split(',')
    need(records==sorted(set(records)) and all(re.fullmatch(
        r'[a-z0-9][a-z0-9+.-]*=[0-9a-zA-Z.+:~_-]+@[a-z0-9-]+',p) for p in records),
        'Unrecognized APT package list.')
    print(f'{target}: {len(records)} installs/upgrades, {int(held)} kept back.',flush=True)
    for item in records:
        print('  '+item)
    return records,int(held)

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

def confirm(phrase):
    need(sys.stdin.isatty() and sys.stdout.isatty(),'Interactive terminal required.')
    need(input('Type '+phrase+' to continue or press Enter to cancel: ')==phrase,'Cancelled.')

def run(mode):
    need(mode in ('plan','refresh','patch'),'Invalid mode.')
    inventory=local_inputs()
    binary=shutil.which('ansible-playbook')
    need(binary,'ansible-playbook missing from PATH.')
    tests()
    with tempfile.TemporaryDirectory(prefix='k3s444-') as tmp:
        d=Path(tmp)
        env=dict(PATH=os.environ['PATH'],HOME=str(Path.home()),LANG='C.UTF-8',
                 ANSIBLE_CONFIG=str(d/'ansible.cfg'),ANSIBLE_NOCOLOR='1',ANSIBLE_DEBUG='False',
                 ANSIBLE_INVENTORY_ENABLED='ini',ANSIBLE_LOCAL_TEMP=str(d/'tmp'))
        files={'ansible.cfg':CONFIG.encode(),'inventory.ini':inventory,
               'probe.yml':json.dumps(playbook()).encode(),
               'refresh.yml':json.dumps(package_play()).encode()}
        for name,data in files.items():
            (d/name).write_bytes(data)
        probe=checked(binary,d,env,'probe.yml',NODES)
        refresh={}
        for i,alias in enumerate(NODES):
            refresh[alias]=checked(binary,d,env,'refresh.yml',[alias],alias,i==0)
        print('PASS: three-node probe and isolated one-host refresh limits.',flush=True)
        if mode=='plan':
            # Deliberately impossible digest, syntax and host lists only.
            (d/'candidate.yml').write_text(json.dumps(package_play('0'*64)))
            for i,alias in enumerate(NODES):
                checked(binary,d,env,'candidate.yml',[alias],alias,i==0)
            print('PLAN OK. Checked both playbooks. No connections, tasks or project writes.')
            return
        print('APT will update package indexes on all three VMs. Configured update hooks may run.')
        if mode=='refresh':
            print('Review only. This mode cannot start a package installation.')
            confirm('REFRESH')
        else:
            print('LIVE PATCH MODE. Package scripts can restart services and interrupt playback.')
            print('Use only in a maintenance window with current verified backups and console access.')
            confirm('BACKUPS VERIFIED')
        lock=os.open(ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            try:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                raise SystemExit('STOP: maintenance project lock is busy.')
            def guard():
                need(not os.path.lexists(ROOT.parent/'ansible-backups'/'.backup-active'),'Backup lock present.')
                need(local_inputs()==inventory,'Project changed during the run.')
                need(all((d/n).read_bytes()==v for n,v in files.items()),'Temporary input changed.')
            views=[]
            def sample(last):
                guard()
                print('Cluster health '+('after '+last if last else 'before refresh'),flush=True)
                view=report(*execute(probe,d,env,180))
                public_health()
                guard()
                views.append(view)
                return view
            proposals={}
            def review(alias):
                guard()
                print('Refreshing '+alias+' and simulating APT.',flush=True)
                proposals[alias]=result(alias,*execute(refresh[alias],d,env,390))
            start=time.monotonic()
            order=sequence(sample,review,[])
            total=sum(len(row[0]) for row in proposals.values())
            kept=sum(row[1] for row in proposals.values())
            print('REFRESH OK. Planned installs/upgrades across hosts:',total,'Kept back:',kept)
            if mode=='refresh' or not total:
                print('No package transaction requested. No reboot or project changes.')
                return
            need(not kept,'Review kept-back packages before patching.')
            baseline=views[0]
            for alias in order:
                records=proposals[alias][0]
                if not records:
                    print('No planned changes:',alias)
                    continue
                print('Review for '+alias+': '+', '.join(records),flush=True)
                confirm('PATCH '+alias)
                digest=hashlib.sha256(','.join(records).encode()).hexdigest()
                name=alias+'.yml'
                files[name]=json.dumps(package_play(digest)).encode()
                (d/name).write_bytes(files[name])
                cmd=checked(binary,d,env,name,[alias],alias)
                need(sample('approval for '+alias)==baseline,'Cluster state drift. Stopped before patching.')
                need(time.monotonic()-start < 1800,'Review expired. Recheck package state.')
                guard()
                print('Starting approved package step on '+alias+'. Do not interrupt.',flush=True)
                try:
                    status=result(alias,*execute(cmd,d,env,3600),patch=True)
                except BaseException:
                    print('Package outcome uncertain on '+alias+'. Inspect APT, dpkg and health before retrying.',flush=True)
                    raise
                print(alias,status,flush=True)
                need(sample('package step on '+alias)==baseline,'Cluster state drift after patching.')
                need(status!='REBOOT_REQUIRED',alias+' requires separate reboot approval. Remaining nodes paused.')
            print('PATCH OK. All approved steps checked. No reboot requested.')
        except RecoveryFailure as exc:
            raise SystemExit('STOP: '+str(exc)+'. Check placement and etcd leadership or membership.')
        finally:
            os.close(lock)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=('plan','refresh','patch'),nargs='?',default='plan')
    args=parser.parse_args()
    os.umask(0o077)
    try:
        run(args.mode)
    except subprocess.TimeoutExpired:
        raise SystemExit('STOP: Ansible timeout. Remote work may still be running. Inspect before retrying.')
    except (KeyboardInterrupt,EOFError):
        raise SystemExit('STOP: interrupted. Check remote state before resuming.')
    except (OSError,http.client.HTTPException):
        raise SystemExit('STOP: local file, connection, TLS or HTTP error. No further steps.')
