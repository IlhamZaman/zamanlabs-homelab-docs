# Ansible Configuration Revamp | Python scripts

I saved the 24 Python files I used on Alma-MGMT during the first four phases. The walkthroughs show where I ran each command, what I saw and why I made the next change.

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

I keep one copy of the controller here. The bytes in `phase4-maintenance.py` match the SHA-256 required for `maintenance-k3s.py` by the installer and test suite. I can [repeat the offline tests](../jellyfin-k3s-maintenance.md#how-i-repeat-the-offline-tests) against that copy.
