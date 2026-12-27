#!/usr/bin/env python3
"""Ansible Configuration Revamp 2.4. Run as izaman on Alma-MGMT.
plan (default) or apply or rollback. Local files only. No play execution.
Only changes known, SHA-256-matched versions of four files. The review command
uses local syntax checks with a dummy inventory. No log contents are printed.
"""
import fcntl, hashlib, os, pwd, re, shutil, socket, stat, subprocess, sys, tempfile
from pathlib import Path

BASE=Path('/home/izaman/homelab')
ROOT=BASE/'ansible'
PLAYS=ROOT/'playbooks'
SAVE=BASE/'ansible-originals/phase2-logging'
SOURCES={
 'check-services.yml':'da7d0e3afd27aa03e7ebf83c0a16a883f56985345501a067b8ca4b824cfeef4f',
 'tasks/check-docker-application.yml':'b4aa67da1f02fbfa93baa595e543228a01f42dee7512e23d7f65de8ea28699aa',
 'truenas-health-check.yml':'562795d6f05f4a9ea7a76a1c6f9a16a196fbee43c9371ebaada9a704110fd949',
 'update-truenas.yml':'4dcc500f8e9bc6add4936e9a8545eb8c6478377bfa659da0c9496c9dcfe75c4d',
}
MASK={
 'check-services.yml':[
    'Query Jellyfin deployment','Parse Jellyfin deployment data',
    'Query Jellyfin state PVC','Parse Jellyfin state PVC data',
    'Query Jellyfin Longhorn volume','Parse Jellyfin Longhorn volume data',
    'Check public Jellyfin service path','Query TrueNAS services',
    'Query TrueNAS File Browser app state','Extract File Browser state without exposing app configuration'],
 'tasks/check-docker-application.yml':['Check application HTTP endpoint'],
 'truenas-health-check.yml':['Get TrueNAS active alerts','Parse TrueNAS alerts'],
 'update-truenas.yml':['Get TrueNAS update status','Parse TrueNAS update status',
    'Set TrueNAS update facts','Apply TrueNAS update'],
}

class Stop(Exception):pass
def require(ok,msg):
    if not ok:raise Stop(msg)

def once(s,old,new):
    require(s.count(old)==1,'Unexpected task layout. No patch generated.')
    return s.replace(old,new,1)

def patch(name,data):
    s=data.decode()
    for task in MASK[name]:
        header='    - name: '+task+'\n'
        pos=s.index(header)+len(header)
        body=s[pos:].split('\n\n',1)[0]
        extra='      diff: false\n'
        if '      no_log: true' not in body:
            extra+='      no_log: true\n'
        # Place directives after the module arguments to keep the module first.
        s=once(s,header+body,header+body.rstrip('\n')+'\n'+extra.rstrip('\n')+('\n' if body.endswith('\n') else ''))
    if name=='check-services.yml':
        start=s.index('    - name: Show TrueNAS services raw output')
        end=s.index('    - name: Query TrueNAS File Browser app state',start)
        s=s[:start]+"""    - name: Reduce TrueNAS service data to counts
      ansible.builtin.set_fact:
        phase2_service_counts: >-
          {{ ((rows | length | string) ~ ' listed, ' ~
              (rows | selectattr('state', 'defined') | selectattr('state', 'equalto', 'RUNNING') | list | length | string) ~ ' running')
             if rows is sequence and rows is not mapping and rows is not string else 'UNKNOWN' }}
      vars:
        rows: "{{ truenas_services_raw.stdout | trim | from_json }}"
      when: truenas_services_raw.rc == 0 and (truenas_services_raw.stdout | trim | length) > 0
      no_log: true
      diff: false

    - name: Show only the TrueNAS service summary
      ansible.builtin.debug:
        msg: "TrueNAS services: {{ phase2_service_counts | default('UNKNOWN') }}"

"""+s[end:]
        s=once(s,'TrueNAS File Browser state is {{ filebrowser_app_state }}','TrueNAS File Browser did not report RUNNING')
        s=once(s,'TrueNAS middleware ready: {{ truenas_ready.stdout | trim }}',
               '''TrueNAS middleware ready: {{ (truenas_ready.stdout | trim | lower) if (truenas_ready.stdout | trim | lower) in ['true', 'false'] else 'UNKNOWN' }}''')
        s=once(s,'    - name: Check TrueNAS middleware readiness\n',
                 '    - name: Check TrueNAS middleware readiness\n      no_log: true\n      diff: false\n')
    elif name=='truenas-health-check.yml':
        s=once(s,'truenas_alerts: "{{ truenas_alerts_raw.stdout | trim | from_json }}"',
               '''phase2_alert_count: "{{ (rows | length) if rows is sequence and rows is not mapping and rows is not string else 'UNKNOWN' }}"
      vars:
        rows: "{{ truenas_alerts_raw.stdout | trim | from_json }}"''')
        s=once(s,'truenas_alerts | default([]) | length',"phase2_alert_count | default('UNKNOWN')")
    elif name=='update-truenas.yml':
        s=once(s,"TrueNAS update status error: {{ truenas_update_status.error | default('unknown error') }}",
               "TrueNAS update status failed. Check the TrueNAS update screen privately.")
    return s.encode()

def check_dir(p):
    info=p.lstat()
    require(p.resolve()==p and stat.S_ISDIR(info.st_mode) and info.st_uid==os.getuid()
            and not info.st_mode&0o022, 'Review directory ownership or permissions: '+p.name)

def read(p):
    check_dir(p.parent)
    st=p.lstat()
    require(p.resolve()==p and stat.S_ISREG(st.st_mode) and st.st_nlink==1 and
            st.st_uid==os.getuid() and not st.st_mode&0o022 and st.st_size<250000,
            'Review file ownership, links or permissions: '+p.name)
    return p.read_bytes()

def original(folder):
    rows={}
    for name,sha in SOURCES.items():
        data=read(folder/name)
        require(hashlib.sha256(data).hexdigest()==sha, 'Source differs from the reviewed copy: '+name+'. Nothing overwritten.')
        rows[name]=data
    return rows

def flags():
    env=dict(os.environ, ANSIBLE_CONFIG=str(ROOT/'ansible.cfg'),ANSIBLE_NOCOLOR='1')
    r=subprocess.run(['ansible-config','dump'],env=env,cwd=ROOT,capture_output=True,timeout=60)
    text=r.stdout.decode(errors='replace') if r.returncode==0 else ''
    for k in ['DEFAULT_DEBUG','DISPLAY_ARGS_TO_STDOUT','DIFF_ALWAYS','DEFAULT_LOG_PATH','CACHE_PLUGIN']:
        m=re.search(r'^'+k+r'\([^\n]*?\) = (.*)$',text,re.M)
        state='unknown'
        if m:
            val=m[1].strip()
            if k=='DEFAULT_LOG_PATH':state='unset' if val in ('None','') else 'configured'
            elif k=='CACHE_PLUGIN':state='memory' if val=='memory' else 'other'
            elif val in ('True','False'):state=val
        print(k+'='+state)
        if k=='DEFAULT_DEBUG':require(state=='False','Review Ansible debug mode before proceeding.')

def syntax(files):
    with tempfile.TemporaryDirectory(prefix='ansible-log-check-') as d:
        tmp=Path(d)
        for name,data in files.items():
            p=tmp/name
            p.parent.mkdir(exist_ok=True)
            p.write_bytes(data)
        (tmp/'ansible.cfg').write_text('[defaults]\nretry_files_enabled = false\n')
        (tmp/'check-include.yml').write_text(
            '- hosts: localhost\n  gather_facts: false\n  tasks:\n    - ansible.builtin.import_tasks: tasks/check-docker-application.yml\n')
        env={key:v for key,v in os.environ.items() if not key.startswith('ANSIBLE_')}
        env.update(ANSIBLE_CONFIG=str(tmp/'ansible.cfg'),ANSIBLE_LOCAL_TEMP=str(tmp/'local'),
                   ANSIBLE_NOCOLOR='1',ANSIBLE_DEBUG='False')
        for n in [x for x in files if '/' not in x]+['check-include.yml']:
            result=subprocess.run(['ansible-playbook','--syntax-check','-i','localhost,',str(tmp/n)],
                                  cwd=tmp,env=env,capture_output=True,timeout=90)
            require(result.returncode==0,'Isolated syntax check failed for '+n)
            print('Syntax OK: '+(n if n!='check-include.yml' else 'tasks/check-docker-application.yml'))

def replace(p,old,new):
    require(read(p)==old,'Concurrent edit. Stopped: '+p.name)
    st=p.stat()
    fd,tmp=tempfile.mkstemp(dir=p.parent,prefix='.phase2-')
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(new)
            f.flush()
            if os.fstat(fd).st_gid!=st.st_gid:os.fchown(fd,-1,st.st_gid)
            shutil.copystat(p,tmp,follow_symlinks=False)
            os.utime(tmp,None)
            if 'security.selinux' in os.listxattr(p):
                require(os.getxattr(p,'security.selinux')==os.getxattr(tmp,'security.selinux'),
                        'File security label mismatch. Stopped.')
            os.fsync(fd)
        require(read(p)==old,'File changed during staging.')
        os.replace(tmp,p)
    finally:
        if os.path.lexists(tmp):os.unlink(tmp)

def install(before,after):
    done=[]
    try:
        for n in SOURCES:
            replace(PLAYS/n,before[n],after[n])
            done.append(n)
        require(all(read(PLAYS/n)==after[n] for n in SOURCES),'Readback failed.')
    except BaseException:
        failed=[]
        for n in reversed(done):
            try:replace(PLAYS/n,after[n],before[n])
            except BaseException:failed.append(n)
        if failed:raise Stop('Manual recovery required for '+', '.join(failed)+'. Check '+str(SAVE))
        raise

def action(mode):
    check_dir(ROOT)
    check_dir(PLAYS)
    check_dir(SAVE.parent)
    require(not os.path.lexists(BASE/'ansible-backups/.backup-active'),'Wait for active backup to finish.')
    if os.path.lexists(SAVE):
        check_dir(SAVE)
        base=original(SAVE)
    else:
        require(mode!='rollback','No saved originals.')
        base=original(PLAYS)
    updated={n:patch(n,b) for n,b in base.items()}
    current={n:read(PLAYS/n) for n in SOURCES}
    if mode=='rollback':
        require(all(current[n] in (base[n],updated[n]) for n in SOURCES),
                'Local edits since installation. No rollback performed.')
        if current==base:
            print('Already restored.')
            return
        syntax(base)
        install(current,base)
        print('Original four files restored. Private backup retained.')
        return
    flags()
    if current==updated:
        syntax(current)
        print('Already installed. Nothing to change.')
        return
    require(current==base,'Local edits or a partial installation detected. No changes made.')
    syntax(updated)
    print('Plan: protect K3s JSON, HTTP results and TrueNAS responses. Show counts or UNKNOWN.')
    print('No changes to backup-configs.yml, update commands or reboot conditions.')
    if mode=='plan':
        print('PLAN OK. No project files changed. No managed hosts contacted.')
        return
    if not os.path.lexists(SAVE):
        SAVE.mkdir(mode=0o700)
        (SAVE/'tasks').mkdir(mode=0o700)
        for n,b in base.items():
            with (SAVE/n).open('xb') as f:
                f.write(b)
                f.flush()
                os.fsync(f.fileno())
    require(original(SAVE)==base,'Private backup verification failed.')
    install(base,updated)
    print('Installed and verified four local files. No managed hosts contacted.')
    print('Private originals: '+str(SAVE))

def main():
    mode=sys.argv[1] if len(sys.argv)>1 else 'plan'
    require(mode in ('plan','apply','rollback') and len(sys.argv)<=2,'Use plan, apply or rollback.')
    require(socket.gethostname().split('.')[0]=='alma-mgmt' and pwd.getpwuid(os.getuid()).pw_name=='izaman',
            'Run as izaman on Alma-MGMT without sudo.')
    os.umask(0o077)
    check_dir(ROOT)
    fd=os.open(ROOT,os.O_DIRECTORY|os.O_RDONLY)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        action(mode)
    finally:os.close(fd)

if __name__=='__main__':
    try:main()
    except Stop as exc:sys.exit('Stopped. '+str(exc))
    except (OSError,subprocess.TimeoutExpired,ValueError) as exc:
        sys.exit('Stopped. Check paths, ownership and Ansible availability. Error type: '+type(exc).__name__)
