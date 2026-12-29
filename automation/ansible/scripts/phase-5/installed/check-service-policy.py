#!/usr/bin/env python3
"""Ansible Configuration Revamp 5.2. Evaluate required and advisory services.
plan (default) checks local files and Ansible targeting. preview runs only status queries and assertions.
No installer, maintenance, package, service control or reboot mode.
Use on Alma-MGMT as izaman. Run plan for local validation or preview for a read-only service check.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shlex
import shutil
import signal
import socket
import subprocess
import tempfile

ROOT = Path('/home/izaman/homelab/ansible')
PINS = {
    'inventory.ini': '5c86202886f0b41d0f08624d84110e344f2f948f0952089b9d7761149e70af85',
    'playbooks/update-apt.yml': 'b0e1f4df8c8a97c8e2f2a2b97ec6492b212c28b0bf8f7d0ba44ee51d0b65f659',
    'playbooks/reboot-vms.yml': 'b1eb049b1e7665a4b73241658e8208b5e2aa13273c531e481ff72bd5cb594129',
    'playbooks/check-services.yml': '595cca65182f896c21cea5d48720ce4d84dccdf31e103765529638aa5cfd4d69',
    'playbooks/maintenance-linux.yml': '92803cfdc8cd3ee00705770cc5da8b10b1a6a2c5461706a609fd55874afe3e9a',
    'playbooks/maintenance-nas.yml': 'f4223b3f6fedfbd388d688e60b8979fbcbff7be481bbee4be135afbe6f1c740e',
    'playbooks/maintenance-backup.yml': '6a5ca60a5636ddebdbb0f49e1065d67df369d77367f7addeff58ae536f98c650',
    'playbooks/health-check.yml': 'b6d267eff9a7bf10e224298d535b55cf0439b8537411bfbfe04551498de88ee3',
    'playbooks/truenas-health-check.yml': 'cb3846fa20100bada0447e5adfe29740ad3812694056d1e1f853cdf4ec7ae08a',
    'playbooks/tasks/check-docker-application.yml': '2d2a435f9ff82f581683e7732fbc4c2b177c9177ecf620a65050bf3478f9bd05',
    'playbooks/reboot-report.yml': '6bdfe849b4f3f9e970e57565d26b6d217a0ab08851c374703db975be90ef875d',
    'scripts/maintenance.sh': '5406c1f92ad0ee8d17879f2556f116853ebf687674e484138010e2700fb8aecf',
}
# Required and advisory unit names, in probe order. An empty required
# list exempts that service, never a missing host or malformed response.
POLICY = {
    'proxmox': ('ssh pvedaemon pve-cluster', 'pveproxy pvestatd prometheus-node-exporter'),
    'cloudflare-gateway': ('', 'nginx cloudflared'),
    'management': ('sshd firewalld', 'crond chronyd qemu-guest-agent'),
    'monitoring-lxc': ('', 'prometheus grafana-server prometheus-node-exporter prometheus-pve-exporter graphite_exporter'),
    'technitium': ('dns', ''),
    'kuma-homepage': ('docker', ''),
    'immich': ('docker', ''),
    'rocky-gitea': ('docker', ''),
    'hermes-agent': ('docker', 'user:hermes-gateway'),
    'minecraft': ('', 'minecraft'),
    'minecraft2': ('', 'minecraft'),
    'jellyfin-k3s-main': ('k3s', ''),
    'jellyfin-k3s-failover': ('k3s', ''),
    'jellyfin-k3s-control-plane': ('k3s', ''),
    'truenas': ('middleware SMB', 'FileBrowser'),
}
CONFIG = """[defaults]
host_key_checking = True
retry_files_enabled = False
stdout_callback = default
timeout = 12
forks = 4
[ssh_connection]
ssh_args = -o ControlMaster=no -o ControlPath=none -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/home/izaman/.ssh/known_hosts_ansible -o ConnectTimeout=10 -o ConnectionAttempts=1 -o ServerAliveInterval=10 -o ServerAliveCountMax=2
"""
# Output is restricted twice, inside each guest and on Alma-MGMT.
PROBE = r"""
import json,subprocess,sys
def call(args):
    return subprocess.run(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL,text=True,timeout=8)
def api(method,*args):
    p=call(['/usr/bin/midclt','call',method,*args])
    if p.returncode: raise ValueError()
    return json.loads(p.stdout)
def state(unit):
    if unit=='middleware':
        try:
            p=call(['/usr/bin/midclt','call','system.ready'])
        except subprocess.TimeoutExpired:
            return 'timeout'
        if p.returncode: return 'queryerror'
        # midclt scalar text may be True/False instead of JSON true/false.
        raw=p.stdout.strip()
        if not raw: return 'empty'
        if raw in ('True','true'): return 'ready'
        if raw in ('False','false'): return 'notready'
        return 'unexpected'
    if unit=='SMB':
        rows=api('service.query')
        found=[r['state'] for r in rows if r.get('service') in ('cifs','smb')]
        if len(found)!=1: return 'unknown'
        return {'RUNNING':'running','STOPPED':'stopped','STARTING':'starting','STOPPING':'stopping'}.get(found[0],'unknown')
    if unit=='FileBrowser':
        value=api('app.get_instance','filebrowser').get('state')
        return {'RUNNING':'running','STOPPED':'stopped','CRASHED':'failed','DEPLOYING':'starting'}.get(value,'unknown')
    args=['systemctl']
    if unit.startswith('user:'):
        args.append('--user')
        unit=unit[5:]
    if not unit.endswith('.socket'): unit+='.service'
    p=call(args+['show','--no-pager','-p','LoadState','-p','ActiveState','-p','SubState',unit])
    fields=dict(row.split('=',1) for row in p.stdout.splitlines() if '=' in row)
    load=fields.get('LoadState')
    if load=='not-found': return 'absent'
    if load=='masked': return 'masked'
    if p.returncode or load!='loaded': return 'unknown'
    active=fields.get('ActiveState')
    if active=='active':
        return {'running':'running','exited':'exited','listening':'listening','waiting':'waiting'}.get(fields.get('SubState'),'unknown')
    return active if active in ('failed','inactive','activating','deactivating','reloading') else 'unknown'
results=[]
for unit in sys.argv[1:]:
    try: results.append(state(unit))
    except Exception: results.append('unknown')
print('P52_'+','.join(results))
"""
STATES = set('notready timeout queryerror unexpected empty ready running listening waiting exited inactive failed activating deactivating reloading unknown absent masked stopped starting stopping down'.split())

def need(test, message):
    if not test: raise SystemExit('STOP: '+message)

def inputs():
    need(ROOT.resolve()==ROOT,'Unexpected project location.')
    for name,digest in PINS.items():
        p=ROOT/name
        need(p.resolve()==p and p.is_file() and p.stat().st_size<1000000,'Check '+name)
        data=p.read_bytes()
        need(hashlib.sha256(data).hexdigest()==digest,'Different from Phase 4: '+name)
        if name=='inventory.ini': inventory=data
    return inventory

def units(host):
    return ' '.join(POLICY[host]).split()

def commands():
    return {host:'python3 -I -B -c '+shlex.quote(PROBE)+' '+' '.join(units(host)) for host in POLICY}

def expected(host):
    return ['ready' if unit=='middleware' else 'running' for unit in POLICY[host][0].split()]

def book(cmds):
    return [dict(name='Evaluate required and advisory services',hosts='linux_maintenance_targets:truenas_servers',
        gather_facts=False,become=False,vars={
            'p52_queries':cmds,
            'p52_expected':{h:expected(h) for h in POLICY},
            'p52_count':{h:len(units(h)) for h in POLICY},
            'p52_states':sorted(STATES)},tasks=[
        {'name':'Read selected runtime states','ansible.builtin.raw':'{{ p52_queries[inventory_hostname] }}',
         'register':'p52','changed_when':False,'no_log':True,'diff':False},
        {'name':'Check evidence before reporting','ansible.builtin.assert':{'quiet':True,'that':[
         "p52.stdout | trim is match('^P52_[a-z,]+$')",
         "p52_values | length == p52_count[inventory_hostname]",
         "p52_values | difference(p52_states) | length == 0"]},
         'vars':{'p52_values':"{{ (p52.stdout | trim)[4:].split(',') }}"},'no_log':True},
        {'name':'Return restricted states','ansible.builtin.debug':
         {'msg':"AUDIT52 {{ inventory_hostname }} {{ p52.stdout | trim }}"}},
        {'name':'Require all mandatory services. Advisory states are reported separately.',
         'vars':{'wanted':'{{ p52_expected[inventory_hostname] }}',
                 'observed':"{{ (p52.stdout | trim)[4:].split(',') }}"},
         'ansible.builtin.assert':{'quiet':True,'that':['observed[:(wanted | length)] == wanted'],
             'fail_msg':'Required service failed on {{ inventory_hostname }}'}}])]

def invoke(cmd,d,env,limit):
    p=subprocess.Popen(cmd,cwd=d,env=env,start_new_session=True,stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    try:
        out=p.communicate(timeout=limit)[0]
    except BaseException:
        try: os.killpg(p.pid,signal.SIGKILL)
        except ProcessLookupError: pass
        p.wait()
        raise
    return p.returncode,out.decode('utf8','replace')

def prepare(d,inv,cmds):
    (d/'ansible.cfg').write_text(CONFIG)
    (d/'inventory.ini').write_bytes(inv)
    (d/'review.yml').write_text(json.dumps(book(cmds)))
    env=dict(PATH=os.environ['PATH'],HOME=str(Path.home()),LANG='C.UTF-8',ANSIBLE_CONFIG=str(d/'ansible.cfg'),
             ANSIBLE_NOCOLOR='1',ANSIBLE_INVENTORY_ENABLED='ini',ANSIBLE_LOCAL_TEMP=str(d/'tmp'))
    binary=shutil.which('ansible-playbook')
    need(binary,'ansible-playbook missing from PATH.')
    cmd=[str(Path(binary).absolute()),'-i','inventory.ini','review.yml']
    for flag in ['--syntax-check','--list-hosts']:
        rc,out=invoke(cmd+[flag],d,env,60)
        need(rc==0,'Ansible '+flag+' failed.')
    groups=re.findall(r'^\s*hosts \(([0-9]+)\):[ \t]*\n((?:[ \t]+[\w.-]+[ \t]*\n?)+)',out,re.M)
    need(len(groups)==1 and int(groups[0][0])==len(POLICY) and
         sorted(groups[0][1].split())==sorted(POLICY),'Unexpected inventory targets.')
    return cmd,env

def classify(h,values):
    need(len(values)==len(units(h)) and set(values)<=STATES,'Malformed evidence for '+h)
    required=expected(h)
    wanted=required+['running']*(len(values)-len(required))
    return [('BLOCK' if i<len(required) else 'WARN',unit,state)
            for i,(unit,state,want) in enumerate(zip(units(h),values,wanted)) if state!=want]

def impact(host,unit):
    # Review hints only. A service check alone cannot authorize any updates.
    if host=='management': return 'controller and jobs launched from it'
    if host=='technitium': return 'DNS-dependent operations pending a resolution check'
    if host=='proxmox': return 'hypervisor maintenance and dependent guest operations'
    if host.startswith('jellyfin-k3s-'): return 'dedicated three-node Jellyfin workflow'
    if host=='truenas': return 'TrueNAS and dependent storage clients, including Jellyfin'
    if unit=='docker': return 'Docker workloads on '+host
    return host

UNCERTAIN={'unknown','timeout','queryerror','empty','unexpected'}
def warning_kind(previous,current):
    if current in UNCERTAIN: return 'UNVERIFIED'
    if previous is None or previous in UNCERTAIN: return 'NO BASELINE'
    if previous=='running': return 'REGRESSION'
    return 'PRE-EXISTING'

def report(rc,out,before=None):
    seen={}
    for h,data in re.findall(r'"msg"\s*:\s*"AUDIT52 ([a-z0-9-]+) P52_([a-z,]+)"',out):
        need(h in POLICY and h not in seen,'Unexpected or repeated result.')
        seen[h]=data.split(',')
        classify(h,seen[h])
    blocks=warnings=0
    for h in POLICY:
        if h not in seen:
            print('BLOCK',h,'missing or invalid evidence')
            blocks+=1
            continue
        issues=classify(h,seen[h])
        if not issues: print('PASS',h)
        for level,unit,state in issues:
            if level=='BLOCK':
                print('BLOCK',h,unit,state,'| review:',impact(h,unit))
            else:
                previous=before[h][units(h).index(unit)] if before else None
                print('WARN',h,unit,state,'|',warning_kind(previous,state))
            blocks+=level=='BLOCK'
            warnings+=level=='WARN'
    print('Hosts reporting: %d/15. Warnings: %d. Blockers: %d. Ansible exit: %d.' %
          (len(seen),warnings,blocks,rc))
    need(rc==0 and not blocks,'Required services or execution could not be verified.')
    print('PREVIEW OK'+(' WITH WARNINGS' if warnings else '')+'. Nothing installed or restarted.')

def tests():
    count=[0,0]
    for h in POLICY:
        baseline=expected(h)+['running']*len(POLICY[h][1].split())
        need(not classify(h,baseline),'Unexpected baseline.')
        for i,unit in enumerate(units(h)):
            advisory=int(i>=len(expected(h)))
            count[advisory]+=1
            for bad in ('inactive','absent','failed','unknown','exited'):
                row=baseline.copy()
                row[i]=bad
                need(classify(h,row)==[(['BLOCK','WARN'][advisory],unit,bad)],'Classification test failed.')
    for h in ('minecraft','minecraft2'):
        need(POLICY[h]==('','minecraft'),'Minecraft must remain advisory.')
    need(count==[15,17],'Unexpected policy totals.')
    for old,new,kind in [('running','inactive','REGRESSION'),('failed','inactive','PRE-EXISTING'),
                         ('running','unknown','UNVERIFIED'),(None,'inactive','NO BASELINE'),
                         ('unknown','failed','NO BASELINE')]:
        need(warning_kind(old,new)==kind,'Transition check failed.')
    print('PASS: %d required and %d advisory checks. %d simulated exceptions.' %
          (count[0],count[1],sum(count)*5))

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',nargs='?',choices=['plan','preview'],default='plan')
    mode=parser.parse_args().mode
    need(os.getuid()==os.geteuid()!=0 and pwd.getpwuid(os.getuid()).pw_name=='izaman' and
         socket.gethostname().split('.')[0]=='alma-mgmt','Run on Alma-MGMT as izaman without sudo.')
    inv=inputs()
    tests()
    with tempfile.TemporaryDirectory(prefix='phase52-') as tmp:
        d=Path(tmp)
        cmd,env=prepare(d,inv,commands())
        print('PASS: 12 input hashes, assertion syntax and exact 15 aliases.')
        if mode=='plan':
            for h,(req,adv) in POLICY.items():
                print(h,'required:',req or '-', '| advisory:',adv or '-')
            print('PLAN OK. Temporary files only. No host contact.')
            return
        import fcntl
        fd=os.open(ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError: raise SystemExit('STOP: maintenance lock busy.')
            need(not os.path.lexists(ROOT.parent/'ansible-backups'/'.backup-active'),'Backup marker present.')
            need(inputs()==inv,'Inputs changed.')
            print('Single read-only sample. Impact labels are for review only. No maintenance or reboots.',flush=True)
            result=invoke(cmd,d,env,180)
            need(inputs()==inv,'Inputs changed during preview.')
            report(*result)
        finally:
            os.close(fd)

if __name__=='__main__':
    os.umask(0o077)
    try: main()
    except subprocess.TimeoutExpired: raise SystemExit('STOP: query timeout. Evidence incomplete.')
    except KeyboardInterrupt: raise SystemExit('STOP: interrupted. Evidence incomplete.')
    except OSError as e: raise SystemExit('STOP: local error '+str(e.errno)+'. Check paths and permissions.')
