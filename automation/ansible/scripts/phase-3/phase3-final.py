#!/usr/bin/env python3
"""Phase 3.7 of Ansible Configuration Revamp. Run locally as izaman on Alma-MGMT.
Reads the deployed files and the Phase 3 recovery copies. Only uses bash -n,
ansible-playbook --syntax-check and --list-hosts with isolated private copies.
No sudo, remote connections, actual playbook tasks or launcher execution.
Checks the project at this point in time. Later intentional changes will differ.
Harry's collector lives separately. This program cannot validate its behavior.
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
import tempfile

BASE=Path('/home/izaman/homelab')
ROOT=BASE/'ansible'
SAVE=BASE/'ansible-originals'
LIVE=Path('/usr/bin/maintenance')

# The two controller playbooks use a per-machine value. Compare the real
# value first, then normalize only that exact field for the file digests.
EXPECTED = {'playbooks/backup-configs.yml': '1d7dc6fb821301cbc994d840d8a86aa493feb3b5038e8db7c143a52d9658e1ca',
 'playbooks/check-services.yml': '71bcc5cf632175f4dd609e9f610f726e445f71c7c85bd4702457da2bce43977b',
 'playbooks/health-check.yml': 'b6d267eff9a7bf10e224298d535b55cf0439b8537411bfbfe04551498de88ee3',
 'playbooks/maintenance-backup.yml': 'ffbf7ada59c1db84d8e5d3e631c299cae21cec4152ffb7224a8f2e4b76c971a6',
 'playbooks/maintenance-linux.yml': '8da83cbdba3e26f612458efda6c75655d02dbd9e9c6052afd38b9c8951c4b68b',
 'playbooks/maintenance-nas.yml': '0229121f8f5db0604d636dc5252b4a01e9a97323e9e53afd065c716a9640d1ab',
 'playbooks/reboot-hermes.yml': 'bc7fe69cba8069518319727aa5664fc4cfddaac0db41f1d4bf0c89a09206732f',
 'playbooks/reboot-management.yml': '4e2c5845299122194c7e939556c0193917578110dc4db0ff4f98b9317eac9724',
 'playbooks/reboot-proxmox.yml': '942e85523a26624f25baa5fde16eb603ecb6fab50611f44b18118fe4ad99b15f',
 'playbooks/reboot-report.yml': '6bdfe849b4f3f9e970e57565d26b6d217a0ab08851c374703db975be90ef875d',
 'playbooks/reboot-truenas.yml': '07b6a389bac769a5624efc40c4d1caae9bc7e1df08e200a1bc971ce13a98064c',
 'playbooks/reboot-vms.yml': '0c9dff8176523b5dfb15c8ce611cf0e7c93657fc6767a59aa6e0296209c15d41',
 'playbooks/tasks/check-docker-application.yml': '2d2a435f9ff82f581683e7732fbc4c2b177c9177ecf620a65050bf3478f9bd05',
 'playbooks/truenas-health-check.yml': '6d03add0d4fbd6e77a68afaed0d6d53cab481d5f9f8b1c38de46b57a6cd388a4',
 'playbooks/update-all.yml': 'a093b2b945b4dea656a2b593931c19e9adee1b756c1cfdfc815d837bbd957b60',
 'playbooks/update-apt.yml': '97eb1af544d90b69a656ff5e5c33be7f9e9d2c7dd02507bf2e75962b31f6709a',
 'playbooks/update-management.yml': 'ccf8b46700ea4b9c41820583f43cee05658c5bc6b241f72f5f810e6df55645c3',
 'playbooks/update-opensuse.yml': 'c8c66f3edca2ae58b24dee83d9a6bcc52833f924ab41e08612f95717b750d360',
 'playbooks/update-proxmox.yml': 'dc1fb176e6ca60ebbfe4a3115b53cd8d58c8e2895cd9f93fc19eafe758f19c33',
 'playbooks/update-redhat.yml': '9b530c4e8aeb34ec2e021ffad83af209b5421b5bb1a60169cff037eda1c54878',
 'playbooks/update-truenas.yml': '6068d5112ff65afe3483ac014508b990c65282d0bacf3a45722afa6440c5c631',
 'scripts/maintenance.sh': '4a5205b069bd7a424167298b435fc07d30533d7771d6eff3795edb3b1edd3aa6',
 'scripts/reboot-management.sh': '8220dbc0fa0c65293ff4edfdbb5114099125761b667714da462dacfb9adc9ed5',
 'scripts/reboot-pve.sh': 'bdfde9a5e7c9cbcccebde7ad5596c40f42f362c9c7216a0e42ff681f301f52c6',
 'scripts/reboot-truenas.sh': 'fa2f0efc59b61aa6e0473f9f4e8bdda237042fe3fdf6bbe531edb93ee154d9ab',
 'scripts/reboot-vms.sh': 'b5f487a8407b00961f0c27cde7b039cd8c817575fd5ea9288ffafb9d4ae2dbb8'}
ROLLBACK = {'phase3-management/reboot-management.yml': '5c8874be7832a0c0405c587772f95ce7dd04d126ef6ee9e216906a246eb2b377',
 'phase3-management/update-management.yml': '19fb119facc65c74073c09a57abd152ec31e6cb8fa6abc925b4e7b3e2cdc2f78',
 'phase3-reboots/reboot-management.sh': '6f0ce7d61997634f00f2f70a1957fc8da0541f558347f373f9f6784c8a7f5d60',
 'phase3-reboots/reboot-pve.sh': '4a54c632678491cf42a5aba0799ba97c836905deca133674b9ad76da6ffea4ae',
 'phase3-reboots/reboot-truenas.sh': 'f596c6e0c09d947a03d7c142390378476d6c86e6233122d43c4c17d7fca64c9f',
 'phase3-reboots/reboot-vms.sh': '142ae9880a6408ce39b0a0244c9c459ce34bfa4d40d1b8e1e84c436ee6a40b73',
 'phase3-safeguards/maintenance': 'd5c195a6ab849a972b0eef92055fd04ce8e796c3794df4a45a3d94663949714a',
 'phase3-safeguards/maintenance.sh': 'd5c195a6ab849a972b0eef92055fd04ce8e796c3794df4a45a3d94663949714a',
 'phase3-truenas/update-truenas.yml': 'ea0e6d6bf62f59d0ab2c59c1b3fdb7d41fdad53b6e0d025fb3fb3068dcd8ef85',
 'phase3-workflow/maintenance.sh': 'a69566b631c4b493440a1aa72078068f49a85adade28c600dcfbd3c943bf9e5e',
 'phase3-workflow/update-all.yml': '14c07ff00d034e8929627d6eff680829e19e0680c6daef474d7f6cf33d7468af'}

def require(ok,reason):
    if not ok:
        raise ValueError(reason)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def local_pin():
    require(os.getuid()==os.geteuid()!=0 and pwd.getpwuid(os.getuid()).pw_name=='izaman'
            and socket.gethostname().split('.')[0]=='alma-mgmt','Run as izaman on Alma-MGMT without sudo.')
    machine=Path('/etc/machine-id').read_bytes().strip()
    require(re.fullmatch(b'[0-9a-f]{32}',machine) and machine!=b'0'*32,'Check local machine identity.')
    return sha(b'ansible-alma-mgmt-v1:'+machine).encode()

def read(p,private=False):
    s=p.lstat()
    require(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and p.resolve()==p and
            0<s.st_size<500000 and not s.st_mode & 0o7022,'Review file type or permissions: '+str(p))
    if p==LIVE:
        require(s.st_uid==s.st_gid==0 and stat.S_IMODE(s.st_mode)==0o755 and s.st_size==2624,
                'Installed launcher metadata mismatch.')
    else:
        require(s.st_uid==os.getuid(),'Check owner: '+str(p))
        if private:
            require(not s.st_mode & 0o077,'Check private mode: '+str(p))
        if p.suffix=='.sh' and p.parent==ROOT/'scripts':
            require(os.access(p,os.X_OK),'Missing execute permission: '+str(p))
    return p.read_bytes()

def audit():
    pin=local_pin()
    inputs={}
    for n,want in EXPECTED.items():
        b=read(ROOT/n,n.startswith('playbooks/maintenance-'))
        inputs[n]=b
        if n in ('playbooks/reboot-management.yml','playbooks/update-management.yml'):
            require(b.count(pin)==1,'Enrolled controller identity mismatch: '+n)
            b=b.replace(pin,b'0'*64)
        require(sha(b)==want,'Reviewed file differs: '+n)
    require(read(LIVE)==inputs['scripts/maintenance.sh'],'Launcher copies differ.')
    for n,want in ROLLBACK.items():
        p=SAVE/n
        for folder in (SAVE,p.parent):
            st=folder.lstat()
            require(stat.S_ISDIR(st.st_mode) and st.st_uid==os.getuid() and not st.st_mode & 0o077,
                    'Check private directory: '+str(folder))
        require(sha(read(p,True))==want,'Original differs: '+n)
    inputs['inventory.ini']=read(ROOT/'inventory.ini')
    inputs['ansible.cfg']=read(ROOT/'ansible.cfg')
    return inputs

def syntax(data):
    ansible=shutil.which('ansible-playbook')
    require(ansible,'ansible-playbook missing from PATH.')
    env={'HOME':str(Path.home()),'PATH':os.environ['PATH'],'LANG':'C.UTF-8',
         'ANSIBLE_NOCOLOR':'1','ANSIBLE_DEBUG':'False','ANSIBLE_INVENTORY_ENABLED':'ini'}
    # All inventory and playbook checks are performed on copies. The real
    # ansible.cfg, plugins, roles, group_vars and host_vars are not loaded.
    with tempfile.TemporaryDirectory(prefix='verify37-') as tmp:
        d=Path(tmp)
        (d/'ansible.cfg').write_text('[defaults]\nretry_files_enabled=False\n')
        env.update(ANSIBLE_CONFIG=str(d/'ansible.cfg'),ANSIBLE_LOCAL_TEMP=str(d/'tmp'))
        for n,b in data.items():
            if n.endswith('.sh'):
                res=subprocess.run(['/bin/bash','-n'],input=b,capture_output=True,env=env,cwd=d,timeout=10)
                require(res.returncode==0,'Shell syntax error: '+n)
            if n.endswith(('.yml','.ini')):
                path=d/n
                path.parent.mkdir(exist_ok=True,parents=True)
                path.write_bytes(b)
        books=['maintenance-linux','maintenance-nas','maintenance-backup','update-all',
               'check-services','reboot-report','reboot-management','reboot-proxmox',
               'reboot-truenas','reboot-vms','reboot-hermes']
        listing='---\n'+''.join('- import_playbook: playbooks/'+n+'.yml\n' for n in books)
        (d/'validation.yml').write_text(listing)
        for flag in ('--syntax-check','--list-hosts'):
            r=subprocess.run([ansible,'-i','inventory.ini',flag,'validation.yml'],cwd=d,env=env,
                             capture_output=True,timeout=180,text=True)
            require(r.returncode==0,flag+' failed. Review local Ansible dependencies and inventory.')
        blocks=re.findall(r'^\s*hosts \((\d+)\):[ \t]*\n((?:[ \t]+[\w.-]+[ \t]*\n?)+)',r.stdout,re.M)
        require(all(int(n)==len(b.split()) for n,b in blocks),'Unexpected Ansible host list format.')
        return [sorted(b.split()) for n,b in blocks]

def compare(actual):
    local=['localhost']
    mgmt=['management']
    nas=['truenas']
    pve=['proxmox']
    rh=['kuma-homepage','rocky-gitea']
    suse=['technitium']
    apt='cloudflare-gateway hermes-agent immich jellyfin jellyfin-k3s jellyfin-k3s-ctrl-plane minecraft minecraft2 monitoring-lxc'.split()
    linux=sorted(pve+rh+suse+apt+mgmt)
    vm=sorted(rh+suse+[n for n in apt if n!='hermes-agent'])
    expected={
        'Linux gate':[local,linux,local],
        'TrueNAS gate':[local,nas,local],
        'backup gate':[local,linux,local],
        'update order':[pve,rh,suse,apt,mgmt,nas],
        'services':[pve,['cloudflare-gateway'],['hermes-agent','immich','kuma-homepage','rocky-gitea'],
                    ['monitoring-lxc'],['jellyfin-k3s-ctrl-plane'],suse,nas,mgmt],
        'reboot report':[pve,apt,rh,suse,nas,mgmt],
        'manual reboot playbooks':[mgmt,pve,nas,vm,['hermes-agent']]
    }
    cursor=0
    for label,plays in expected.items():
        require(actual[cursor:cursor+len(plays)]==plays,'Unexpected target membership or order: '+label)
        cursor+=len(plays)
    require(cursor==len(actual),'Unexpected extra plays.')
    print('PASS: exact inventory aliases for',cursor,'plays. Update counts 1 / 2 / 1 / 9 / 1 / 1.')

def main():
    require(len(sys.argv)==1,'Run without arguments. This verifier has no apply mode.')
    os.umask(0o077)
    first=audit()
    print('PASS: installed launcher, 26 project files, controller enrollment and 11 private originals.',flush=True)
    targets=syntax(first)
    print('PASS: Bash and Ansible syntax. Launcher, update flags and reboot guards match the reviewed files.')
    compare(targets)
    require(audit()==first,'Sources changed during verification. Recheck when idle.')
    print('PHASE 3.7 LOCAL PASS. No project writes, maintenance, playbook tasks or remote connections.')
    print('Scope: static files and inventory. Live behavior and Harry reporting require separate evidence.')

if __name__=='__main__':
    try:
        main()
    except (OSError,ValueError,subprocess.SubprocessError) as e:
        sys.exit('STOP: '+str(e))
