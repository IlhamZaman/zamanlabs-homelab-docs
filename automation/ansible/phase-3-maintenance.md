# Ansible Configuration Revamp

## Phase 3 of 8 | Maintenance and Reboot Safeguards

**December 27, 2026** · **Completed** · Alma-MGMT, Proxmox, TrueNAS, my Linux guests and Harry

I want Harry to patch the lab while I’m asleep. When I read his report, I decide which machines to reboot and tell him separately. TrueNAS is my exception. I let it install an available update and reboot during weekly maintenance.

I kept that arrangement and changed what has to pass before the first update starts. I also made sure I can tell the difference between a clean health check and one that never ran.

I ran the commands below as `izaman` on Alma-MGMT. I later archived [the eight Python helpers I used](scripts/README.md#phase-3). Each helper checked the files I had at that point, so I use the [final checks](#37-how-i-verified-the-result) to review the finished deployment.

## 3.1 How I found the launcher Harry actually runs

I started by comparing the command on Alma-MGMT with the script in my Ansible project.

```bash
cd ~/homelab/ansible
stat -c '%n %U:%G %a %s' /usr/bin/maintenance scripts/maintenance.sh
sha256sum /usr/bin/maintenance scripts/maintenance.sh
```

Both were regular files. The installed copy was owned by root and put my local Ansible binaries first in `PATH`. The project copy didn’t. Editing one would leave the other unchanged.

I traced [Harry’s weekly job](../../ai/hogwarts/weekly-maintenance.md) to `/usr/bin/maintenance`. His collector checks the file’s size and SHA-256 before it runs. I kept the original launcher in place until I could deploy both copies together and update those checks.

**Running `maintenance` without arguments starts real maintenance.** I use the individual checks below when I only want to inspect something.

## 3.2 How I limited manual reboots to one host

I used [phase3-reboots.py](scripts/phase-3/phase3-reboots.py) to check and replace the four reboot scripts while leaving scheduled maintenance alone.

```bash
cd ~
python3 -I phase3-reboots.py plan
python3 -I phase3-reboots.py apply
```

I changed four wrappers. Each one now resolves the alias with Ansible’s `--list-hosts` and requires exactly one matching host. I use `--plan` to see the selection. Only after I approve that machine do I use `--confirm` with the same alias.

| What I want to inspect | Preview from `~/homelab/ansible` |
|---|---|
| Management VM | `./scripts/reboot-management.sh --plan management` |
| Proxmox host | `./scripts/reboot-pve.sh --plan proxmox` |
| Standalone TrueNAS reboot | `./scripts/reboot-truenas.sh --plan truenas` |
| One VM or LXC | `./scripts/reboot-vms.sh --plan minecraft` or `./scripts/reboot-vms.sh --plan monitoring-lxc` |

All 10 tests passed. The five valid previews worked. The wrappers rejected `all`, `linux_servers`, a Minecraft alias sent to the Proxmox wrapper and two calls with no arguments. I didn’t reboot a machine for those tests. For example, after I approve a reboot of the first Minecraft VM, the command is `./scripts/reboot-vms.sh --confirm minecraft`. That command restarts the VM. I kept Hermes on its separate `reboot-hermes.yml` playbook.

## 3.3 Why I rolled back the first TrueNAS revision

I ran [phase3-truenas.py](scripts/phase-3/superseded/phase3-truenas.py) in `plan`, `preview` and then `apply` mode. My first preview passed on TrueNAS 25.10.10. When I checked the installed playbook, the storage and update probe failed. I had used a shortened preview that excluded submission code. That left a difference between what I tested and what I installed. The task hid the raw error, so I couldn’t establish the underlying cause from that output.

I restored the [Phase 2](phase-2-secrets.md) version. I split inspection, submission and polling into separate probes and added a short error category so I could diagnose a failure without printing the raw response. For 3.3.1 I used [phase3-truenas-fix.py](scripts/phase-3/phase3-truenas-fix.py) to preview the exact candidate in check mode with both update flags disabled.

```bash
cd ~
python3 -I phase3-truenas.py rollback &&
  python3 -I phase3-truenas-fix.py preview &&
  python3 -I phase3-truenas-fix.py apply
```

This is the check I use on the installed playbook.

```bash
cd ~/homelab/ansible
ansible-playbook -i inventory.ini playbooks/update-truenas.yml \
  --check \
  -e truenas_apply_updates=false \
  -e truenas_reboot_after_update=false
```

The corrected preview returned seven successful tasks, zero changes and zero failures. I saw one healthy online pool, zero alerts and no available update.

Before submitting a release, I recheck readiness, the current boot and version, the target release, pool identity and health, alert severity and existing update jobs. If I don’t get a valid job ID, I inspect TrueNAS before trying again. After an automatic reboot I expect a new boot ID, the requested release, ready middleware and the same healthy pools. I still need an actual update to observe that recovery path.

## 3.4 How I protected the management VM

My management play runs locally. I used [phase3-management.py](scripts/phase-3/phase3-management.py) to tie both management playbooks to Alma-MGMT. I wanted it to stop before gathering facts or changing packages if I launched it from the wrong machine.

```bash
cd ~
python3 -I phase3-management.py plan
python3 -I phase3-management.py apply
python3 -I phase3-management.py verify
```

I put the same identity check in `update-management.yml` and `reboot-management.yml`. I checked the inventory path, single management alias, local connection, account, hostname, AlmaLinux release ID, IPv4 address and a digest of my enrolled machine ID. The expected controller passed. A different machine ID and a nonlocal connection both failed the isolated tests.

## 3.5 How I aligned the update order

I used [phase3-workflow.py](scripts/phase-3/phase3-workflow.py) to match my project files to the launcher Harry used at that point.

```bash
cd ~
python3 -I phase3-workflow.py plan
python3 -I phase3-workflow.py apply
python3 -I phase3-workflow.py verify
```

I synchronized `scripts/maintenance.sh` with the installed launcher and used its platform calls to set the import order in `playbooks/update-all.yml`.

| Order | Playbook | Targets I verified |
|---|---|---|
| 1 | `update-proxmox.yml` | Proxmox |
| 2 | `update-redhat.yml` | kuma-homepage and rocky-gitea |
| 3 | `update-opensuse.yml` | technitium |
| 4 | `update-apt.yml` | Nine hosts, including Hermes, the monitoring LXC and all three Jellyfin K3s nodes |
| 5 | `update-management.yml` | Alma-MGMT |
| 6 | `update-truenas.yml` | TrueNAS |

I use the full launcher for weekly maintenance. Calling `update-all.yml` directly skips the launcher lock, health checks, backup and final reports. It also leaves TrueNAS installation disabled by default. The launcher explicitly enables both TrueNAS installation and reboot.

## 3.6 What has to pass before updates start

I kept the existing checks and the [v5 backup playbook](backup-and-restore.md). I added three playbooks that import them and verify their results. Each has to leave its own confirmation in a fresh private directory for that run. An exit code of zero alone can’t advance the launcher past a missing confirmation.

| Playbook | Evidence I require |
|---|---|
| `maintenance-linux.yml` | All 14 targets return hostname, uptime, disk, memory and systemd results. I report failed units as warnings. A failed or empty probe stops the run. |
| `maintenance-nas.yml` | TrueNAS returns ready middleware, a version and an alert list with a matching count. Critical or unrecognized alert levels stop the run. |
| `maintenance-backup.yml` | Restic saved one snapshot for this run and the restore comparison passed. The private receipt must match the full snapshot ID and all 14 hostnames. |

Both launchers take the same nonblocking lock on the Ansible project directory and hold it through the final report. I check for the separate `.backup-active` lock before starting and again after the backup. Direct playbook calls don’t participate in the launcher lock.

I used [phase3-safeguards.py](scripts/phase-3/phase3-safeguards.py) to stage a private copy of the launcher and three playbooks for review.

```bash
cd ~
python3 -I phase3-safeguards.py stage
```

My first run of [phase3-deploy.py](scripts/phase-3/phase3-deploy.py) stopped with `Ansible or maintenance appears active`. I checked the processes and launcher files before retrying.

```bash
ps -C ansible -o pid,ppid,etime,stat,wchan:32,comm
sha256sum /usr/bin/maintenance ~/homelab/ansible/scripts/maintenance.sh
```

I inspected the full arguments privately because ad hoc commands can contain sensitive values. I traced 23 Ansible processes and their SSH children to 10 earlier diagnostic checks. Both launchers still matched the original digest. I rebooted Alma-MGMT, reconnected and retried with the process check intact. I haven’t established why those jobs stayed open.

```bash
cd ~
python3 -I phase3-deploy.py apply && python3 -I phase3-deploy.py verify
```

I installed the three playbooks before replacing the launchers. Both copies matched at 2,624 bytes. The installed file retained `root:root` and mode `0755`. I then had Harry [verify the new digest, update the collector and test failure reporting](../../ai/hogwarts/weekly-maintenance.md).

## 3.7 How I verified the result

I ran [phase3-final.py](scripts/phase-3/phase3-final.py) locally on Alma-MGMT to compare the finished project with the files and inventory I had reviewed.

```bash
python3 -I ~/phase3-final.py
```

I verified the installed launcher, 26 project files, controller enrollment and 11 private originals. Bash and Ansible syntax passed. I checked the exact aliases for 34 plays and confirmed the six update counts were **1 / 2 / 1 / 9 / 1 / 1**. Harry’s 30 offline reporting tests passed separately.

I didn’t run a full maintenance cycle for this verification. On January 3, 2027, I plan to compare the first scheduled report with the backup receipt, service results and reboot list. If TrueNAS has no update, I’ll leave recovery verification open until it actually installs one.

## How I would recover

> I use these instructions for the Phase 3 versions only. I now check the [Phase 5 rollback order](maintenance-health.md#how-i-would-roll-back) before restoring any launcher or helper.

I keep my Ansible originals under `~/homelab/ansible-originals/`. Before changing anything, I check that the scheduler and any manual run are idle. If I find a backup lock, I inspect the job and any retained staging before deciding how to recover it.

| Directory | What I saved |
|---|---|
| `phase3-safeguards/` | Installed and project launchers from immediately before deployment |
| `phase3-workflow/` | Earlier project launcher and `update-all.yml` |
| `phase3-management/` | Both management playbooks |
| `phase3-truenas/` | The previous TrueNAS update playbook |
| `phase3-reboots/` | Four original reboot wrappers |

For a launcher rollback I run `python3 -I ~/phase3-deploy.py rollback` on Alma-MGMT. It checks for intervening edits, restores both launchers and removes the three matching additions. I then [restore the corresponding collector settings](../../ai/hogwarts/weekly-maintenance.md#how-i-would-roll-back-the-collector) before allowing another run. I stop for review if any file differs.

If I need to undo earlier changes, I work backward through the table. The original wrappers supplied reboot confirmation automatically, so I review them before reuse. Restoring a playbook cannot undo an installed OS update.

I’ve completed **3 of 8 phases**. Next I’ll separate the three Jellyfin K3s nodes from bulk APT maintenance and update them one at a time.
