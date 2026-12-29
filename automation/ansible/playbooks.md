# Ansible Playbook Reference

This list reflects the live repository reviewed on September 29, 2026.

> **December 27, 2026** · I documented [the current update order](phase-3-maintenance.md#35-how-i-aligned-the-update-order) and [the three maintenance checks](phase-3-maintenance.md#36-what-has-to-pass-before-updates-start) separately. I use the full launcher for weekly maintenance because `update-all.yml` alone skips those checks.

> **Jellyfin K3s** · I excluded all three servers from `update-apt.yml` and `reboot-vms.yml` in [Phase 4](phase-4-rolling-k3s-updates.md#42-how-i-removed-the-two-generic-paths). I still include them in health checks, backups and reboot reporting.

## December 29, 2026 update

I use [the weekly launcher](scripts.md#weekly-maintenance) to run the Linux, NAS and backup checks before the [Phase 5 service and application checks](phase-5-health-checks-and-failure-reporting.md). The launcher runs the platform updates in order and attempts another health sample even if an updater fails.

- `truenas-health-check.yml` rejects failed queries, malformed evidence and blocking alerts. I count zero alerts only after validating the response.
- `check-services.yml` enforces six additional service assertions across Proxmox, Technitium and management. I treat File Browser app state and its gateway listener as separate advisories.
- `reboot-report.yml` reports reboot needs. I check [Harry’s per-host evidence](../../ai/hogwarts/weekly-maintenance.md#how-i-read-the-phase-5-report) before authorizing any manual reboot.

## Health and Baseline

- `baseline-packages.yml`
- `health-check.yml`
- `truenas-health-check.yml`
- `check-services.yml`
- `install-qemu-agent.yml`
- `install-ohmyzsh.yml`

`install-ohmyzsh.yml` manages ZSH, Oh My Zsh, Powerlevel10k, and the configured shell files/plugins for the hosts in `linux_maintenance_targets`. It performs account and file checks before applying the managed shell configuration.

## Backups

- `backup-configs.yml`

The backup playbook collects selected configuration files into a local `backups/<inventory-hostname>/` structure. Backups can contain sensitive operational data and should stay outside the public documentation repository.

> On **December 24, 2026**, I moved backups outside the project and kept the same playbook name. I documented the change in [Ansible Configuration Revamp, Phase 1](phase-1-configuration-backups.md). I use my [current backup and restore procedure](backup-and-restore.md) for new runs.

## Updates

- `update-all.yml`
- `update-apt.yml`
- `update-redhat.yml` (replaced `update-fedora.yml` in my weekly sequence)
- `update-opensuse.yml`
- `update-management.yml`
- `update-proxmox.yml`
- `update-truenas.yml`

`update-all.yml` imports the platform-specific update playbooks. TrueNAS has its own application and reboot variables and should be reviewed separately before use.

## Reboots

- `reboot-report.yml`
- `reboot-proxmox.yml`
- `reboot-truenas.yml`
- `reboot-vms.yml`
- `reboot-management.yml`
- `reboot-hermes.yml`

The state-changing reboot playbooks require explicit confirmation variables. Do not remove those checks merely to shorten commands.
