# Ansible Helper Scripts

I keep the [Python scripts I used for the Ansible Configuration Revamp](scripts/README.md) separate from the shell commands I use for routine maintenance.

> **December 27, 2026** · I kept the original script notes below. I now use [single-host reboot previews](phase-3-maintenance.md#32-how-i-limited-manual-reboots-to-one-host) and the [guarded maintenance sequence](phase-3-maintenance.md#36-what-has-to-pass-before-updates-start). Running `maintenance` with no arguments still starts the full job.

> **Jellyfin K3s** · I run [`scripts/maintenance-k3s.py`](jellyfin-k3s-maintenance.md) separately on Alma-MGMT. I start with `plan`. The weekly launcher never calls it.

## `maintenance.sh`

Current order:

1. General health check
2. TrueNAS health check
3. Configuration backups
4. Proxmox update
5. Fedora update
6. openSUSE update
7. APT update for Ubuntu, Debian, Hermes, and monitoring
8. AlmaLinux management update
9. TrueNAS update with apply and reboot enabled
10. Service checks
11. Reboot report

Because TrueNAS application and reboot are enabled by the script, run it only when that behavior is intended.

## Reboot Wrappers

- `reboot-pve.sh`
- `reboot-truenas.sh`
- `reboot-management.sh`
- `reboot-vms.sh`

Each wrapper supplies the confirmation variable expected by its playbook. The live repository does not currently contain a `reboot-hermes.sh` wrapper.
