# How Harry runs weekly maintenance

**Updated December 29, 2026** · Hermes Agent and Alma-MGMT · [Phase 3 safeguards](../../automation/ansible/phase-3-maintenance.md) · [Phase 5 health checks](../../automation/ansible/phase-5-health-checks-and-failure-reporting.md)

I wanted to know exactly what would happen on Sunday if I replaced my Ansible launcher. I traced the scheduled job and my manual requests back to the same file on Alma-MGMT. That explained why I had to coordinate the deployment with Harry.

## What starts the run

I kept the [Hogwarts Weekly Maintenance](spells-enchantments-and-terminology.md#1-hogwarts-weekly-maintenance) job on Hermes cron at `0 0 * * 0`, Sunday midnight in `America/New_York`. I run `~/.hermes/scripts/hogwarts_weekly_maintenance.py` as `izaman` on `hermes-zamanlabs`. Harry connects to Alma-MGMT as `izaman` over SSH.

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

I expected identical contents and a regular file owned by `root:root` with mode `0755` at `/usr/bin/maintenance`. I recorded each version so I can pair a rollback with the correct collector settings.

| Version | Bytes | SHA-256 |
|---|---:|---|
| Before Phase 3.6 | 1,168 | `d5c195a6ab849a972b0eef92055fd04ce8e796c3794df4a45a3d94663949714a` |
| Deployed December 27 | 2,624 | `4a5205b069bd7a424167298b435fc07d30533d7771d6eff3795edb3b1edd3aa6` |
| Current since December 28 | 3,589 | `5406c1f92ad0ee8d17879f2556f116853ebf687674e484138010e2700fb8aecf` |

I had Harry save a private copy of the collector and change only `EXPECTED_SIZE` and `EXPECTED_SHA256`. He compared the result with the original, checked Python syntax and verified both values against a fresh read from Alma-MGMT. I left the schedule, manual launcher and date claims alone.

## How I read a failed report

During the review I found that a run could say `FAILED` without explaining which safeguard stopped it. Worse, a run stopped before the first probe could appear to have zero failed units. I changed the filter separately so I could test reporting without launching maintenance.

I now get the exact launcher message in `MAINTENANCE_STOP_REASON`, even when the rest of the findings are truncated. I kept the seven Phase 3 stop reasons below and added the Phase 5 pre-update refusal.

| Message after `Maintenance blocked:` | What I check first |
|---|---|
| `unexpected controller or account.` | I check the SSH destination, hostname and effective account. |
| `project lock busy or unavailable (rc=75).` | I check for another run. If I see a different return code, I investigate the lock error. |
| `inspect the existing backup lock.` | I look for an active or interrupted backup before touching the lock. |
| `missing linux verification.` | I review the Linux recap and check which target or probe was missing. |
| `missing nas verification.` | I check middleware readiness and alert results privately on TrueNAS. |
| `missing backup verification.` | I compare this run’s snapshot, restore result and [receipt](../../automation/ansible/backup-and-restore.md). |
| `backup lock still present.` | I check cleanup and whether another backup started. |
| `pre-update application or storage health unverified.` | I check the BEFORE service verdict and the Docker, K3s and storage evidence. Updates never started. |

An Ansible failure can also stop the launcher before it prints one of those messages. I check the failed task and the recorded SSH exit status. A nonzero remote exit means maintenance failed, even when the collector itself returned zero to deliver my report.

I read Linux and TrueNAS independently. `VERIFIED` means the check completed with evidence. `NOT_RUN` means it didn’t run. `UNKNOWN` means I can’t establish the result. I accept a zero failed-unit count only after Linux verification. I still see any failed units found in partial output. The filter suppresses recognizable credential patterns and redacts sensitive unit descriptions.

All **30 offline tests** passed. I covered the seven stop reasons, successful and failed runs, interrupted SSH, warnings, truncation and sensitive output. Those tests used synthetic logs. I didn’t start the collector or reboot anything to generate them.

## How I read the Phase 5 report

I start with the [weekly sequence](../../automation/ansible/scripts.md#weekly-maintenance) and look for the first missing or failed step. The original `HEALTH_CHECK_STATUS` covers Linux and TrueNAS. I check the newer service policy and application fields separately.

| Evidence | How I use it |
|---|---|
| `SERVICE_POLICY_BEFORE` and `SERVICE_POLICY_AFTER` | I compare the two verdicts. `PASS` means the policy checks passed. `WARN` keeps an advisory visible. A required failure before updates stops the entire update sequence. |
| `SERVICE_POLICY_FINDING` | I read the phase, severity, host, service and sanitized state. I keep these findings even when the general output is truncated. |
| `SERVICE_ADVISORY` | I distinguish the TrueNAS File Browser app from its TCP listener on the gateway path. I can get both warnings. |
| `MAINTENANCE_HEALTH_BEFORE` and `MAINTENANCE_HEALTH_AFTER` | I check the final helper outcome as well as its marker. A later failure can invalidate an earlier success message. |
| `UPDATE_STATUS` and `UPDATE_FAILURE_RC` | I check the first failed command separately from the post-update health result. |
| `SERVICE_CHECK_STATUS` and `REBOOT_REPORT_STATUS` | I distinguish a completed play from a failed, unstarted or unconfirmed one. A banner alone establishes only that the launcher attempted the step. |
| `REBOOT_REQUIREMENT` | I retain confirmed per-host results. I leave unconfirmed results as `UNKNOWN`, even if the report completed. |
| `ALL_WELL_ALLOWED` | I check for unresolved evidence and warnings before I accept an all-clear. |

### Examples I tested offline

| Scenario | Result I expect |
|---|---|
| Minecraft reports `failed` and all required checks pass | `COMPLETED_WITH_WARNINGS`. The word `failed` in an advisory does not turn the run into a generic failure. |
| Technitium DNS is inactive before updates | `FAILED`. Updates, post-update health, the final service play and reboot reporting show `NOT_RUN`. |
| An updater exits with 2 and the post-check fails | I see the update failure with code 2 and the failed AFTER result. Later updaters, the final service play and reboot reporting do not run. |
| Updates succeed and the final service play fails | Maintenance fails. I can still get a completed reboot report. |
| SSH drops during a report | I keep the confirmed rows. I leave missing hosts unresolved and check the remote job before retrying. |

I cannot identify an unnamed skipped task from an Ansible recap alone. I also leave Technitium’s reboot need unresolved when I have only raw zypper output. I apply the same rule to unconfirmed Red Hat and management checks. A ready TrueNAS middleware service cannot establish that a reboot occurred.

I still approve reboots individually, except for TrueNAS after an automatic update. Harry’s report never authorizes a new reboot on its own.

### What I verified on Hermes

I kept the final collector at `izaman:izaman`, mode `0600`, **37,908 bytes**. Its SHA-256 is `5b905e0adf164840aa82fe4dc28a172935851c6013ba8dacbc116e0f4501498e`. This identifies the collector on Hermes. I use the separate 3,589-byte pin above for the launcher on Alma-MGMT.

Harry ran [867 offline checks](../../automation/ansible/phase-5-health-checks-and-failure-reporting.md#56-how-i-verified-failure-reporting) before the replacement and repeated them against the installed bytes. I kept SSH, exit handling, claims, locks and scheduling unchanged. I still need to verify the real report reaches me after a maintenance run.

## What I check after a timeout

Hermes allows 3,600 seconds for the scheduled collection. My TrueNAS playbook allows up to 7,200 seconds for update polling. If I lose the report during that interval, I check Alma-MGMT for an active run and inspect the TrueNAS job, running version and pool health before I consider a retry. An SSH disconnect or scheduler timeout alone can’t tell me that the remote work stopped.

## How I would roll back the collector

I keep both scheduled and manual maintenance idle. I identify the Alma-MGMT launcher first, then choose a compatible collector on Hermes. I kept my rollback copies private at mode `0600`.

| Change I need to undo | Copy under `~/.hermes/` | What I would lose |
|---|---|---|
| Final service policy reporting | `rollback/hogwarts_weekly_maintenance.py.phase52-original-20261229T010649-0500-acb20153ebcf.bak` | The earlier Phase 5.6 collector still expects 3,589 bytes but lacks the separate policy findings. |
| Initial Phase 5.6 reporting | `rollback/hogwarts_weekly_maintenance.py.phase56-original-20261228T165819.680975Z` | This revision has the 3,589-byte pins but lacks the detailed update and recovery outcomes. |
| Phase 5.5 launcher change | `scripts/hogwarts_weekly_maintenance.py.phase55-rollback-20261228T161620Z` | This copy expects the earlier 2,624-byte launcher. I use it only with the matching [Alma-MGMT rollback](../../automation/ansible/maintenance-health.md#how-i-would-roll-back). |

My older Phase 3 references remain beside the collector. The copy ending in `20261227T070352Z-pre-phase-3.6-reporting.bak` expects 2,624 bytes. The copy ending in `20261227T065713Z-pre-phase-3.6.bak` expects 1,168 bytes.

I verify the rollback file, review the diff, check Python syntax without invoking the collector and repeat the matching offline tests. I compare both launcher pins with a fresh read from Alma-MGMT before resuming the job. A matching digest alone cannot tell me whether the parser understands the installed service messages.
