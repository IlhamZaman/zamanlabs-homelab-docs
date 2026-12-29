# How I maintain my Jellyfin K3s servers

I run this procedure as `izaman` on Alma-MGMT to review Debian packages on VMs 240, 243 and 244. I use [my VM and alias table](phase-4-rolling-k3s-updates.md#how-i-match-a-vm-to-an-inventory-entry) to match each proposal to the right server.

[Harry’s weekly job](../../ai/hogwarts/weekly-maintenance.md) still checks these VMs, backs up their configurations and reports pending reboots. I handle their package updates separately. I use a different change window for K3s version upgrades and reboots.

**My last live result on December 27, 2026** was zero packages proposed and zero kept back on all three VMs. I tested the approval sequence offline. I haven’t observed this controller recover from a real package change or reboot.

## 1. I check the local plan

```bash
cd ~/homelab/ansible
python3 -I scripts/maintenance-k3s.py plan
```

I expect the local checks to accept my inventory and playbooks, print both possible orders and finish with `PLAN OK`. The plan checks syntax and host selection without contacting the cluster. If it rejects a file, I compare the change with [my Phase 4 record](phase-4-rolling-k3s-updates.md) before I trust a new version.

## 2. I refresh the package lists and review the proposals

I check that weekly maintenance and backups are idle. In the same directory, I run the following command in an interactive terminal.

```bash
python3 -I scripts/maintenance-k3s.py refresh
```

I type `REFRESH` to continue. Pressing Enter at the prompt cancels. This step writes APT indexes and can run configured update hooks. It cannot request a package installation.

I expect four full checks. The first identifies the active Jellyfin pod and records the etcd cluster, members and leader. The other three follow each VM’s refresh and simulation. I start with VM 244, then check the inactive Jellyfin server and finish with the active server. With Jellyfin on VM 240, that gives me **244 → 243 → 240**. With Jellyfin on VM 243, I get **244 → 240 → 243**.

On each VM I check for a pending reboot and audit dpkg. I refresh the indexes with `apt-get --error-on=any update` and simulate `apt-get --simulate --no-remove dist-upgrade`. I review the package names, target versions, architectures and kept-back count.

| What I see | What I do |
|---|---|
| `REFRESH OK`, zero proposed, zero kept back | I record the result and finish here. |
| Any packages kept back | I investigate those first, even if the proposed count is zero. |
| Proposed changes with none kept back | I review them and decide when I can tolerate an interruption. |
| Missing output, a warning that stops the script or a failed check | I follow [my stop procedure](#what-i-do-if-a-run-stops). |

## 3. I approve a live patch only when I have work to do

**This command can install packages and restart services.** Before I use it, I arrange a maintenance window, verify console access and check that I can recover my data. I check [the configuration backup and receipt](backup-and-restore.md) separately from the etcd snapshot and Jellyfin application data. I can’t rebuild the cluster’s data from a configuration receipt alone.

```bash
cd ~/homelab/ansible
python3 -I scripts/maintenance-k3s.py patch
```

1. I type `BACKUPS VERIFIED` only after I’ve verified recovery options myself. The script checks for a competing project lock and backup marker, but it doesn’t create or validate a new backup.
2. I let the controller refresh and simulate all three nodes again. It skips hosts with no work and exits if the total is zero. My earlier refresh grants no approval.
3. I review the exact list for the next VM. I type `PATCH` followed by a space and the exact alias shown. For example, I would type `PATCH jellyfin-k3s-control-plane` only for VM 244. I can cancel at any prompt. Earlier completed steps stay in effect.
4. Before installation, the controller samples the cluster again and checks the 30-minute review period measured from the start of this run’s review. It uses a single-host limit, `serial: 1` and `any_errors_fatal: true`. It compares a fresh simulation with the approved list and checks the package names, versions and architectures of the archives before dpkg runs. It rejects removals and changes to the reviewed plan.
5. I wait for the package result and a fresh health sample. I expect all three servers and APIs, consistent etcd voters and leadership, the expected mounts, the same Ready Jellyfin placement, healthy Longhorn storage and a public HTTP 200 with `Healthy`. A reboot marker pauses the remaining steps for separate approval.

I don’t interrupt a running package transaction. The controller does not drain nodes, move Jellyfin, repair the cluster or reboot a VM. Even with a healthy endpoint, I check actual playback after a change.

## What I do if a run stops

- **Busy project or backup marker.** I identify the active job and let it finish. If a backup was interrupted, I inspect the staging directory and receipt before deciding how to recover. I never delete a lock just to get past the check.
- **SSH timeout or uncertain package result.** I check the affected VM from its console. I look for active APT and dpkg processes, review their logs and check `dpkg --audit` once they’re idle. A lost connection leaves the remote outcome uncertain. I pause further work on the other VMs.
- **Health or placement change.** I check node readiness, etcd membership and leadership, the pod, both replicas and the public endpoint. If the leader or pod moved, I investigate the cause and confirm stability before starting a fresh review.
- **Reboot required.** I stop and arrange a separately approved reboot for that one VM. I keep the generic reboot exclusion in place. I verify the node has returned and the cluster has recovered before reviewing any further package work.
- **Expired review or changed package list.** I discard the old approval and review a fresh proposal. Restoring an older controller cannot reverse a package change.

I record the affected VM, package versions, last successful check, reason for stopping and any remaining hosts. For a rebuild I use [my Jellyfin and Longhorn recovery notes](../../media/Jellyfin-K3s-Longhorn-Conversion.md).

## How I repeat the offline tests

From the root of this documentation repository I can test the [archived controller](scripts/README.md#phase-4) without a live Ansible inventory.

```bash
cd automation/ansible/scripts/phase-4
python3 -I -B phase4-recovery-tests.py phase4-maintenance.py
```

In Phase 5 I changed the checksums that the installed controller expects after updating `check-services.yml`. I keep the [Phase 5 copy](scripts/phase-5/installed/maintenance-k3s.py) separately. I use the original Phase 4 copy for this test because the test checks its exact bytes.

I expect an exact digest match, both placements, both no-work paths and 150 injected stops. I keep this result separate from my live maintenance record. For my first real patch I’ll record the health checks before and after the change, any reboot requirement and whether Jellyfin playback recovered.
