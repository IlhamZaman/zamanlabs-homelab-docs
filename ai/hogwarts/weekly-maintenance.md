# How Harry runs weekly maintenance

**December 27, 2026** · Hermes Agent and Alma-MGMT · [Ansible Configuration Revamp, Phase 3](../../automation/ansible/phase-3-maintenance.md)

I wanted to know exactly what would happen on Sunday if I replaced my Ansible launcher. I traced the scheduled job and my manual requests back to the same file on Alma-MGMT. That explained why I had to coordinate the deployment with Harry.

## What starts the run

I kept the [Hogwarts Weekly Maintenance](spells-enchantments-and-terminology.md#1-hogwarts-weekly-maintenance) job on Hermes cron at `0 0 * * 0`, Sunday midnight in `America/New_York`. My collector is `~/.hermes/scripts/hogwarts_weekly_maintenance.py` on the Hermes VM. I kept the `izaman` account on Alma-MGMT.

The collector checks the remote hostname, account, launcher metadata and digest, then checks for conflicting processes. This is the command I found in both paths. **It starts real maintenance.**

```text
ssh -n -o BatchMode=yes alma-mgmt /usr/bin/maintenance
```

I don’t use sudo for that SSH command. Individual Ansible tasks can still elevate privileges. Harry keeps the full log private and sends filtered findings to the reporting agent for my Discord report.

### What I changed for Jellyfin in Phase 4

I kept all three K3s servers in Harry’s health checks, configuration backups and reboot report. I excluded them from bulk APT and generic reboots. A successful weekly report therefore tells me nothing about pending APT packages on those three VMs. I use [my separate K3s procedure](../../automation/ansible/jellyfin-k3s-maintenance.md) to review them. I left the schedule, launcher pins, parser and automatic TrueNAS behavior unchanged.

## How I prevent duplicate runs

| Where I check | What it covers |
|---|---|
| Hermes cron | The scheduler lock covers dispatch. The manual launcher has its own lock for the length of a manual invocation. |
| Collector on Hermes | Both paths claim the scheduled date before SSH. A claim survives failure. Another invocation for that date can exit silently. |
| Launcher on Alma-MGMT | The installed and project copies use the same project directory lock. A competing launcher stops before the health checks. |
| Backup on Alma-MGMT | v5 has its own `.backup-active` directory during collection and verification. An interruption can leave it behind. |

I check the date claim and the actual remote processes separately. A claim tells me an attempt started. It doesn’t tell me whether the job finished. If a rerun is necessary, I approve it separately and preserve the old claim before retrying.

## How I changed the launcher checks

I installed the [Ansible safeguards](../../automation/ansible/phase-3-maintenance.md#36-what-has-to-pass-before-updates-start) first. While the collector still expected the old file, it would refuse the replacement. I kept maintenance idle and compared the copies on Alma-MGMT.

```bash
cd ~/homelab/ansible
cmp /usr/bin/maintenance scripts/maintenance.sh
stat -c '%U:%G %a %s' /usr/bin/maintenance
sha256sum /usr/bin/maintenance scripts/maintenance.sh
```

I expected identical contents and a regular file owned by `root:root` with mode `0755` at `/usr/bin/maintenance`. I recorded these values so I can check either version during recovery.

| Version | Bytes | SHA-256 |
|---|---:|---|
| Before Phase 3.6 | 1,168 | `d5c195a6ab849a972b0eef92055fd04ce8e796c3794df4a45a3d94663949714a` |
| Deployed December 27 | 2,624 | `4a5205b069bd7a424167298b435fc07d30533d7771d6eff3795edb3b1edd3aa6` |

I had Harry save a private copy of the collector and change only `EXPECTED_SIZE` and `EXPECTED_SHA256`. He compared the result with the original, checked Python syntax and verified both values against a fresh read from Alma-MGMT. I left the schedule, manual launcher and date claims alone.

## How I read a failed report

During the review I found that a run could say `FAILED` without explaining which safeguard stopped it. Worse, a run stopped before the first probe could appear to have zero failed units. I changed the filter separately so I could test reporting without launching maintenance.

I now get the exact launcher message in `MAINTENANCE_STOP_REASON`, even when the rest of the findings are truncated. These are the seven reasons I check.

| Message after `Maintenance blocked:` | What I check first |
|---|---|
| `unexpected controller or account.` | I check the SSH destination, hostname and effective account. |
| `project lock busy or unavailable (rc=75).` | I check for another run. If I see a different return code, I investigate the lock error. |
| `inspect the existing backup lock.` | I look for an active or interrupted backup before touching the lock. |
| `missing linux verification.` | I review the Linux recap and check which target or probe was missing. |
| `missing nas verification.` | I check middleware readiness and alert results privately on TrueNAS. |
| `missing backup verification.` | I compare this run’s snapshot, restore result and [receipt](../../automation/ansible/backup-and-restore.md). |
| `backup lock still present.` | I check cleanup and whether another backup started. |

An Ansible failure can also stop the launcher before it prints one of those messages. I check the failed task and the recorded SSH exit status. A nonzero remote exit means maintenance failed, even when the collector itself returned zero to deliver my report.

I read Linux and TrueNAS independently. `VERIFIED` means the check completed with evidence. `NOT_RUN` means it didn’t run. `UNKNOWN` means I can’t establish the result. I accept a zero failed-unit count only after Linux verification. I still see any failed units found in partial output. The filter suppresses recognizable credential patterns and redacts sensitive unit descriptions.

All **30 offline tests** passed. I covered the seven stop reasons, successful and failed runs, interrupted SSH, warnings, truncation and sensitive output. Those tests used synthetic logs. I didn’t start the collector or reboot anything to generate them.

## What I check after a timeout

Hermes allows 3,600 seconds for the scheduled collection. My TrueNAS playbook allows up to 7,200 seconds for update polling. If I lose the report during that interval, I check Alma-MGMT for an active run and inspect the TrueNAS job, running version and pool health before I consider a retry. An SSH disconnect or scheduler timeout alone can’t tell me that the remote work stopped.

## How I would roll back the collector

I kept both copies at mode `0600` beside the collector on Hermes. I compare the current file with the relevant copy privately before restoring anything.

- For a reporting-only problem, I use `hogwarts_weekly_maintenance.py.20261227T070352Z-pre-phase-3.6-reporting.bak`. It already expects the 2,624-byte launcher.
- If I also [roll back the Alma-MGMT launchers](../../automation/ansible/phase-3-maintenance.md#how-i-would-recover), I use `hogwarts_weekly_maintenance.py.20261227T065713Z-pre-phase-3.6.bak` as my reference for the original 1,168-byte version. Restoring that entire copy would also undo the reporting changes.

I check syntax, review the diff and compare the expected size and digest with the actual installation before resuming the job. I never accept a new digest just because the old one failed.
