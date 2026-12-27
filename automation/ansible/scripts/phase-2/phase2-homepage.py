#!/usr/bin/python3
"""Zaman Labs, Ansible Configuration Revamp 2.2. Python 3 standard library.
Run as izaman on Alma-MGMT with plan (default), apply, verify or rollback.
The same file runs on kuma-homepage via ansible.builtin.script. Only fixed
status messages cross back. No token values, container logs or YAML are sent.
This moves the existing scalar. It does NOT create, test or revoke PVE tokens.
Rollback restores the old inline value and is for use BEFORE token rotation.
"""
import os, sys, stat, re, json, hashlib, subprocess, tempfile, socket, time
from pathlib import Path

PROJECT = Path('/home/izaman/homelab/ansible')
APP = Path('/opt/homepage-docker/app')
COMPOSE = APP/'compose.yaml'
SERVICES = APP/'config/services.yaml'
PRIVATE = APP.parent/'phase2-pve'
SECRET = PRIVATE/'pve_token'
RECORD = PRIVATE/'migration.json'
UID, GID = 983, 982
TARGET = '/run/secrets/pve_token'
KEY = 'HOMEPAGE_FILE_PVE_TOKEN'
REF = '{{'+KEY+'}}'
ENV = '      '+KEY+': "'+TARGET+'"\n'
VOL = '      - '+str(SECRET)+':'+TARGET+':ro,Z\n'
UUID = r'[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}'
DC = ['docker','compose','--project-directory',str(APP),'-f',str(COMPOSE)]
URL = 'http://192.168.1.226:3000/api/healthcheck'
MODES = ('plan','apply','verify','rollback')

class Stop(Exception): pass

def need(ok, message):
    if not ok:
        raise Stop(message)

def status(message):
    print('HP22 '+message, flush=True)

def run(argv, data=None, timeout=35):
    try:
        r = subprocess.run(argv, input=data if data is not None else b'',
                           capture_output=True, timeout=timeout, cwd=APP)
    except subprocess.TimeoutExpired:
        raise Stop('Command timed out. Check container state before retrying.')
    except OSError:
        raise Stop('A required local executable was unavailable.')
    if r.returncode:
        if 'config' in argv: raise Stop('Compose configuration validation failed.')
        if 'exec' in argv: raise Stop('Homepage could not read the protected file.')
        if 'up' in argv: raise Stop('Homepage recreation failed.')
        raise Stop('A local check or Docker command failed.')
    return r.stdout.decode().strip()

def digest(b):
    return hashlib.sha256(b).hexdigest()

def regular(p, uid, gid, mode):
    st = p.lstat()
    need(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and
         (st.st_uid, st.st_gid, stat.S_IMODE(st.st_mode)) == (uid,gid,mode) and
         st.st_size < 1000000, 'Unexpected file type, ownership, permissions or size.')

def directory(p, uid):
    st = p.lstat()
    need(p.resolve()==p and stat.S_ISDIR(st.st_mode) and st.st_uid==uid
         and not st.st_mode & 0o022, 'Unexpected directory owner, link or write access.')

def inputs():
    directory(APP.parent,0)
    directory(APP,0)
    directory(APP/'config',UID)
    regular(COMPOSE,0,0,0o600)
    regular(SERVICES,UID,GID,0o600)
    regular(APP/'homepage.env',0,0,0o600)
    return COMPOSE.read_bytes(), SERVICES.read_bytes()

def show_field(template):
    return run(['docker','inspect','--type','container','--format',template,'homepage'])

def running():
    need(show_field('{{.State.Running}}')=='true','Homepage is not running.')
    need(show_field('{{index .Config.Labels "com.docker.compose.service"}}')=='homepage'
         and show_field('{{index .Config.Labels "com.docker.compose.project.config_files"}}')==str(COMPOSE)
         and show_field('{{.Id}}')==run(DC+['ps','-q','homepage']),
         'Unexpected Compose project, service or override file.')
    image=show_field('{{.Config.Image}}')
    need(image.startswith('ghcr.io/gethomepage/homepage:') and
         run(['docker','image','inspect','--format','{{.Id}}',image])==show_field('{{.Image}}'),
         'The local Homepage image does not match the running image.')
    processes=run(['docker','top','homepage','-eo','pid,uid,gid,comm']).splitlines()[1:]
    need(any(p.split()[1:3]==[str(UID),str(GID)] and 'next-server' in p
             for p in processes),'Could not verify the Homepage process identity.')
    mounts=json.loads(show_field('{{json .Mounts}}'))
    need([m['Source'] for m in mounts if m['Destination']=='/app/config']==[str(APP/'config')],
         'Unexpected Homepage config mount.')
    return mounts, image

def health():
    try:
        return run(['curl','--noproxy','*','--silent','--max-time','3','--output','/dev/null',
                    '--write-out','%{http_code}',URL],timeout=6)=='200'
    except Stop:
        return False

def wait_http():
    for _ in range(25):
        if health(): return
        time.sleep(2)
    raise Stop('Homepage did not return HTTP 200.')

def model(data):
    return json.loads(run(['docker','compose','--project-directory',str(APP),'-f','-',
                           'config','--format','json','--no-env-resolution'],data))

def widget_change(data):
    # Match exactly the documented widget block and a bare or quoted UUID.
    # Keep comments and all unrelated lines byte-for-byte.
    s=data.decode()
    need(REF not in s and KEY not in s and '\r' not in s and '\t' not in s,
         'Already referenced or unsupported services.yaml format.')
    lines=s.splitlines(keepends=True)
    matches=[]
    for i,l in enumerate(lines):
        if not re.fullmatch(r" *widget: *\n",l): continue
        indent=len(l)-len(l.lstrip())
        fields={}
        for j in range(i+1,len(lines)):
            line=lines[j]
            if not line.strip() or line.strip().startswith('#'): continue
            if len(line)-len(line.lstrip())<=indent: break
            m=re.fullmatch(r' {%d}(type|password|username): +(.+?) *(?:#.*)?\n?'%(indent+2),line)
            if m:fields.setdefault(m[1],[]).append((j,m[2].strip().strip(chr(34)+chr(39))))
        if any(v=='proxmox' for _,v in fields.get('type',[])):matches.append(fields)
    need(len(matches)==1,'Expected exactly one standard Proxmox widget.')
    f=matches[0]
    need(all(len(f.get(k,[]))==1 for k in ('type','username','password'))
         and re.fullmatch(r'[a-zA-Z0-9_.@-]+![a-zA-Z0-9_.-]+',f['username'][0][1]),
         'Unexpected token ID or duplicate widget field.')
    i,token=f['password'][0]
    need(re.fullmatch(UUID,token) and s.count(token)==1,'Expected one unique UUID token field.')
    m=re.fullmatch(r"""( +password: +)(["']?)"""+re.escape(token)+r"""\2( *(?:#.*)?\n?)""",lines[i])
    need(m,'Unexpected password line format.')
    lines[i]=m[1]+'"'+REF+'"'+m[3]
    return ''.join(lines).encode(),token.encode(),m[2]

def compose_change(data):
    s=data.decode()
    need(KEY not in s and TARGET not in s and '\r' not in s
         and s.count('    environment:\n')==1 and s.count('    volumes:\n')==1
         and re.search(r'^  homepage: *$',s,re.M),'Expected the documented Compose layout.')
    for key,addition in [('environment',ENV),('volumes',VOL)]:
        s=re.sub('^    '+key+':\n',lambda m:m[0]+addition,s,count=1,flags=re.M)
    return s.encode()

def candidate():
    old=inputs()
    need(not os.path.lexists(PRIVATE),'Private directory exists. Use verify or inspect the previous attempt.')
    mounts,image=running()
    need(not any(m['Destination'].startswith('/run/secrets') for m in mounts),
         'An existing secret mount needs review.')
    need(health(),'Baseline Homepage health check failed. No migration.')
    status('Running project, image, UID and baseline HTTP checks passed.')
    updated,token,quote=widget_change(old[1])
    new=(compose_change(old[0]),updated)
    a,b=model(old[0]),model(new[0])
    need(list(a['services'])==['homepage'] and a['services']['homepage']['image']==image,
         'Unexpected Compose service or image.')
    svc=b['services']['homepage']
    need(KEY not in a['services']['homepage'].get('environment',{}) and svc['environment'].pop(KEY,None)==TARGET,'Could not validate the file reference.')
    item=[v for v in svc['volumes'] if v['target']==TARGET]
    need(len(item)==1 and item[0].get('type')=='bind' and item[0].get('source')==str(SECRET)
         and item[0].get('read_only') is True and item[0].get('bind',{}).get('selinux')=='Z',
         'Compose did not confirm the private read-only mount and SELinux option.')
    svc['volumes'].remove(item[0])
    need(a==b,'Unrelated Compose settings changed.')
    status('Plan OK. One widget, matching image, healthy Homepage, one private read-only mount.')
    return old,new,token,quote

def save_new(path,data,uid=0,gid=0,mode=0o600):
    with path.open('xb') as f:
        f.write(data)
        f.flush()
        os.fchown(f.fileno(),uid,gid)
        os.fchmod(f.fileno(),mode)
        os.fsync(f.fileno())

def replace(path,old,new):
    need(path.read_bytes()==old,'Concurrent edit detected. Stopped.')
    st=path.lstat()
    label=os.getxattr(path,'security.selinux')
    fd,tmp=tempfile.mkstemp(dir=APP,prefix='.hp-stage-')
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(new)
            f.flush()
            os.fchown(f.fileno(),st.st_uid,st.st_gid)
            os.fchmod(f.fileno(),0o600)
            os.setxattr(f.fileno(),'security.selinux',label)
            os.fsync(f.fileno())
        need(path.read_bytes()==old,'File changed while staging. Stopped.')
        os.replace(tmp,path)
    finally:
        if os.path.lexists(tmp): os.unlink(tmp)

def recreate():
    run(DC+['config','--quiet'])
    run(DC+['up','-d','--no-deps','--no-build','--pull','never','--force-recreate','homepage'],timeout=150)
    wait_http()

def verify():
    c,s=inputs()
    need(ENV.encode() in c and VOL.encode() in c and s.count(REF.encode())==1,
         'Expected migrated files were not found.')
    regular(SECRET,UID,GID,0o400)
    mounts,_=running()
    need([m['Source'] for m in mounts if m['Destination']==TARGET and m['RW'] is False]==[str(SECRET)],
         'Missing read-only mount.')
    # Exit status only. No file contents are returned.
    run(['docker','exec','--user','983:982','homepage','node','-e',
         'const p=process.env.HOMEPAGE_FILE_PVE_TOKEN;process.exit(p==="/run/secrets/pve_token"&&require("fs").readFileSync(p).length===36?0:1)'])
    need(health(),'Homepage HTTP health check failed.')
    status('Verified read-only mount, application read access and HTTP 200. Check widget metrics in your browser.')

def rollback():
    directory(PRIVATE,0)
    regular(RECORD,0,0,0o600)
    regular(SECRET,UID,GID,0o400)
    record=json.loads(RECORD.read_bytes())
    token=SECRET.read_bytes()
    need(digest(token)==record['secret'],'Token changed. Refusing rollback after rotation.')
    cur=inputs()
    old=[]
    for i,data in enumerate(cur):
        if digest(data)==record['before'][i]:
            old.append(data)
            continue
        need(digest(data)==record['after'][i],'Configuration edited. Manual review required.')
        q=record['quote'].encode()
        orig=(data.replace(ENV.encode(),b'',1).replace(VOL.encode(),b'',1) if i==0 else
              data.replace(('"'+REF+'"').encode(),q+token+q,1))
        need(digest(orig)==record['before'][i],'Cannot reconstruct original config. No overwrite.')
        old.append(orig)
    model(old[0])
    for i,path in enumerate([COMPOSE,SERVICES]):
        if cur[i]!=old[i]:replace(path,cur[i],old[i])
    recreate()
    mounts,_=running()
    need(not any(m['Destination']==TARGET for m in mounts) and inputs()==tuple(old),
         'Could not confirm rollback. Keeping the protected file.')
    need(digest(SECRET.read_bytes())==record['secret'],'Token changed. Keeping protected copy.')
    SECRET.unlink()
    RECORD.unlink()
    PRIVATE.rmdir()
    status('Rollback verified. Original inline configuration restored.')

def apply():
    old,new,token,quote=candidate()
    need(inputs()==old,'Configuration changed since plan.')
    PRIVATE.mkdir(mode=0o700)
    save_new(SECRET,token,UID,GID,0o400)
    save_new(RECORD,json.dumps(dict(before=list(map(digest,old)),after=list(map(digest,new)),
                                   quote=quote,secret=digest(token))).encode())
    try:
        need(digest(SECRET.read_bytes())==digest(token),'Staged secret changed.')
        replace(COMPOSE,old[0],new[0])
        replace(SERVICES,old[1],new[1])
        status('Recreating only Homepage with its local image.')
        recreate()
        verify()
    except Exception as cause:
        if isinstance(cause,Stop):status(str(cause))
        status('Apply failed. Attempting to restore original configuration.')
        try: rollback()
        except Exception: raise Stop('Automatic rollback incomplete. Retain the protected files and investigate.')
        raise Stop('Apply did not complete. Original configuration is active.')

def remote(mode):
    import fcntl
    os.umask(0o077)
    need(os.geteuid()==0 and os.path.isfile('/usr/bin/docker'),'Expected a privileged Docker host.')
    os.environ['PATH']='/usr/sbin:/usr/bin:/sbin:/bin'
    for k in list(os.environ):
        if k.startswith(('DOCKER_', 'COMPOSE_')):os.environ.pop(k)
    need(run(['getenforce'])=='Enforcing','Expected SELinux enforcing.')
    need(run(['docker','context','show'])=='default','Expected the local default Docker context.')
    directory(APP,0)
    lock=os.open(APP,os.O_DIRECTORY|os.O_RDONLY)
    try:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if mode=='plan':
            candidate()
            status('No configuration changes. Apply briefly interrupts Homepage.')
        elif mode=='apply':apply()
        elif mode=='verify':verify()
        elif mode=='rollback':rollback()
    finally:os.close(lock)

def parse_status(output):
    text=output.decode(errors='replace')
    rows=text.splitlines()
    for marker in ('| CHANGED => ', '| FAILED! => ', '| SUCCESS => ', '| FAILED => '):
        if marker in text:
            try:
                obj,_=json.JSONDecoder().raw_decode(text.split(marker,1)[1].lstrip())
                rows=obj.get('stdout','').splitlines()
                break
            except (ValueError,TypeError,AttributeError):
                continue
    return [s[5:] for s in rows if re.fullmatch(r'HP22 [A-Za-z0-9 .,/-]+',s)]

def controller(mode):
    import pwd, shutil
    need(socket.gethostname().split('.')[0]=='alma-mgmt' and pwd.getpwuid(os.getuid()).pw_name=='izaman',
         'Run as izaman on Alma-MGMT without sudo.')
    src=Path(__file__).resolve()
    need(src==Path('/home/izaman/phase2-homepage.py') and src.stat().st_uid==os.getuid()
         and not src.stat().st_mode&0o022,'Save as ~/phase2-homepage.py and restrict write permissions.')
    need(PROJECT.resolve()==PROJECT and (PROJECT/'inventory.ini').is_file() and (PROJECT/'ansible.cfg').is_file()
         and shutil.which('ansible'),'Expected the original project and Ansible.')
    env=dict(os.environ,ANSIBLE_CONFIG=str(PROJECT/'ansible.cfg'),ANSIBLE_HOST_KEY_CHECKING='True',
             ANSIBLE_NOCOLOR='1',ANSIBLE_RETRY_FILES_ENABLED='False',ANSIBLE_VERBOSITY='0')
    cmd=['ansible','kuma-homepage','-i','inventory.ini','--limit','kuma-homepage','-b',
         '-m','ansible.builtin.script','-a',str(src)+' remote-'+mode+' executable=/usr/bin/python3']
    print('Homepage only / '+mode,flush=True)
    result=subprocess.run(cmd,cwd=PROJECT,env=env,capture_output=True,stdin=subprocess.DEVNULL)
    lines=parse_status(result.stdout)
    for line in lines:print(line)
    if not lines:
        raise Stop('No remote result. Check Ansible and SSH. Use verify before retrying an interrupted apply.')
    if result.returncode:sys.exit(1)

if __name__=='__main__':
    try:
        action=sys.argv[1] if len(sys.argv)>1 else 'plan'
        need(len(sys.argv)<=2,'Use plan, apply, verify or rollback.')
        if action in MODES:controller(action)
        elif action.startswith('remote-') and action[7:] in MODES:remote(action[7:])
        else:raise Stop('Use plan, apply, verify or rollback.')
    except Stop as exc:
        status(str(exc))
        sys.exit(1)
    except Exception:
        status('Stopped on an unexpected input or system error. No raw output shown. Verify current state.')
        sys.exit(1)
