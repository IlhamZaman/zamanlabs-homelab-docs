#!/usr/bin/env python3
"""Ansible Configuration Revamp 5.1. Inventory service policy candidates.
plan (default) checks local files and Ansible targeting. preview queries states. nas rechecks only TrueNAS.
No installer, maintenance, package, service control or reboot mode.
Use on Alma-MGMT as izaman. Keep this helper outside the Ansible tree.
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
    'playbooks/check-services.yml': '029c2bbd837783a2f549375d344f643e0f1f0a17acecbe9c749660f54fe2a41c',
    'playbooks/maintenance-linux.yml': '92803cfdc8cd3ee00705770cc5da8b10b1a6a2c5461706a609fd55874afe3e9a',
    'playbooks/maintenance-nas.yml': 'f4223b3f6fedfbd388d688e60b8979fbcbff7be481bbee4be135afbe6f1c740e',
    'playbooks/maintenance-backup.yml': '6a5ca60a5636ddebdbb0f49e1065d67df369d77367f7addeff58ae536f98c650',
    'playbooks/health-check.yml': 'b6d267eff9a7bf10e224298d535b55cf0439b8537411bfbfe04551498de88ee3',
    'playbooks/truenas-health-check.yml': '6d03add0d4fbd6e77a68afaed0d6d53cab481d5f9f8b1c38de46b57a6cd388a4',
    'playbooks/tasks/check-docker-application.yml': '2d2a435f9ff82f581683e7732fbc4c2b177c9177ecf620a65050bf3478f9bd05',
    'playbooks/reboot-report.yml': '6bdfe849b4f3f9e970e57565d26b6d217a0ab08851c374703db975be90ef875d',
    'scripts/maintenance.sh': '4a5205b069bd7a424167298b435fc07d30533d7771d6eff3795edb3b1edd3aa6',
}
# Each tuple is (proposed required, advisory, confirm policy or unit identity).
# These labels never change the outcome of a scheduled maintenance run.
POLICY = {
    'proxmox': ('ssh pveproxy pvedaemon pvestatd pve-cluster', 'prometheus-node-exporter', 'ssh.socket'),
    'cloudflare-gateway': ('nginx cloudflared', '', ''),
    'management': ('sshd crond chronyd firewalld', 'qemu-guest-agent', ''),
    'monitoring-lxc': ('prometheus grafana-server', 'prometheus-node-exporter prometheus-pve-exporter graphite_exporter', ''),
    'technitium': ('dns', '', ''),
    'kuma-homepage': ('docker', '', ''),
    'immich': ('docker', '', ''),
    'rocky-gitea': ('docker', '', ''),
    'hermes-agent': ('docker', '', 'hermes-gateway user:hermes-gateway'),
    'minecraft': ('', '', 'minecraft'),
    'minecraft2': ('', '', 'minecraft'),
    'jellyfin-k3s-main': ('k3s', '', ''),
    'jellyfin-k3s-failover': ('k3s', '', ''),
    'jellyfin-k3s-control-plane': ('k3s', '', ''),
    'truenas': ('middleware SMB FileBrowser', '', ''),
}
NAS = 'truenas'
LABELS = ('required?', 'advisory?', 'review')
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
print('P51_'+','.join(results))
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

def book(cmds):
    return [dict(name='Read only the listed service states',hosts='linux_maintenance_targets:truenas_servers',
        gather_facts=False,become=False,vars={'p51_queries':cmds},tasks=[
        {'name':'Read selected runtime states','ansible.builtin.raw':'{{ p51_queries[inventory_hostname] }}',
         'register':'p51','changed_when':False,'no_log':True,'diff':False},
        {'name':'Return restricted states','ansible.builtin.debug':
         {'msg':"AUDIT51 {{ inventory_hostname }} {{ p51.stdout | trim }}"},
         'when':"p51.stdout | trim is match('^P51_[a-z,]+$')"}])]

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

def report(rc,out,nas=False):
    targets=(NAS,) if nas else tuple(POLICY)
    states={}
    for host,data in re.findall(r'"msg"\s*:\s*"AUDIT51 ([a-z0-9-]+) P51_([a-z,]+)"',out):
        need(host in targets and host not in states,'Unexpected or repeated result.')
        values=data.split(',')
        need(len(values)==len(units(host)) and set(values)<=STATES,'Unexpected state list.')
        states[host]=values
    need(states, "No usable Ansible results (exit %d). Check controller execution and output format." % rc)
    incomplete=[]
    for host in targets:
        values=states.get(host,['unknown']*len(units(host)))
        if set(values) & {'unknown','timeout','queryerror','empty','unexpected'}: incomplete.append(host)
        print(host, ' '.join(k+'='+v for k,v in zip(units(host),values)))
    if incomplete: print('Incomplete evidence:',', '.join(incomplete))
    need(rc==0 and not incomplete,'Incomplete audit. Review unknowns before setting policy.')
    need(states[NAS][0]=='ready','TrueNAS middleware did not report ready.')
    if nas:
        need(states[NAS][1:]==['running','running'],'Review TrueNAS application or SMB state.')
        print('TrueNAS recheck passed. Other hosts were not queried.')
        return
    print('All 15 hosts returned states. This is an inventory, not a health verdict.')

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',nargs='?',choices=['plan','preview','nas'],default='plan')
    args=parser.parse_args()
    need(os.getuid()==os.geteuid()!=0 and pwd.getpwuid(os.getuid()).pw_name=='izaman' and
         socket.gethostname().split('.')[0]=='alma-mgmt','Run on Alma-MGMT as izaman without sudo.')
    inv=inputs()
    with tempfile.TemporaryDirectory(prefix='phase51-') as tmp:
        d=Path(tmp)
        cmd,env=prepare(d,inv,commands())
        print('PASS: 12 Phase 4 input hashes, probe syntax and exact 15 aliases.')
        if args.mode=='plan':
            for host,groups in POLICY.items():
                print(host,' | '.join(label+' '+items for label,items in zip(LABELS,groups) if items))
            print('PLAN OK. Proposed classifications only. No host contact or project changes.')
            return
        need(inputs()==inv,'Inputs changed.')
        if args.mode=='nas':
            cmd+=['--limit',NAS]
            rc,out=invoke(cmd+['--list-hosts'],d,env,60)
            need(rc==0 and re.findall(r'(?m)^\s*hosts \((\d+)\):\s*\n\s*([\w.-]+)\s*$',out)==[('1',NAS)],'Unexpected TrueNAS selection.')
            print('Reading only TrueNAS middleware, SMB and File Browser.',flush=True)
        else:
            print('Reading selected systemd and TrueNAS states.',flush=True)
        report(*invoke(cmd,d,env,180),nas=args.mode=='nas')
        need(inputs()==inv,'Inputs changed during preview.')
        print('PREVIEW OK. No policy installed. No maintenance or reboots requested.')

if __name__=='__main__':
    os.umask(0o077)
    try: main()
    except subprocess.TimeoutExpired: raise SystemExit('STOP: query timeout. Evidence incomplete.')
    except KeyboardInterrupt: raise SystemExit('STOP: interrupted. Evidence incomplete.')
    except OSError as e: raise SystemExit('STOP: local error '+str(e.errno)+'. Check paths and permissions.')
