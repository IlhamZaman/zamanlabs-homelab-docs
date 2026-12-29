# Zaman Labs Homelab Documentation

This repository is the organized technical record for the Zaman Labs homelab. It covers the Proxmox platform, management VM, storage, DNS, monitoring, applications, automation, and the Hermes Agent environment.

The individual documents preserve the original implementation notes and troubleshooting history. They are grouped by system instead of by chronological STEP number so the repository can grow as a living technical notebook.

> [!IMPORTANT]
> This repository contains documentation, not a one-command deployment. Review every command before running it. Version numbers, IP addresses, paths, and application behavior may change after a document was written.

## High-Level Architecture

```mermaid
flowchart TD
    Internet((Internet))
    CF[Cloudflare DNS / Zero Trust]
    Router[Verizon CR1000A]
    PVE[Proxmox VE Hypervisor]
    MGMT[AlmaLinux 10 Management VM<br/>Ansible and Terraform]
    GW[Ubuntu Gateway VM<br/>Nginx and cloudflared]
    TN[TrueNAS SCALE VM<br/>HBA Passthrough and RAIDZ3]
    MON[Monitoring LXC<br/>Prometheus and Grafana]
    DASH[Fedora Dashboard VM<br/>Docker Compose: Uptime Kuma and Homepage]
    DNS[openSUSE VM<br/>Technitium DNS]
    JFMAIN[VM 240<br/>jellyfin-main<br/>K3s + etcd + Jellyfin primary]
    JFFAIL[VM 243<br/>jellyfin-failover<br/>K3s + etcd + Jellyfin failover]
    JFCP[VM 244<br/>jellyfin-k3s-control-plane<br/>K3s + etcd quorum only]
    IMM[Debian VM<br/>Immich]
    GITEA[VM 229<br/>rocky-gitea<br/>Docker + Gitea]
    HERMES[Ubuntu VM<br/>Hermes Agent and Honcho]
    APPS[Other Debian VMs<br/>Minecraft and services]

    Internet --> CF
    Internet --> Router
    Router --> GW
    Router --> PVE
    GW -. outbound application/admin tunnel .-> CF
    MGMT -. dedicated WARP private-routing tunnel .-> CF
    PVE --> MGMT
    PVE --> GW
    PVE --> TN
    PVE --> MON
    PVE --> DASH
    PVE --> DNS
    PVE --> JFMAIN
    PVE --> JFFAIL
    PVE --> JFCP
    PVE --> IMM
    PVE --> GITEA
    PVE --> HERMES
    PVE --> APPS
    MGMT -->|SSH and Ansible| PVE
    MGMT -->|SSH and Ansible| TN
    MGMT -->|SSH and Ansible| MON
    MGMT -->|SSH and Ansible| DASH
    MGMT -->|SSH and Ansible| DNS
    MGMT -->|SSH and Ansible| JFMAIN
    MGMT -->|SSH and Ansible| JFFAIL
    MGMT -->|SSH and Ansible| JFCP
    MGMT -->|SSH and Ansible| IMM
    MGMT -->|SSH and Ansible| HERMES
    TN -->|SMB media| JFMAIN
    TN -->|SMB media| JFFAIL
    TN -->|NFS storage| IMM
    TN -->|NFS backups| PVE
    MON -->|Metrics| PVE
    MON -->|Metrics| TN
    MON -->|Host and authenticated application metrics| GITEA
    DASH -->|Availability checks| PVE
    GW -->|Nginx primary/backup| JFMAIN
    GW -->|Nginx primary/backup| JFFAIL
    GW -->|Nginx reverse proxy| IMM
    GW -->|Cloudflare Tunnel origin HTTP 3000| GITEA
    DASH -->|HTTP health check| GITEA
    GW -->|Nginx reverse proxy / File Browser| TN
```

## Documentation Index

| Area | Contents |
|---|---|
| [Proxmox](proxmox/) | Hypervisor hardening, backups, and [November 2026 VMID renumbering / resource pools](proxmox/vmid-renumbering-and-resource-pools.md) |
| [Security](security/) | SSH authentication, Internet-service hardening, and post-hardening validation |
| [Management](management/) | AlmaLinux control VM and Terraform/Ansible VM workflow |
| [Gateway](gateway/) | Central Ubuntu gateway, Nginx, and Cloudflare Tunnel |
| [Storage](storage/) | TrueNAS, HBA passthrough, RAIDZ3, and SMB |
| [DNS](dns/) | Technitium DNS on openSUSE Leap |
| [Media](media/) | Jellyfin deployment and TrueNAS media access |
| [Monitoring](monitoring/) | Uptime Kuma, Homepage, Prometheus, Grafana, and exporters |
| [Applications](applications/) | Immich, File Browser, and [Gitea on Rocky Linux](applications/gitea/) |
| [Automation](automation/) | Current Ansible architecture and Terraform references |
| [AI](ai/) | Hermes Agent, self-hosted Honcho, and Hogwarts operating model |
| [Repository notes](docs/) | Source mapping and publication checklist |

## November 2026 Proxmox VMID Reorganization

On **November 6, 2026**, the **11 guests that existed at the time** were renumbered in place so each VMID/CTID matched the final octet of its IPv4 address. That historical migration preserved guest disks, network identities, TrueNAS mounts, and application data with no backup restores.

The Jellyfin platform was subsequently converted on **November 8–9, 2026** into a three-server K3s embedded-etcd cluster: **VMID 240 / `192.168.1.240` (`jellyfin-main`)** is the preferred Jellyfin node, **VMID 243 / `192.168.1.243` (`jellyfin-failover`)** is the Jellyfin failover node, and **VMID 244 / `192.168.1.244` (`jellyfin-k3s-control-plane`)** is a tainted control-plane/quorum-only node. Longhorn keeps two Jellyfin-state replicas on `.240` and `.243`; Nginx at `.254` uses `.240:8096` as primary and `.243:8096` as backup. See the [Jellyfin K3s + Longhorn conversion runbook](media/Jellyfin-K3s-Longhorn-Conversion.md).

Read the full [migration record and resource-pool guide](proxmox/vmid-renumbering-and-resource-pools.md) for the before/after inventory, shutdown sequence, QEMU/LXC differences, TrueNAS RAIDZ3 and PCI passthrough safeguards, DNS/Nginx testing, pool organization, and follow-up checks. Older installation guides intentionally retain their historical VMIDs.

## November 2026 Gitea Deployment

On **November 30, 2026**, I deployed Gitea on **VMID 229 / `192.168.1.229` (`rocky-gitea`)** using Rocky Linux 9.9, Docker Compose, and SQLite. Gitea is reachable directly over the LAN on port `3000` and remotely through my existing dashboard-managed Ubuntu Gateway Cloudflare Tunnel at `https://git.zaman-labs.dev`. The [deployment record](applications/gitea/gitea-rocky-linux-docker-cloudflare-tunnel.md) covers the implementation, cache bypass, authentication, Git validation, backups, and monitoring. I also integrated Node Exporter and Gitea's authenticated native metrics into my existing Prometheus instance on Monitoring LXC 224, and imported my dedicated [Gitea Grafana dashboard](monitoring/dashboards/gitea-rocky-grafana.json).

## December 2026 Homepage Security Hardening

On **December 5, 2026**, I migrated my native Homepage installation on **VMID 226 / `192.168.1.226`** to Docker Compose (`v2.9.1`) under `/opt/homepage-docker/app`. I preserved the original configuration and custom assets, enforced Cloudflare Access for the public hostname, and replaced its full-administrator TrueNAS API key with a dedicated, expiring read-only credential. Uptime Kuma remained unchanged. This completed finding HSH-P2-001 from my Zaman Labs Security Hardening Audit: Phase II. See my [Homepage migration and hardening record](monitoring/homepage-dashboard.md).

## December 2026 TrueNAS Security Update

On **December 5, 2026**, I upgraded TrueNAS on **VMID 253 / `192.168.1.253`** from `25.10.7` to `25.10.8` and confirmed that my infrastructure was working properly afterward. This completed HSH-P2-002 of my Zaman Labs Security Hardening Audit: Phase II, bringing my remediation progress to **2 of 18 findings**. See my [TrueNAS security update record](storage/truenas-25-10-8-security-update.md).

## December 2026 Uptime Kuma Security Hardening

On **December 5, 2026**, I migrated Uptime Kuma on **VMID 226 / `192.168.1.226`** from native PM2 (`2.3.2`) to Docker Compose (`2.5.13-rootless`) under `/opt/uptime-kuma-docker/app`. I preserved my monitoring data, backed up both native SQLite directories, restricted service privileges and retained the existing Cloudflare Access endpoint. This addressed the software and excessive-privilege portions of HSH-P2-007, bringing my Phase II remediation tracker to **3 of 18 findings**. See my [Uptime Kuma migration record](monitoring/uptime-kuma.md).

## December 2026 Gitea Firewall Hardening

On **December 7, 2026**, I enabled Proxmox NIC-level firewall enforcement on **VMID 229 / `192.168.1.229` (`rocky-gitea`)** for both IPv4 and IPv6. I verified inbound and outbound firewall attachment, successful SSH access from Alma-MGMT, and an HTTP `200` response from Gitea. I preserved the existing LAN policy and completed the change without service restarts or a VM reboot. This remediated HSH-P2-008, bringing my Phase II remediation tracker to **4 of 18 findings**. See my [Gitea firewall remediation record](proxmox/proxmox-and-vm-firewall-configuration.md#december-2026-gitea-nic-firewall-enforcement-hsh-p2-008).

## December 2026 K3s Credentials and Secrets Hardening

On **December 7, 2026**, I restricted my three-server Jellyfin K3s administrative kubeconfig to root-owned mode `0600` and enabled AES-CBC Secrets encryption at rest. I completed key rotation and re-encryption through two controlled rolling restart rounds while retaining etcd quorum. My final cluster checkpoint showed synchronized encryption hashes and three healthy etcd voters; Ansible and Hermes Agent health checks passed, and Jellyfin and Longhorn remained operational. This remediated HSH-P2-009, bringing my Phase II tracker to **5 of 18 findings**. See my [K3s security remediation record](security/k3s-credentials-and-secrets-hardening.md).

## December 2026 Application and Kernel Security Updates

On **December 7, 2026**, I upgraded Immich on VM 208 from v3.3.3 to v3.4.2 with immutable application image digests, preserving PostgreSQL 17.12 and all 11,358 assets. I upgraded native Prometheus on LXC 224 from 3.11.3 to 3.13.6, validated all 14 alerting rules and confirmed 18/18 scrape targets up. I addressed pending kernel activation through controlled reboots and cleared Fedora advisory `FEDORA-2026-a275b9fb03` on Dashboard VM 226. The final assessment reported HSH-P2-012 remediated, bringing my Phase II tracker to **6 of 18 findings (33.3%)**. See my [application and kernel security update record](security/application-and-kernel-security-updates.md) for the implementation, verified results and evidence boundaries.

## Current Ansible Source of Truth

The old STEP 11 notes are not included. The current automation documentation is based on the live [`IlhamZaman/ansible-homelab-automation`](https://github.com/IlhamZaman/ansible-homelab-automation) repository as reviewed on **September 29, 2026**.

See [automation/ansible](automation/ansible/) for the current inventory groups, playbooks, scripts, safety controls, and configuration model.

## Ansible Configuration Revamp

I archived the [43 Python files from Phases 1 through 5](automation/ansible/scripts/README.md) with notes on what each one changed or checked.

### Phase 1 of 8 | Backup Remediation and Encryption

On **December 24, 2026**, I finished the first phase of the project. Before changing how I handle credentials, updates and reboots, I wanted to know I could restore every configuration I collected.

I found nine older project archives inside my management backup, moved collection outside the project and tested encrypted restores on Alma-MGMT. My final run covered all 14 targets. I promoted v5 to `playbooks/backup-configs.yml` after the restored files matched.

I kept my September notes above for context. I documented [how I fixed the backups](automation/ansible/phase-1-configuration-backups.md), [how I set up Restic on Alma-MGMT](management/restic-on-alma-mgmt.md) and [how I run a backup or recover files](automation/ansible/backup-and-restore.md).

### Phase 2 of 8 | Secrets Management and Credential Isolation

On **December 24, 2026**, I moved the Proxmox widget secret out of Homepage’s service configuration, regenerated it and checked the live metrics. I also changed what my Ansible checks print and tested the results across 11 hosts.

I documented [how I audited credentials and protected task output](automation/ansible/phase-2-secrets.md) and [how I changed the Homepage widget](monitoring/homepage-proxmox-token.md). That brought me to **2 of 8 phases** on December 24.

### Phase 3 of 8 | Maintenance and Reboot Safeguards

On **December 27, 2026**, I kept Harry’s Sunday maintenance unattended and added checks that stop updates if I can’t verify host health or restore the current backup. I still approve individual reboots separately. TrueNAS can reboot automatically after an update.

I documented [how I deployed and verified the safeguards](automation/ansible/phase-3-maintenance.md) and [how I read Harry’s weekly report](ai/hogwarts/weekly-maintenance.md). That brought me to **3 of 8 phases**.

### Phase 4 of 8 | Rolling K3s Updates

On **December 27, 2026**, I [separated my three Jellyfin K3s servers from bulk APT updates and generic reboots](automation/ansible/phase-4-rolling-k3s-updates.md). Harry still checks them, backs up their configurations and reports pending reboots. I now [review packages one VM at a time](automation/ansible/jellyfin-k3s-maintenance.md), leaving whichever VM runs Jellyfin until last.

I refreshed all three VMs and found no pending packages. All four live health checks passed. I also tested 150 failures offline and confirmed that each stopped the next package step. I still need to verify recovery after a real patch and a separately approved reboot.

### Phase 5 of 8 | Health Checks and Failure Reporting

On **December 29, 2026**, I finished [the health checks and reporting changes](automation/ansible/phase-5-health-checks-and-failure-reporting.md). I set [15 required and 17 advisory checks across 15 hosts](automation/ansible/maintenance-health.md#my-service-policy). If DNS is down, I stop before updating any hosts. If Minecraft is stopped, Harry warns me and continues.

I added weekly checks for Docker, Jellyfin and TrueNAS before and after updates. I tested DNS and application endpoints from Alma-MGMT separately. [Harry’s collector](ai/hogwarts/weekly-maintenance.md#how-i-read-the-phase-5-report) passed 867 offline checks before and after installation. I still need to confirm recovery and report delivery during a real maintenance run.

I’ve completed **5 of 8 phases**. Next I’ll review which tasks need elevated privileges in Phase 6, Least Privilege.

## Documentation Rules

- Keep secrets, private keys, API tokens, passwords, `.env` files, Terraform state, and raw backup archives out of Git.
- Use placeholders in public examples.
- Record the goal, architecture, implementation, validation, problems, root cause, and recovery steps for each major change.
- Update the relevant system folder instead of creating a new chronological STEP file.
- Treat commands copied from historical notes as examples until verified against the live system.
