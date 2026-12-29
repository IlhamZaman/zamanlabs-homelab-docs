# Ansible Configuration Revamp

## Phase 4 of 8 | Rolling K3s Updates

**December 27, 2026** · **Completed** · Alma-MGMT and Jellyfin VMs 240, 243 and 244

When I checked the nine APT targets at the [end of Phase 3](phase-3-maintenance.md#37-how-i-verified-the-result), I found all three of my Jellyfin servers in the same play. Harry could update them together. All three vote in the same etcd cluster, and two of them hold the only two Longhorn replicas of my Jellyfin state volume. I wanted to check the whole cluster between machines.

I kept Harry’s weekly checks and backups. I took the three servers out of bulk updates and generic reboots, then installed a separate command on Alma-MGMT. **I now review and approve Jellyfin VM updates myself.**

I refreshed the package lists on all three VMs. APT proposed zero changes, so I had no packages to install. I verified the sequence and its stop conditions. **I still need to observe recovery after a real upgrade and a separately approved reboot.**

I use [my current maintenance procedure](jellyfin-k3s-maintenance.md) for the next run. The commands below record how I built it as `izaman` on Alma-MGMT. I keep the [Python files](scripts/README.md#phase-4) for reference because the early helpers expect files and names that I later changed.

## 4.1 How I grouped the three servers

I used [phase4-inventory.py](scripts/phase-4/phase4-inventory.py) to append one group to `inventory.ini`. I kept the existing Debian host entries so my original Linux checks would still find them.

```bash
cd ~
python3 -I phase4-inventory.py plan
python3 -I phase4-inventory.py apply && python3 -I phase4-inventory.py verify
```

I compared the full host lists. The group contained exactly three aliases. APT still selected nine hosts, generic reboots selected eleven and backups selected fourteen. All six reboot-report plays retained their original targets. That gave me a baseline for the exclusions.

### How I match a VM to an inventory entry

I initially grouped the old aliases. I standardized them in 4.4.2 after proving the rehearsal worked. I use this table when I compare an older backup with the current inventory.

| VMID | IP address | Original alias | Current Ansible alias | Kubernetes node |
|---|---|---|---|---|
| 240 | `192.168.1.240` | `jellyfin` | `jellyfin-k3s-main` | `jellyfin-main` |
| 243 | `192.168.1.243` | `jellyfin-k3s` | `jellyfin-k3s-failover` | `jellyfin-failover` |
| 244 | `192.168.1.244` | `jellyfin-k3s-ctrl-plane` | `jellyfin-k3s-control-plane` | `jellyfin-k3s-control-plane` |

I ended up with this group. I reused the existing host entries so that each VM still had just one inventory identity.

```ini
[jellyfin_k3s_cluster]
jellyfin-k3s-main
jellyfin-k3s-failover
jellyfin-k3s-control-plane
```

I kept `ansible_user=jellyfin` for all three. The [cluster I built in November](../../media/Jellyfin-K3s-Longhorn-Conversion.md) still has three K3s servers. I reserve VM 244 for control-plane and quorum duties. VMs 240 and 243 can run Jellyfin.

## 4.2 How I removed the two generic paths

I used [phase4-exclusions.py](scripts/phase-4/phase4-exclusions.py) to change the host patterns in `playbooks/update-apt.yml` and `playbooks/reboot-vms.yml`. I excluded `!jellyfin_k3s_cluster` and each individual alias. I kept the explicit exclusions as a second check if the group were omitted.

```bash
python3 -I phase4-exclusions.py plan
python3 -I phase4-exclusions.py apply && python3 -I phase4-exclusions.py verify
```

| What I checked | Before | After |
|---|---:|---:|
| Bulk APT targets | 9 | 6 |
| Generic VM and LXC reboot targets | 11 | 8 |
| Linux health targets | 14 | 14 |
| Configuration backup targets | 14 | 14 |
| Reboot-report plays | 6 | 6 |

I checked the actual aliases across 34 plays. All three servers stayed in health checks, backups and reboot reporting. I left both launchers alone. Adding `--limit` to the generic reboot playbook can only narrow its selection, so I can’t use that to reboot an excluded node.

## 4.3 What I checked before touching packages

I started with [phase4-health.py](scripts/phase-4/phase4-health.py). The plan checked local syntax and target selection. The preview contacted the three nodes and queried Jellyfin through its public address.

```bash
python3 -I phase4-health.py plan && python3 -I phase4-health.py preview
```

- I checked K3s and the local API on each server. I matched the three Ready nodes to their internal IPs, checked pressure and scheduling conditions, and checked which nodes could take the pod.
- On VMs 240 and 243 I found the expected CIFS mount at `/media/Network`. I checked the mount registration only. I didn’t read a media file or test playback.
- In the `media` namespace I found one Ready Jellyfin pod on `jellyfin-main`. The `jellyfin-state` claim was bound, its Longhorn volume was healthy and attached to that node, and I found a running replica on each storage node.
- I received HTTP 200 and the body `Healthy` from `https://jf.zaman-labs.dev/health`.

I added the independent etcd checks during the next step. An API readiness result alone didn’t tell me whether all three voters agreed.

## 4.4 How I implemented one-node maintenance

### 4.4.1 Why my first etcd check failed

My [first rehearsal](scripts/phase-4/superseded/phase4-rolling.py) passed its local plan, then stopped at `ETCD_HEALTH` on every VM before simulating APT. I had assumed the HTTPS health endpoint used port 2379. I checked the configured loopback listeners with [phase4-rolling-fix.py](scripts/phase-4/phase4-rolling-fix.py).

```bash
python3 -I phase4-rolling-fix.py diagnose
python3 -I phase4-rolling-fix.py plan && python3 -I phase4-rolling-fix.py preview
```

I confirmed the HTTPS health and readiness endpoint on `127.0.0.1:2382` on each server. I retained TLS verification and the local client credentials. I checked linearizable reads, all three voting members, the cluster ID and the leader. The corrected preview passed before and after the cached APT simulation. I didn’t change etcd or its listeners.

| Where I found the active pod | First VM | Second VM | Last VM |
|---|---|---|---|
| `jellyfin-main` | 244 | 243 | 240 |
| `jellyfin-failover` | 244 | 240 | 243 |

I put the active node last. If placement or the etcd membership or leader changes mid-run, I stop and review it. I don’t automatically reorder a run in progress.

### 4.4.2 How I renamed the hosts without breaking weekly maintenance

I had Harry check his scheduled jobs, scripts and report filters before I changed the inventory. His three current jobs had no hard-coded dependency on the old aliases. His parser accepted test recap and failure lines with all six names.

I used [phase4-names.py](scripts/phase-4/phase4-names.py) to make eight coordinated changes while maintenance was idle.

| File under `~/homelab/ansible/` | What I changed |
|---|---|
| `inventory.ini` | I renamed the three host entries and their three group memberships. |
| `playbooks/maintenance-linux.yml`, `maintenance-nas.yml` and `maintenance-backup.yml` | I updated all three sorted lists of the exact Linux targets. Changing the inventory alone would have blocked weekly maintenance. |
| `playbooks/check-services.yml` | I changed the control-plane target and all three delegated aliases. I preserved the Kubernetes node assertions. |
| `playbooks/update-apt.yml` and `playbooks/reboot-vms.yml` | I updated the individual exclusions and kept the group exclusion. |
| `playbooks/install-ohmyzsh.yml` | I renamed the keys indexed by `inventory_hostname` and kept the SSH username values. |

```bash
python3 -I phase4-names.py plan
python3 -I phase4-names.py apply && python3 -I phase4-names.py verify
python3 -I phase4-rolling-named.py plan && python3 -I phase4-rolling-named.py preview
```

I checked the proposed aliases across 35 plays, now including Oh My Zsh. I kept the [generated rehearsal](scripts/phase-4/phase4-rolling-named.py) with the new names. My guarded preview in 4.4.3 confirmed the order of 244, 243, then 240. I kept `jellyfin` as the deployment name, `app=jellyfin` as the selector and `jellyfin-state` as the PVC.

I had Harry update the Marauder’s Map, current IP inventory, operational memory, restore notes and major-upgrade runbook. He verified all 186 Map edges. I kept the native Debian procedure as history and left the retired cleaner disabled. Harry found an existing checksum mismatch in the archived IP inventory. I left that archive and its manifest untouched for separate review.

### 4.4.3 How I proved the rollout would stop

My first rehearsal sampled the cluster before and after the whole sequence. I wanted to catch a problem after the first VM, while the second VM was still untouched. I used [phase4-guarded.py](scripts/phase-4/phase4-guarded.py) to put a full check between steps.

```bash
python3 -I phase4-guarded.py plan &&
python3 -I phase4-guarded.py test-stop &&
python3 -I phase4-guarded.py preview
```

I tested both orders and six injected recovery failures locally. During `test-stop` I ran real health probes and simulated APT on VM 244. Once its follow-up check passed, I injected a mismatch in memory on Alma-MGMT. The controller stopped before the second simulation. I didn’t take a server down. A separate preview completed all three simulations and four health samples.

### 4.4.4 How I refreshed the indexes and installed the script

A cached simulation showed zero updates. I wanted to check that against the repositories. On my first refresh, the confirmation prompt raised `NameError` because I had missed the controller’s `import sys`. The plan had passed because it never asked for input. I added the import and reran the corrected [maintenance script](scripts/phase-4/phase4-maintenance.py).

```bash
python3 -I phase4-maintenance.py plan && python3 -I phase4-maintenance.py refresh
```

I typed `REFRESH`. Each VM reported **0 installs or upgrades and 0 kept back**. I stopped there. The refresh updated package indexes and simulated the transaction. I didn’t approve any package installation.

I then ran [phase4-install.py](scripts/phase-4/phase4-install.py) to install the verified copy in my live Ansible project.

```bash
python3 -I phase4-install.py plan &&
python3 -I phase4-install.py apply &&
python3 -I phase4-install.py verify
```

I verified `~/homelab/ansible/scripts/maintenance-k3s.py` at mode `0700`. The installer ran the local plan against both copies and checked both weekly launchers. A repeated check found the same file and left it in place. My v5 backup already includes the project’s `scripts/` directory.

## 4.5 How I verified recovery after each node

During the live refresh I checked the cluster before the first VM, then after VMs 244, 243 and 240 individually. All four checks passed. I saw three Ready servers, three consistent etcd voters, two running Longhorn replicas and one available Jellyfin instance on `jellyfin-main`. Each HTTP check returned 200 and `Healthy`.

I tested the package approval and recovery sequence offline for both possible placements. I also tested the two paths where no packages needed work. The live refresh didn’t exercise a service restart, pod move or reboot. I’ll record those results when I have a real change to make.

## 4.6 How I tested the safeguards

I ran [phase4-recovery-tests.py](scripts/phase-4/phase4-recovery-tests.py) against the installed file. It verified the script’s exact digest before loading its logic. It used synthetic responses and blocked subprocesses and network calls.

```bash
python3 -I ~/phase4-recovery-tests.py
```

I tested node readiness and pressure, missing mounts, API errors, etcd disagreement, changes in pod placement, failed Longhorn replicas, unhealthy HTTP responses, package errors, reboot markers, cancelled approvals, expired reviews and competing jobs.

**All 150 injected stop cases passed.** In each case I checked that the controller requested no later package step. I didn’t run 150 failures against the live cluster.

## How I would recover from a bad change

I keep my original files under `~/homelab/ansible-originals/`. I stop competing jobs and compare the current files with the right version before deciding what to restore.

| Directory | What I preserved |
|---|---|
| `phase4-inventory/` | The inventory before I created the group |
| `phase4-exclusions/` | The two generic playbooks before I excluded the cluster |
| `phase4-names/` | All eight files immediately before the rename |

For a partial rename I keep maintenance paused and review `python3 -I ~/phase4-names.py plan`. If the files still match the reviewed versions, `python3 -I ~/phase4-names.py rollback` restores the earlier aliases and matching playbooks together. I then use the earlier rehearsal and reconcile Harry’s references. Rolling back the exclusions would expose the cluster to generic maintenance again.

If I only need to retire the standalone helper, I can set it aside after checking that it’s idle. The weekly launcher never invokes it. Restoring a script won’t undo an OS upgrade. For interrupted maintenance I follow [my stop and recovery procedure](jellyfin-k3s-maintenance.md#what-i-do-if-a-run-stops).

That brought me to **4 of 8 phases**. I reused these health checks across the lab in [Phase 5](phase-5-health-checks-and-failure-reporting.md).
