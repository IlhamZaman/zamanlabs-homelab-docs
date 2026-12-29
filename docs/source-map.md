# Source Map

The uploaded files were reorganized as follows. Source wording was preserved wherever possible; only formatting and repository navigation were added.

| Original source | Repository destination | Treatment |
|---|---|---|
| `STEP 1.0 proxmox_ve_9_1_hardening_checklist(2).txt` | [`proxmox/proxmox-ve-9-1-hardening-checklist.md`](../proxmox/proxmox-ve-9-1-hardening-checklist.md) | Included and converted to Markdown |
| `STEP 1.5 SSH Public Key Only Authentication(2).txt` | [`security/ssh-public-key-only-authentication.md`](../security/ssh-public-key-only-authentication.md) | Included and converted to Markdown |
| `STEP 2 almalinux_installation_notes(3).txt` | [`management/almalinux-management-vm.md`](../management/almalinux-management-vm.md) | Included and converted to Markdown |
| `STEP 3 terraform_ansible_ubuntu2604_setup_and_troubleshooting(2).txt` | [`management/terraform-ansible-ubuntu-vm-workflow.md`](../management/terraform-ansible-ubuntu-vm-workflow.md) | Included and converted to Markdown |
| `STEP 4 cloudflare_gateway_vm_setup_notes(2).txt` | [`gateway/cloudflare-gateway-vm.md`](../gateway/cloudflare-gateway-vm.md) | Included and converted to Markdown |
| `STEP 5 truenas_lsi_raidz3_smb_setup(2).txt` | [`storage/truenas-hba-raidz3-smb.md`](../storage/truenas-hba-raidz3-smb.md) | Included and converted to Markdown |
| `STEP 6 Technitium DNS on openSUSE Leap(2).txt` | [`dns/technitium-dns-opensuse-leap.md`](../dns/technitium-dns-opensuse-leap.md) | Included and converted to Markdown |
| `STEP 7 Jellyfin Debian 13.4 VM Setup(2).txt` | [`media/jellyfin-debian-vm.md`](../media/jellyfin-debian-vm.md) | Included and converted to Markdown |
| `STEP 8 Proxmox Backups on TrueNAS NFS(2).txt` | [`proxmox/proxmox-backups-to-truenas-nfs.md`](../proxmox/proxmox-backups-to-truenas-nfs.md) | Included and converted to Markdown |
| `STEP 9 Kuma Monitoring(2).txt` | [`monitoring/uptime-kuma.md`](../monitoring/uptime-kuma.md) | Superseded by the December 5, 2026 completed Docker migration record; original native implementation retained in Git history |
| `STEP 10 Homepage Dashboard Setup(2).txt` | [`monitoring/homepage-dashboard.md`](../monitoring/homepage-dashboard.md) | Included and converted to Markdown |
| `STEP 11 Ansible Maintenance Automation(3).txt` | [`automation/ansible/`](../automation/ansible/) | Excluded because the live GitHub repository is newer |
| `STEP 12 Full Monitoring Stack Prometheus Grafana TrueNAS Proxmox Homepage(2).txt` | [`monitoring/prometheus-grafana-monitoring-stack.md`](../monitoring/prometheus-grafana-monitoring-stack.md) | Included and converted to Markdown |
| `STEP 13 Immich TrueNAS Nginx Remote Access.txt` | [`applications/immich/immich-truenas-nginx-remote-access.md`](../applications/immich/immich-truenas-nginx-remote-access.md) | Included and converted to Markdown |
| `STEP 14 File Browser TrueNAS Nginx Remote Access.txt` | [`applications/file-browser/file-browser-truenas-nginx-remote-access.md`](../applications/file-browser/file-browser-truenas-nginx-remote-access.md) | Included and converted to Markdown |
| `STEP 15 Hermes Agent Setup.txt` | [`ai/hermes-agent/hermes-agent-setup.md`](../ai/hermes-agent/hermes-agent-setup.md) | Included and converted to Markdown |
| `STEP 16 - Self-Hosted Honcho Memory for Hermes (Canonical).txt` | [`ai/hermes-agent/self-hosted-honcho-memory.md`](../ai/hermes-agent/self-hosted-honcho-memory.md) | Included and converted to Markdown |
| `STEP-17-HOGWARTS-SPELLS-ENCHANTMENTS-AND-TERMINOLOGY.txt` | [`ai/hogwarts/spells-enchantments-and-terminology.md`](../ai/hogwarts/spells-enchantments-and-terminology.md) | Included and converted to Markdown |
| `STEP 18 Proxmox and VM Firewall Configuration.txt` | [`proxmox/proxmox-and-vm-firewall-configuration.md`](../proxmox/proxmox-and-vm-firewall-configuration.md) | Included and converted to Markdown |

## New operational record (November 2026)

The [Proxmox VMID renumbering and resource pool organization record](../proxmox/vmid-renumbering-and-resource-pools.md) was authored from the **November 6, 2026 guided live migration and validation transcript**. It is a new operational change record, **not** one of the historical `STEP` source files listed above.

The [Jellyfin K3s + Longhorn Conversion](../media/Jellyfin-K3s-Longhorn-Conversion.md) runbook was authored from the **November 8–9, 2026 live migration, failure testing, rebuild, and validation session**. It documents only the final working three-server K3s/embedded-etcd architecture and the corrected deployment/recovery procedures; abandoned two-node and failed intermediate paths are intentionally omitted.

The [Gitea on Rocky Linux with Docker and Cloudflare Tunnel deployment record](../applications/gitea/gitea-rocky-linux-docker-cloudflare-tunnel.md) was authored from the **November 30, 2026 revised deployment guide and completion confirmation**. It documents the completed configuration and validation steps only. Account identifiers and secrets are omitted.

I extended my Gitea deployment record with the November 30, 2026 monitoring configuration and completion confirmation. I included the [working Grafana dashboard JSON](../monitoring/dashboards/gitea-rocky-grafana.json) alongside my monitoring documentation.

## December 2026 security remediation records

I documented [HSH-P2-009](../security/k3s-credentials-and-secrets-hardening.md) from my December 7 guided K3s remediation, the encryption/quorum checkpoint, the Ansible service-check transcript and the confirmed Hermes Agent health checks. The Jellyfin rebuild guide now uses the hardened administrative access and encryption settings for new clusters.

I documented [HSH-P2-012](../security/application-and-kernel-security-updates.md) from the December 7 application-upgrade and kernel-assessment results, the original deployment records and my exact Fedora package update command. Missing application command history and reboot details are represented as reconstructed equivalent procedures rather than verified terminal history. Only the successful remediation path is included.

## December 2026 Ansible backup remediation

I used my original backup review, the five playbook revisions, the Restic restore tests and my final promotion checks to document [Ansible Configuration Revamp | Phase 1 of 8, Backup Remediation and Encryption](../automation/ansible/phase-1-configuration-backups.md). I kept the September 29 Ansible reference in place. I separated my [one-time Alma-MGMT setup](../management/restic-on-alma-mgmt.md) from the [backup and recovery procedure](../automation/ansible/backup-and-restore.md) I use after promotion.

## December 2026 Ansible credential review

I used my project scan, migration helpers, Ansible recaps and dashboard checks to document [Phase 2 of the Ansible Configuration Revamp](../automation/ansible/phase-2-secrets.md). I recorded [my Homepage migration and rotation checks](../monitoring/homepage-proxmox-token.md) separately so I can find them when I restore the dashboard.

## December 2026 Ansible maintenance and reboot safeguards

I used my launcher comparisons, reboot previews, TrueNAS rollback and corrected preview, deployment results and final inventory checks to document [Phase 3 of the Ansible Configuration Revamp](../automation/ansible/phase-3-maintenance.md). I used Harry’s scheduler audit, collector comparisons and 30 synthetic tests for [my weekly maintenance notes](../ai/hogwarts/weekly-maintenance.md). I kept the live weekly run and the first automatic TrueNAS recovery as follow-ups.

I archived [the 13 Python helpers I used for Phases 1 through 3](../automation/ansible/scripts/README.md) alongside the walkthroughs. I kept the superseded TrueNAS script so I can compare the original preview with the corrected one.

## December 2026 Jellyfin K3s maintenance

I used my before-and-after inventory checks, etcd diagnosis, live rehearsals, package index refresh and installation results to document [Phase 4](../automation/ansible/phase-4-rolling-k3s-updates.md). I cross-checked the VM identities with Proxmox and Harry’s inventory review. I based [my maintenance procedure](../automation/ansible/jellyfin-k3s-maintenance.md) on the controller I installed on Alma-MGMT. I recorded the 150 offline tests separately from live recovery.

I kept [eleven Phase 4 Python files](../automation/ansible/scripts/README.md#phase-4). I reproduced the renamed rehearsal with the transformation in `phase4-names.py` and checked the result against its expected SHA-256. I verified the corrected maintenance source against the digest in both the installer and the recovery tests.

## December 2026 health checks and reporting

I based [Phase 5](../automation/ansible/phase-5-health-checks-and-failure-reporting.md) on the 15-host audit, the TrueNAS recheck, the installed alert playbook recap, my client preview and two consecutive application and storage samples. I checked the [service table and diagnostic commands](../automation/ansible/maintenance-health.md) against the final Alma-MGMT helpers.

I kept the [15 Phase 5 Python helpers and four final controller copies](../automation/ansible/scripts/README.md#phase-5). I checked all four copies against the expected digests in `phase5-policy-fix.py`. I used Harry’s installation results for [the collector and its 867 offline tests](../ai/hogwarts/weekly-maintenance.md#how-i-read-the-phase-5-report). I keep private rollback files, collector source and operational logs outside this repository. I still need a live report to confirm delivery and recovery after updates.
