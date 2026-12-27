#!/usr/bin/python3
"""Ansible Configuration Revamp 2.3. Install a regenerated Homepage token secret.
Run as izaman on Alma-MGMT. Add --check for preflight only.
This never calls Proxmox, edits permissions, changes token IDs or revokes tokens.
Run it before regenerating. Save the new secret privately when Proxmox shows it.
Only the new value goes to the dashboard VM, via standard input over SSH.
"""
import sys, os, pwd, re, socket, shlex, subprocess, getpass, warnings
from pathlib import Path

HOST = 'izaman@192.168.1.226'
HOME = Path('/home/izaman')
UUID = rb'[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}'
IDENT = rb'[A-Za-z0-9_.@-]+@[A-Za-z0-9_.-]+![A-Za-z0-9_.-]+'

# This constant is the only code sent in the remote command. No token secret is
# included in it or passed as a command-line argument or environment variable.
REMOTE = r'''
import sys, os, re, stat, json, fcntl, subprocess, time, hashlib
from pathlib import Path
os.environ.clear()
os.environ['PATH']='/usr/sbin:/usr/bin:/sbin:/bin'
os.environ['HOME']='/root'
app=Path('/opt/homepage-docker/app')
private=app.parent/'phase2-pve'
token=private/'pve_token'
target='/run/secrets/pve_token'
uuid=rb'[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}'
def require(ok):
    if not ok: raise ValueError()
def cmd(*args, timeout=15):
    return subprocess.check_output(args, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout).strip()
def identity():
    s=app/'config/services.yaml'
    record=private/'migration.json'
    for p,owner in [(record,0),(s,983)]:
        st=p.lstat()
        require(p.resolve()==p and stat.S_ISREG(st.st_mode) and st.st_uid==owner
                and stat.S_IMODE(st.st_mode)==0o600 and st.st_nlink==1 and st.st_size < 1000000)
    data=s.read_bytes()
    require(hashlib.sha256(data).hexdigest()==json.loads(record.read_bytes())['after'][1])
    lines=data.decode().splitlines()
    found=[]
    for i,line in enumerate(lines):
        if not re.fullmatch(r' *widget: *',line): continue
        width=len(line)-len(line.lstrip())
        fields={}
        for row in lines[i+1:]:
            if not row.strip() or row.lstrip().startswith('#'): continue
            if len(row)-len(row.lstrip())<=width: break
            if len(row)-len(row.lstrip())==width+2:
                k,_,v=row.strip().partition(':')
                fields[k]=v.split('#',1)[0].strip().strip(chr(34)+chr(39))
        if fields.get('type')=='proxmox' and fields.get('password')=='{{HOMEPAGE_FILE_PVE_TOKEN}}':
            found.append(fields.get('username',''))
    require(len(found)==1 and re.fullmatch(r'[A-Za-z0-9_.@-]+@[A-Za-z0-9_.-]+![A-Za-z0-9_.-]+',found[0]))
    return found[0]
def mounts(fd):
    meta=os.fstat(fd)
    require(stat.S_ISREG(meta.st_mode) and meta.st_nlink==1 and meta.st_size==36
            and (meta.st_uid,meta.st_gid,stat.S_IMODE(meta.st_mode))==(983,982,0o400)
            and os.path.samestat(meta,token.lstat()))
    info=json.loads(cmd('docker','inspect','--type','container','--format','{{json .Mounts}}','homepage'))
    require([m['Source'] for m in info if m['Destination']==target and m['RW'] is False
             and m['Type']=='bind']==[str(token)])
    require([m['Source'] for m in info if m['Destination']=='/app/config']==[str(app/'config')])
    # Check the application sees the same file, without printing its contents.
    js="""const fs=require('fs'),p=process.env.HOMEPAGE_FILE_PVE_TOKEN;
if (p!='/run/secrets/pve_token'||fs.readFileSync(p).length!==36) process.exit(1);
process.stdout.write(String(fs.statSync(p,{bigint:true}).ino));"""
    require(int(cmd('docker','exec','--user','983:982','homepage','node','-e',js))==meta.st_ino)
def healthy():
    try:
        return cmd('curl','--noproxy','*','--max-time','3','--silent','-o','/dev/null',
                   '-w','%{http_code}','http://192.168.1.226:3000/api/healthcheck')==b'200'
    except Exception:
        return False
phase=20
try:
    require(os.geteuid()==0 and sys.argv[1] in ('check','install'))
    for directory in (app.parent,app,private):
        st=directory.lstat()
        require(directory.resolve()==directory and stat.S_ISDIR(st.st_mode)
                and st.st_uid==0 and not st.st_mode & 0o022)
    require(stat.S_IMODE(private.stat().st_mode)==0o700)
    require(cmd('docker','context','show')==b'default')
    lock=os.open(app,os.O_RDONLY|os.O_DIRECTORY)
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    name=identity()
    install=sys.argv[1]=='install'
    # Do not truncate or replace the file. Keep its bind mount, inode,
    # ownership, mode and SELinux label intact.
    fd=os.open(token,os.O_NOFOLLOW|os.O_NONBLOCK|(os.O_RDWR if install else os.O_RDONLY))
    mounts(fd)
    require(healthy())
    if not install:
        print('READY '+name,flush=True)
    else:
        submitted=sys.stdin.buffer.read(512)
        expected,new=submitted.split(b'\n',1)
        require(name.encode()==expected and re.fullmatch(uuid,new))
        if os.pread(fd,37,0)==new:
            sys.exit(21)
        phase=22
        require(os.pwrite(fd,new,0)==36)
        os.fsync(fd)
        require(os.pread(fd,37,0)==new)
        phase=23
        cmd('docker','restart','homepage',timeout=100)
        for _ in range(30):
            if healthy(): break
            time.sleep(2)
        else: raise ValueError()
        mounts(fd)
        require(os.pread(fd,37,0)==new and identity()==name)
        print('UPDATED',flush=True)
except Exception:
    sys.exit(phase)
'''

def connect(mode, payload=b''):
    ssh=['/usr/bin/ssh','-T','-F','/dev/null','-i',str(HOME/'.ssh/alma_mgmt'),
         '-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes',
         '-o','UserKnownHostsFile='+str(HOME/'.ssh/known_hosts_ansible'),
         '-o','ConnectTimeout=12','-o','ServerAliveInterval=15','-o','ForwardAgent=no',HOST,
         'sudo -n /usr/bin/python3 -I -B -c '+shlex.quote(REMOTE)+' '+mode]
    try:
        p=subprocess.run(ssh,input=payload,capture_output=True,timeout=315)
    except (OSError,subprocess.TimeoutExpired):
        sys.exit('SSH unavailable or timed out. Check Homepage before retrying.')
    if p.returncode:
        sys.exit({20:'Remote checks failed before writing. Check the Phase 2.2 configuration.',
                  21:'That value is already installed. No change. Check the Proxmox widget.',
                  22:'Write or readback failed. Keep the new secret and check the file before retrying.',
                  23:'Value written. Restart or verification failed. Keep the new secret and check Homepage.'
                 }.get(p.returncode,'SSH or sudo did not complete. Check current state before retrying.'))
    return p.stdout.strip()

def main():
    if sys.argv[1:] not in ([],['--check']):
        sys.exit('Usage: python3 -I ~/phase2-rotate.py [--check]')
    if socket.gethostname().split('.')[0]!='alma-mgmt' or pwd.getpwuid(os.getuid()).pw_name!='izaman':
        sys.exit('Run as izaman on alma-mgmt without sudo.')
    result=connect('check')
    m=re.fullmatch(rb'READY ('+IDENT+rb')',result)
    if not m:sys.exit('No validated preflight result. Stop here.')
    name=m[1]
    print('Preflight passed. Homepage token ID:',name.decode())
    if sys.argv[1:]: return
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        sys.exit('Use an interactive terminal.')
    print('Only proceed if this token is dedicated to Homepage.')
    print('Regenerate this exact token in Proxmox if needed. Save the new secret privately.')
    print('Submitting a valid new value updates the mounted file and restarts only Homepage.')
    warnings.simplefilter('error',getpass.GetPassWarning)
    try:
        value=getpass.getpass('New secret (hidden, Enter cancels): ').strip().encode()
    except (EOFError,KeyboardInterrupt,getpass.GetPassWarning):
        sys.exit('Hidden input cancelled or unavailable. No write.')
    if not value:sys.exit('No write.')
    if not re.fullmatch(UUID,value):
        sys.exit('Expected only the UUID secret. No write. Rerun with your saved value.')
    print('Updating the file and checking Homepage...', flush=True)
    if connect('install',name+b'\n'+value)!=b'UPDATED':
        sys.exit('Unexpected response. Check Homepage before trying again.')
    print('File verified, mount read-only, Homepage HTTP 200. Refresh the Proxmox widget to verify live metrics.')

if __name__=='__main__':
    main()
