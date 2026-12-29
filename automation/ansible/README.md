# Current Ansible Homelab Automation

**Source of truth:** [`IlhamZaman/ansible-homelab-automation`](https://github.com/IlhamZaman/ansible-homelab-automation)  
**Reviewed:** September 29, 2026  
**Supersedes:** Uploaded `STEP 11 Ansible Maintenance Automation(3).txt`

The live repository manages the Proxmox hypervisor, TrueNAS SCALE, the AlmaLinux management VM, Linux VMs, and the monitoring LXC. Its current responsibilities include configuration backups, health and service checks, package updates, reboot reporting, and explicitly confirmed reboots.

## Ansible Configuration Revamp

I linked each step to the [Python helpers I used](scripts/README.md). I keep the original TrueNAS attempt separate from the corrected version so I can trace the rollback.

### Phase 1 of 8 | Backup Remediation and Encryption

On December 24, 2026, I finished testing encrypted backups and restores across all 14 targets.

I kept my original inventory and playbook notes below. I now stage backups outside my Ansible project and verify each encrypted snapshot by restoring it on Alma-MGMT.

- [How I fixed the collection and promoted v5](phase-1-configuration-backups.md)
- [How I configured Restic and systemd credentials](../../management/restic-on-alma-mgmt.md)
- [How I run a backup, verify a receipt and restore files](backup-and-restore.md)

### Phase 2 of 8 | Secrets Management and Credential Isolation

I finished [my credential review and logging changes](phase-2-secrets.md) on December 24, 2026. I kept Harry on my existing account and deferred Ansible Vault. I documented [how I moved and rotated the Proxmox token](../../monitoring/homepage-proxmox-token.md) alongside my original Homepage notes.

### Phase 3 of 8 | Maintenance and Reboot Safeguards

On December 27, 2026, I [updated both maintenance launchers and the four reboot wrappers](phase-3-maintenance.md). I kept automatic TrueNAS updates and reboots enabled during weekly maintenance. I also changed [how Harry reports a stopped run](../../ai/hogwarts/weekly-maintenance.md).

I kept my September reference below. For the December deployment I use `update-redhat.yml` for kuma-homepage and rocky-gitea. My [current reboot previews](phase-3-maintenance.md#32-how-i-limited-manual-reboots-to-one-host) let me check one alias without restarting it.

### Phase 4 of 8 | Rolling K3s Updates

On December 27, 2026, I [grouped and renamed the three Jellyfin servers](phase-4-rolling-k3s-updates.md#how-i-match-a-vm-to-an-inventory-entry). I now have six bulk APT targets and eight generic VM or LXC reboot targets. All fourteen Linux targets still receive health checks and configuration backups.

- [How I built the rolling workflow and tested its stop conditions](phase-4-rolling-k3s-updates.md)
- [How I review packages and approve one VM at a time](jellyfin-k3s-maintenance.md)
- [The eleven Python files I kept for Phase 4](scripts/README.md#phase-4)

I keep the September inventory below as a historical reference. I use the Phase 4 names and exclusions for current maintenance.

### Phase 5 of 8 | Health Checks and Failure Reporting

On December 29, 2026, I finished [the service policy and weekly health checks](phase-5-health-checks-and-failure-reporting.md). I now compare Docker, K3s and TrueNAS before and after updates. I test DNS and HTTP routes from Alma-MGMT separately.

- [How I run the installed checks and interpret each result](maintenance-health.md)
- [How the weekly launcher handles a failed update](scripts.md#weekly-maintenance)
- [How Harry reports failures and incomplete reboot evidence](../../ai/hogwarts/weekly-maintenance.md#how-i-read-the-phase-5-report)
- [Phase 5 helpers and final controller copies](scripts/README.md#phase-5)

## September 2026 reference

I retained the following snapshot for comparison. I use the linked December procedures above for maintenance, reboot approval and recovery.

### Control and Access Model

- **Control node:** AlmaLinux 10 Management VM
- **Transport:** SSH
- **Public SSH exposure:** None
- **Authentication:** SSH keys
- **Host verification:** Strict host-key checking with a dedicated Ansible `known_hosts` file
- **Privilege escalation:** `sudo`, enabled globally without prompting

### Managed Inventory

| Group | Systems |
|---|---|
| `proxmox_hosts` | Proxmox VE hypervisor |
| `management_vm` | Local AlmaLinux management VM |
| `ubuntu_servers` | Cloudflare/Nginx gateway |
| `hermes_servers` | Hermes Agent VM |
| `debian_servers` | Jellyfin, two Minecraft servers, and Immich |
| `monitoring_servers` | Prometheus/Grafana monitoring LXC |
| `fedora_servers` | Uptime Kuma and Homepage VM |
| `opensuse_servers` | Technitium DNS VM |
| `truenas_servers` | TrueNAS SCALE VM |
| `linux_servers` | Ubuntu, Debian, Fedora, and openSUSE groups |
| `linux_maintenance_targets` | Linux systems, Hermes, monitoring, Proxmox, and management VM |
| `maintenance_targets` | Linux systems, Hermes, Proxmox, TrueNAS, and management VM |

The exact public inventory template is preserved as [`inventory.example.ini`](inventory.example.ini).

### Playbooks

| Playbook | Current responsibility |
|---|---|
| `backup-configs.yml` | Collects selected Linux, Proxmox, Homepage, gateway, Minecraft, and management configuration backups |
| `baseline-packages.yml` | Installs common packages across supported Linux distributions |
| `check-services.yml` | Checks important services across the homelab |
| `health-check.yml` | Reports general Linux and Proxmox health information |
| `install-qemu-agent.yml` | Installs and enables QEMU Guest Agent on supported VMs |
| `install-ohmyzsh.yml` | Installs and manages ZSH, Oh My Zsh, Powerlevel10k, and the configured shell plugins/files on `linux_maintenance_targets` |
| `reboot-management.yml` | Reboots the management VM only after an explicit confirmation variable |
| `reboot-proxmox.yml` | Reboots Proxmox only after an explicit confirmation variable |
| `reboot-report.yml` | Reports uptime and reboot requirements after maintenance |
| `reboot-truenas.yml` | Checks middleware readiness and reboots TrueNAS only after explicit confirmation |
| `reboot-vms.yml` | Reboots Linux VMs and the monitoring LXC serially after explicit confirmation |
| `reboot-hermes.yml` | Reboots only the Hermes Agent VM after explicit confirmation |
| `truenas-health-check.yml` | Checks middleware readiness, version, and active alerts |
| `update-all.yml` | Imports the platform-specific update playbooks |
| `update-apt.yml` | Updates Ubuntu, Debian, Hermes, and monitoring targets |
| `update-fedora.yml` | Updates Fedora and reports whether a reboot may be needed |
| `update-management.yml` | Updates the AlmaLinux management VM |
| `update-opensuse.yml` | Refreshes and updates openSUSE, then checks affected processes |
| `update-proxmox.yml` | Verifies Proxmox and updates host packages |
| `update-truenas.yml` | Checks TrueNAS updates and optionally installs them and reboots |

### Helper Scripts

| Script | Behavior |
|---|---|
| `maintenance.sh` | Runs health checks, config backups, platform updates, TrueNAS updates, service checks, and reboot reporting |
| `reboot-pve.sh` | Runs the confirmed Proxmox reboot playbook |
| `reboot-truenas.sh` | Runs the confirmed TrueNAS reboot playbook |
| `reboot-management.sh` | Runs the confirmed management VM reboot playbook |
| `reboot-vms.sh` | Runs the confirmed Linux VM/LXC reboot playbook |

There is currently a `reboot-hermes.yml` playbook, but no separate `reboot-hermes.sh` helper script in the live repository.

### Maintenance Behavior

The live `maintenance.sh` does more than report available updates. It currently calls `update-truenas.yml` with:

```bash
-e truenas_apply_updates=true \\
-e truenas_reboot_after_update=true
```

That means the combined maintenance script is authorized to install an available TrueNAS update and request a reboot. Review that behavior before running the script during a normal maintenance window.

### Safety Controls

The current reboot playbooks use explicit Boolean confirmation variables and `serial: 1` where appropriate. Example:

```bash
ansible-playbook playbooks/reboot-proxmox.yml \
  -e confirm_proxmox_reboot=true
```

The TrueNAS update playbook defaults to `truenas_apply_updates: false`, but the current maintenance script overrides it to `true`.

### Running the Project

```bash
cd ~/homelab/ansible
export ANSIBLE_CONFIG="$(pwd)/ansible.cfg"
ansible-inventory --graph
ansible all -m ping
```

Run individual playbooks deliberately rather than treating the combined maintenance script as a harmless status command.
