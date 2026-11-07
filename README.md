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
    DASH[Fedora Dashboard VM<br/>Uptime Kuma and Homepage]
    DNS[openSUSE VM<br/>Technitium DNS]
    JF[Debian VM<br/>Jellyfin]
    IMM[Debian VM<br/>Immich]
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
    PVE --> JF
    PVE --> IMM
    PVE --> HERMES
    PVE --> APPS
    MGMT -->|SSH and Ansible| PVE
    MGMT -->|SSH and Ansible| TN
    MGMT -->|SSH and Ansible| MON
    MGMT -->|SSH and Ansible| DASH
    MGMT -->|SSH and Ansible| DNS
    MGMT -->|SSH and Ansible| JF
    MGMT -->|SSH and Ansible| IMM
    MGMT -->|SSH and Ansible| HERMES
    TN -->|SMB media| JF
    TN -->|NFS storage| IMM
    TN -->|NFS backups| PVE
    MON -->|Metrics| PVE
    MON -->|Metrics| TN
    DASH -->|Availability checks| PVE
    GW -->|Nginx reverse proxy| JF
    GW -->|Nginx reverse proxy| IMM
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
| [Applications](applications/) | Immich and File Browser remote-access deployments |
| [Automation](automation/) | Current Ansible architecture and Terraform references |
| [AI](ai/) | Hermes Agent, self-hosted Honcho, and Hogwarts operating model |
| [Repository notes](docs/) | Source mapping and publication checklist |

## November 2026 Proxmox VMID Reorganization

On **November 6, 2026**, all **11 existing Proxmox guests** were renumbered in place so that each VMID/CTID matches the final octet of its IPv4 address. The existing Jellyfin VM is now **VMID 240** and remains the planned **main K3s node**; **241** is reserved as the proposed future worker. The resource-pool grouping uses **`Jellyfin`**, not `Kubernetes`. Guest disks, network identities, TrueNAS mounts, and application data were preserved, with no backup restores.

Read the full [migration record and resource-pool guide](proxmox/vmid-renumbering-and-resource-pools.md) for the before/after inventory, shutdown sequence, QEMU/LXC differences, TrueNAS RAIDZ3 and PCI passthrough safeguards, DNS/Nginx testing, pool organization, and follow-up checks. Older installation guides intentionally retain their historical VMIDs.

## Current Ansible Source of Truth

The old STEP 11 notes are not included. The current automation documentation is based on the live [`IlhamZaman/ansible-homelab-automation`](https://github.com/IlhamZaman/ansible-homelab-automation) repository as reviewed on **September 29, 2026**.

See [automation/ansible](automation/ansible/) for the current inventory groups, playbooks, scripts, safety controls, and configuration model.

## Documentation Rules

- Keep secrets, private keys, API tokens, passwords, `.env` files, Terraform state, and raw backup archives out of Git.
- Use placeholders in public examples.
- Record the goal, architecture, implementation, validation, problems, root cause, and recovery steps for each major change.
- Update the relevant system folder instead of creating a new chronological STEP file.
- Treat commands copied from historical notes as examples until verified against the live system.
