# Ansible Configuration Revamp | Python scripts

I saved 43 Python files across five phases. I kept the deployment helpers, the earlier attempts that explain what changed and four copies of the final Phase 5 controller scripts. The walkthroughs show where I ran each command, what I saw and why I made the next change.

**I don’t run these scripts in sequence.** Several expect a specific earlier version of a file. For example, my Phase 3.5 helper expects the 1,168-byte launcher I replaced in Phase 3.6. If a check stops on a mismatch, I compare the versions before doing anything else.

I ran these as `izaman`. I kept the original paths, private IPs, inventory aliases and file checksums in the source. The copies here are for reference. Some helpers also check their own location. For example, I ran the Homepage migration from `/home/izaman/phase2-homepage.py`.

## Phase 1

[How I backed up and restored my configurations](../phase-1-configuration-backups.md)

I used [finish-phase1.py](phase-1/finish-phase1.py) once to promote v5 to `backup-configs.yml`. After I typed `PROMOTE`, it archived the old plaintext files in Restic, restored them for comparison and removed the verified copies. I kept the snapshots and private rollback files. For routine recovery I follow [my restore procedure](../backup-and-restore.md).

## Phase 2

[How I isolated credentials and reduced sensitive output](../phase-2-secrets.md) · [How I checked the Homepage widget](../../../monitoring/homepage-proxmox-token.md)

| Script | What I used it for |
|---|---|
| [phase2-audit.py](phase-2/phase2-audit.py) | I scanned the controller project and checked the live Homepage configuration. I reviewed counts, permissions and how the widgets referenced credentials. |
| [phase2-homepage.py](phase-2/phase2-homepage.py) | I moved the Proxmox secret into a private file, mounted it read-only and checked that Homepage could read it. I could roll back this change only while the original value was still in place. |
| [phase2-rotate.py](phase-2/phase2-rotate.py) | I regenerated the dedicated token in Proxmox, entered the new value at the hidden prompt and checked the widget. I kept the value out of the script. |
| [phase2-logging.py](phase-2/phase2-logging.py) | I changed four local Ansible files to hide raw K3s, HTTP and TrueNAS responses while retaining the summaries I use for troubleshooting. |

## Phase 3

[How I added maintenance and reboot safeguards](../phase-3-maintenance.md) · [How I verified Harry’s reporting](../../../ai/hogwarts/weekly-maintenance.md)

**I retired the first TrueNAS script.** Its shortened preview passed, then the installed playbook failed in check mode. I kept that script under `superseded/` to document the rollback. I used the corrected version for the replacement.

| Step | Script | What I used it for |
|---|---|---|
| 3.2 | [phase3-reboots.py](phase-3/phase3-reboots.py) | I added single-host checks to four manual reboot wrappers and tested accepted and rejected targets. |
| 3.3 | [phase3-truenas.py](phase-3/superseded/phase3-truenas.py) | **Superseded.** I used its rollback mode to restore my Phase 2.4 playbook. I won’t apply this revision again. |
| 3.3.1 | [phase3-truenas-fix.py](phase-3/phase3-truenas-fix.py) | I previewed the full candidate against TrueNAS with both update and reboot flags disabled. I kept automatic updates and reboots enabled for scheduled maintenance. |
| 3.4 | [phase3-management.py](phase-3/phase3-management.py) | I enrolled Alma-MGMT and verified that both management plays rejected a different machine ID or a non-local connection. |
| 3.5 | [phase3-workflow.py](phase-3/phase3-workflow.py) | I aligned the project launcher and aggregate update playbook with the installed update order. |
| 3.6 | [phase3-safeguards.py](phase-3/phase3-safeguards.py) | I staged the proposed launcher and three checks privately. I tested lock contention, syntax and inventory targets before installation. |
| 3.6 | [phase3-deploy.py](phase-3/phase3-deploy.py) | I installed the Linux, NAS and backup checks and replaced both launchers. I used elevated privileges for the system launcher. I updated Harry’s expected size and digest separately. |
| 3.7 | [phase3-final.py](phase-3/phase3-final.py) | I verified the installed launcher, 26 project files, controller identity, 11 private originals and inventory targets for 34 plays. This local check ran no maintenance tasks. |

I keep Harry’s weekly collector on Hermes. I documented its schedule, integrity checks, reporting tests and rollback procedure in the [weekly maintenance notes](../../../ai/hogwarts/weekly-maintenance.md). I still need a live weekly report to verify the whole run.

## Phase 4

I documented [how I built and tested the workflow](../phase-4-rolling-k3s-updates.md) separately from [how I run it now](../jellyfin-k3s-maintenance.md). I keep the original names in the early scripts so I can trace exactly when the inventory changed.

| Step | Script | What I used it for |
|---|---|---|
| 4.1 | [phase4-inventory.py](phase-4/phase4-inventory.py) | I added the three-node group and checked that existing plays kept their target lists. |
| 4.2 | [phase4-exclusions.py](phase-4/phase4-exclusions.py) | I excluded the cluster from the two generic plays and compared the targets across 34 plays. |
| 4.3 | [phase4-health.py](phase-4/phase4-health.py) | I checked the servers, scheduling, mounts, Jellyfin, Longhorn and public endpoint. |
| 4.4.1 | [phase4-rolling.py](phase-4/superseded/phase4-rolling.py) | **Superseded.** My first rehearsal stopped at the etcd health check on all three VMs. |
| 4.4.1 | [phase4-rolling-fix.py](phase-4/phase4-rolling-fix.py) | I verified the loopback HTTPS endpoint on port 2382 and repeated the simulation using the original aliases. |
| 4.4.2 | [phase4-names.py](phase-4/phase4-names.py) | I coordinated the inventory and seven playbook edits and generated a rehearsal using the new names. |
| 4.4.2 | [phase4-rolling-named.py](phase-4/phase4-rolling-named.py) | I regenerated this copy from the corrected rehearsal and verified its digest against the one recorded in my rename helper. |
| 4.4.3 | [phase4-guarded.py](phase-4/phase4-guarded.py) | I checked the cluster after each simulated step and proved that an injected mismatch prevented the next step. |
| 4.4.4 | [phase4-maintenance.py](phase-4/phase4-maintenance.py) | I kept the corrected version with the missing import restored. I used it to refresh the indexes on all three VMs. |
| 4.4.4 | [phase4-install.py](phase-4/phase4-install.py) | I installed the controller as `~/homelab/ansible/scripts/maintenance-k3s.py` at mode `0700` and verified both weekly launchers stayed unchanged. |
| 4.5 and 4.6 | [phase4-recovery-tests.py](phase-4/phase4-recovery-tests.py) | I checked both placements, both no-work paths and 150 injected failures offline. |

I keep one Phase 4 copy of the controller here. The bytes in `phase4-maintenance.py` match the SHA-256 required for `maintenance-k3s.py` by the installer and test suite. I can [repeat the offline tests](../jellyfin-k3s-maintenance.md#how-i-repeat-the-offline-tests) against that copy.

## Phase 5

[How I implemented the checks](../phase-5-health-checks-and-failure-reporting.md) · [How I use the installed versions](../maintenance-health.md) · [How Harry reports results](../../../ai/hogwarts/weekly-maintenance.md#how-i-read-the-phase-5-report)

I kept 15 development and deployment files. I separated four earlier versions under `superseded/`. The installers check the files present at the time of each change. I don’t replay the installation sequence against the finished project.

| Step | File | Why I kept it |
|---|---|---|
| 5.1 | [phase5-services.py](phase-5/superseded/phase5-services.py) | My initial audit stopped on unknown middleware readiness. |
| 5.1 | [phase5-services-fix.py](phase-5/phase5-services-fix.py) | I rechecked TrueNAS alone before deciding which services could block updates. |
| 5.2 | [phase5-assertions.py](phase-5/superseded/phase5-assertions.py) | Earlier draft of the service checks. I selected v2 for installation. |
| 5.2 | [phase5-assertions-v2.py](phase-5/phase5-assertions-v2.py) | I tested 15 required and 17 advisory checks across 15 hosts. |
| 5.2 | [phase5-install.py](phase-5/phase5-install.py) | I installed the standalone service checker. |
| 5.3 | [phase5-alerts.py](phase-5/phase5-alerts.py) | I changed the alert query, validation and matching checksum. |
| 5.4 | [phase5-client.py](phase-5/superseded/phase5-client.py) | My first client probe flagged the Kuma redirect for review. |
| 5.4 | [phase5-client-v2.py](phase-5/phase5-client-v2.py) | I allowed the expected dashboard hop and kept route and login results separate from application health. |
| 5.4 | [phase5-client-install.py](phase-5/phase5-client-install.py) | I installed the standalone client checker. |
| 5.5 | [phase5-reuse.py](phase-5/superseded/phase5-reuse.py) | My first combined sample stopped at storage. |
| 5.5 | [phase5-reuse-v2.py](phase-5/phase5-reuse-v2.py) | I checked TrueNAS separately and compared two complete samples. |
| 5.5 | [phase5-reuse-install.py](phase-5/phase5-reuse-install.py) | I installed the combined checker before changing the launchers. |
| 5.5 | [phase5-integration.py](phase-5/phase5-integration.py) | I rehearsed the shared lock, private baseline and launcher failure paths. |
| 5.5 | [phase5-deploy.py](phase-5/phase5-deploy.py) | I replaced both launchers and three helpers and verified the private originals. |
| 5.2 follow-up | [phase5-policy-fix.py](phase-5/phase5-policy-fix.py) | I added the policy to both weekly health samples, updated the service playbook and refreshed the dependent checksums. |

### Installed revisions

I saved these four source copies for comparison. Each matches its entry in `NEW` in `phase5-policy-fix.py`. The installed files live in `~/homelab/ansible/scripts/` on Alma-MGMT. I leave the copies in this documentation repository alone.

- [check-service-policy.py](phase-5/installed/check-service-policy.py) defines required services, advisory services and accepted evidence.
- [check-client-endpoints.py](phase-5/installed/check-client-endpoints.py) tests DNS and HTTP from Alma-MGMT on demand.
- [check-maintenance-health.py](phase-5/installed/check-maintenance-health.py) coordinates the service, Docker, K3s and NAS samples.
- [maintenance-k3s.py](phase-5/installed/maintenance-k3s.py) keeps the separate Phase 4 package workflow with updated file checksums.

I documented Phase 5.6 on the [Hermes side](../../../ai/hogwarts/weekly-maintenance.md). I kept Harry’s collector, rollback copies and private test harness on Hermes.
