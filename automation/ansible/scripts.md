# Ansible Helper Scripts

I keep [the Python files I used during the revamp](scripts/README.md) as a record of each revision. I run the installed copies under `~/homelab/ansible/scripts/` on Alma-MGMT.

## Weekly maintenance

**Running `maintenance` without arguments starts real maintenance.** Harry connects from Hermes to `/usr/bin/maintenance`. The installed copy and `scripts/maintenance.sh` use the same project lock.

1. I verify the controller, account, project lock and backup marker.
2. I run the Linux, TrueNAS and backup playbooks in that order. Each must leave evidence for this run.
3. I use `check-maintenance-health.py before` through the launcher to check the service policy, Docker applications, Jellyfin cluster and storage. I save the baseline privately.
4. I update Proxmox, Red Hat hosts, openSUSE, bulk APT hosts, management and TrueNAS in order. The first failed command stops later updates. TrueNAS can install an update and reboot automatically.
5. I attempt the matching `after` check even if an updater failed. The launcher preserves the update exit code if both steps fail.
6. If all update commands succeeded, I run `check-services.yml` and then attempt `reboot-report.yml` even if the post-check or service play failed. I review [each result separately](../../ai/hogwarts/weekly-maintenance.md#how-i-read-the-phase-5-report).

## Checks I can run separately

I use [these plans and read-only previews](maintenance-health.md#how-i-choose-a-check) for diagnostics. The weekly health helper loads the assertions from `check-service-policy.py`. I run `check-client-endpoints.py` separately for client DNS and HTTP checks.

I use the health probes from `maintenance-k3s.py` during weekly maintenance. I run its [package workflow](jellyfin-k3s-maintenance.md) separately, with one approval at a time. All three cluster members stay out of bulk APT and generic reboots.

## Reboot wrappers

I use [single-host previews](phase-3-maintenance.md#32-how-i-limited-manual-reboots-to-one-host) with `reboot-pve.sh`, `reboot-truenas.sh`, `reboot-management.sh` or `reboot-vms.sh`. Harry reports pending reboots and waits for my separate approval. The automatic TrueNAS update path is the exception.
