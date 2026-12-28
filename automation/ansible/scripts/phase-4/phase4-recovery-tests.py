#!/usr/bin/env python3
"""Offline checks for Ansible Configuration Revamp 4.5 and 4.6.

Run as izaman: python3 -I phase4-recovery-tests.py
Only the pinned maintenance-k3s.py is read. No actual Ansible, package, SSH,
Kubernetes or web requests. Synthetic data exercises the controller's patch
branch and health decisions. This cannot verify real patch/reboot recovery.
"""
import contextlib
import fcntl
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from unittest.mock import patch

DIGEST='63d13bf05d78525098fb8f84835ac366845dc858aba84c0cadafd3f4237191de'
INSTALLED=Path('/home/izaman/homelab/ansible/scripts/maintenance-k3s.py')
MAIN='jellyfin-k3s-main'
OTHER='jellyfin-k3s-failover'
CONTROL='jellyfin-k3s-control-plane'
HOSTS={MAIN:('jellyfin-main','192.168.1.240'),
       OTHER:('jellyfin-failover','192.168.1.243'),
       CONTROL:('jellyfin-k3s-control-plane','192.168.1.244')}

def check(ok,message):
    if not ok:
        raise RuntimeError(message)

def offline(event,args):
    if event.startswith(('subprocess.', 'socket.', 'os.exec', 'os.spawn','os.posix_spawn','os.system','os.fork')):
        raise RuntimeError('External execution or networking blocked: '+event)

def fixture(active,fault):
    node=HOSTS[active][0]
    if fault=='move':
        node=HOSTS[OTHER if active==MAIN else MAIN][0]
    nodes=[]
    for alias,(name,ip) in HOSTS.items():
        labels={'node-role.kubernetes.io/control-plane':'true','node-role.kubernetes.io/etcd':'true'}
        spec={}
        if alias==CONTROL:
            spec['taints']=[dict(key='dedicated',value='control-plane',effect='NoSchedule')]
        else:
            labels['jellyfin-capable']='true'
        conditions={'Ready':'True','DiskPressure':'False','MemoryPressure':'False','PIDPressure':'False'}
        if alias==MAIN:
            if fault=='node':conditions['Ready']='False'
            if fault=='pressure':conditions['DiskPressure']='True'
            if fault=='cordon':spec['unschedulable']=True
        nodes.append(dict(metadata=dict(name=name,labels=labels),spec=spec,status=dict(
            conditions=[dict(type=k,status=v) for k,v in conditions.items()],
            addresses=[dict(type='InternalIP',address=ip)])))
    dep=dict(metadata=dict(generation=1),spec=dict(replicas=1),status=dict(
        observedGeneration=1,replicas=1,updatedReplicas=1,readyReplicas=1,availableReplicas=int(fault!='deployment')))
    pod=dict(metadata={},spec=dict(nodeName=node,volumes=[dict(persistentVolumeClaim=dict(claimName='jellyfin-state'))]),
             status=dict(phase='Running',conditions=[dict(type='Ready',status='False' if fault=='pod' else 'True')]))
    pvc=dict(metadata={},spec=dict(volumeName='vol-test'),status=dict(phase='Pending' if fault=='pvc' else 'Bound'))
    vol=dict(metadata={},spec=dict(numberOfReplicas=2),status=dict(currentNodeID=node,
             state='attached',robustness='degraded' if fault=='volume' else 'healthy'))
    copies=[dict(metadata={},spec=dict(volumeName='vol-test',nodeID=HOSTS[x][0],healthyAt='ok'),
                 status=dict(currentState='running')) for x in (MAIN,OTHER)]
    if fault=='replica':copies.pop()
    return {'nodes':dict(items=nodes),'deployment':dep,'pods':dict(items=[pod]),'pvc':pvc,
            'volumes.longhorn.io':vol,'replicas.longhorn.io':dict(items=copies)}

def health(probes,active,fault):
    # Call the shipped probe and etcd membership functions on synthetic inputs.
    data=fixture(active,fault)
    probes['get']=lambda kind,*args:data[kind]
    probes['kube']=lambda *args:b'error' if fault=='api' else b'ok'
    probes['command']=lambda *args:b'inactive' if fault=='service' else b'active'
    probes['mounted']=lambda:fault!='mount'
    peers=[dict(name=name,ID=i,peerURLs=['https://'+ip+':2380']) for i,(name,ip) in enumerate(HOSTS.values(),1)]
    if fault=='learner':peers[0]['isLearner']=True
    listing={'header':{'cluster_id':101},'members':peers}
    out=[]
    for i,alias in enumerate(HOSTS,1):
        if fault=='missing' and i==2:continue
        status=dict(header=dict(cluster_id=101,member_id=i),leader=2 if fault=='leader' or (fault=='split' and i==2) else 1)
        try:
            result=probes['probe'](alias,HOSTS)
            probes['stage']='ETCD_MEMBERS'
            view=probes['etcd_view'](alias,HOSTS,status,listing)
            token='0 '+result+':2382:'+view
        except ValueError:
            token='1 BLOCK_'+probes['stage']+':NA'
        out.append(json.dumps({'msg':'K44 '+alias+' '+token}))
    return 0,'\n'.join(out)

FAILURES={'node':'NODES','pressure':'NODES','cordon':'NODES','service':'SERVICE',
          'api':'API','mount':'MOUNT','deployment':'DEPLOYMENT','pod':'POD','pvc':'PVC',
          'volume':'VOLUME','replica':'REPLICAS','learner':'ETCD_MEMBERS','missing':'incomplete output',
          'split':'leader disagreement','leader':'Cluster state drift','move':'Cluster state drift',
          'http':'HTTP 503','body':'unexpected body','reboot':'separate reboot approval',
          'apt':'PATCH_FAILED','changed':'PLAN_CHANGED','unknown':'unverified package result',
          'cancel':'cancelled fixture','busy':'project lock is busy','backup':'Backup lock present',
          'index':'INDEX_FAILED','pending':'REBOOT_PENDING','held':'kept-back packages',
          'expired':'Review expired'}

def scenario(g,probes,root,active,fault='',position=0):
    order=[CONTROL,OTHER,MAIN] if active==MAIN else [CONTROL,MAIN,OTHER]
    steps=[]; approvals=[]; events=[]
    state={'post':False,'fault':''}
    def confirm(phrase):
        if phrase=='BACKUPS VERIFIED':return
        check(phrase.startswith('PATCH '),'Unknown confirmation')
        alias=phrase[6:]
        approvals.append(alias)
        if fault=='cancel' and len(approvals)==position:
            raise SystemExit('cancelled fixture')
    def execute(cmd,d,env,timeout):
        book=cmd[3]
        if cmd[-1] in ('--list-hosts','--syntax-check'):
            names=[cmd[-2]] if cmd[-3]=='--limit' else list(HOSTS)
            return 0,' hosts ('+str(len(names))+'):\n    '+'\n    '.join(names)+'\n'
        if book=='probe.yml':
            post=state['post']
            state['fault']=fault if post and len(steps)==position else ''
            state['post']=False
            events.append('sample')
            return health(probes,active,state['fault'])
        check(cmd[-2]=='--limit' and cmd[-1] in HOSTS,'Invalid single-host limit')
        alias=cmd[-1]
        play=json.loads((d/book).read_text())[0]
        check(play['serial']==1 and play['any_errors_fatal'] is True,'Missing single-node controls')
        if book=='refresh.yml':
            events.append('refresh '+alias)
            value={'index':'INDEX_FAILED','pending':'REBOOT_PENDING','held':'FRESH:1:apt=1@amd64',
                   'empty':'FRESH:0:NONE'}.get(fault,'FRESH:0:apt=1@amd64')
        else:
            check(book==alias+'.yml' and approvals[-1]==alias,'Wrong host or approval')
            events.append('patch '+alias)
            steps.append(alias)
            state['post']=True
            value={'reboot':'REBOOT_REQUIRED','apt':'PATCH_FAILED','changed':'PLAN_CHANGED',
                   'unknown':'UNKNOWN'}.get(fault,'PATCHED') if len(steps)==position else 'PATCHED'
        return int(value in ('INDEX_FAILED','REBOOT_PENDING','PATCH_FAILED','PLAN_CHANGED')),json.dumps({'msg':'APT444 '+alias+' '+value})
    class Response:
        def __init__(self,host,timeout):
            check(host=='jf.zaman-labs.dev','Unexpected public endpoint')
        def request(self,verb,path,headers):
            check((verb,path)==('GET','/health'),'Unexpected HTTP request')
            events.append('http')
        def getresponse(self):
            self.status=503 if state['fault']=='http' else 200
            return self
        def read(self,size):return b'bad' if state['fault']=='body' else b'Healthy'
        def close(self):pass
    g.update(ROOT=root,local_inputs=lambda:b'fixture',execute=execute,confirm=confirm)
    block=root.parent/'ansible-backups/.backup-active'
    if fault=='backup':block.touch()
    reason=''
    with contextlib.ExitStack() as stack:
        if fault=='busy':
            fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY)
            stack.callback(os.close,fd)
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if fault=='expired':
            from types import SimpleNamespace
            clock=iter((0,1900))
            stack.enter_context(patch.dict(g,time=SimpleNamespace(monotonic=lambda:next(clock))))
        stack.enter_context(patch.object(http.client,'HTTPSConnection',Response))
        stack.enter_context(patch.object(g['shutil'],'which',return_value='/offline/ansible-playbook'))
        capture=stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        try:g['run']('patch')
        except SystemExit as e:reason=str(e)
    if fault=='backup':block.unlink()
    label=f'{active}, {fault or "healthy"}, step {position}'
    if fault in FAILURES:
        check(FAILURES[fault] in reason,label+' unexpected stop reason: '+reason)
        count=position-1 if fault=='cancel' else position
        check(steps==order[:count],label+' unexpected package step')
        check(len(approvals)<=position+(1 if fault=='expired' else 0),label+' prompted for another node')
        check('PATCH OK' not in capture.getvalue(),label+' false success')
    else:
        check(not reason,label+' '+reason)
        expected=['sample','http']
        for alias in order:expected+=['refresh '+alias,'sample','http']
        if fault=='empty':
            check(not steps and not approvals,'No-work run requested approval')
        else:
            check(steps==approvals==order,'Wrong package order or approval')
            for alias in order:expected+=['sample','http','patch '+alias,'sample','http']
            check('PATCH OK' in capture.getvalue(),'Missing successful completion')
        check(events==expected,'Missing or misordered health sample: '+label)
    if fault in ('backup','busy'):check(not events,'Activity while locked')

def main():
    check(len(sys.argv)<=2,'Optional argument: path to maintenance-k3s.py')
    path=Path(sys.argv[1]) if len(sys.argv)==2 else INSTALLED
    st=path.lstat()
    check(stat.S_ISREG(st.st_mode) and st.st_size<100000,'Unexpected script type or size')
    source=path.read_bytes()
    check(hashlib.sha256(source).hexdigest()==DIGEST,'Unrecognized file. No code loaded.')
    print('PASS: exact Phase 4.4.4 controller digest.')
    sys.addaudithook(offline)
    g={'__name__':'offline_fixture'}
    exec(compile(source,'<verified maintenance script>','exec'),g)
    check(g['NODES']==HOSTS,'Unexpected node mapping')
    probes={}
    exec(compile(g['PROBE'].split('stage = "PROBE"')[0],'<probe definitions>','exec'),probes)
    with tempfile.TemporaryDirectory(prefix='phase4-offline-') as temp:
        root=Path(temp)/'ansible'
        root.mkdir()
        (root.parent/'ansible-backups').mkdir()
        for active in (MAIN,OTHER):
            scenario(g,probes,root,active)
            scenario(g,probes,root,active,'empty')
        print('4.5 PASS: both placements, before/after health and HTTP order, both no-work paths.')
        count=0
        for active in (MAIN,OTHER):
            for fault in FAILURES:
                positions=[0] if fault in ('busy','backup','index','pending','held','expired') else (1,2,3)
                for position in positions:
                    scenario(g,probes,root,active,fault,position)
                    count+=1
        print('4.6 PASS:',count,'injected stop cases. No later package step was requested.')
    print('OFFLINE ONLY. Synthetic inputs. Real patch and reboot recovery remain untested.')

if __name__=='__main__':
    os.umask(0o077)
    try:main()
    except (OSError,RuntimeError) as exc:raise SystemExit('STOP: '+str(exc))
