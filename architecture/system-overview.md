# System Overview

## Platform

The homelab is centered on a single Proxmox VE host. Infrastructure services run in dedicated VMs or an LXC rather than directly on the hypervisor.

## Management Plane

The AlmaLinux 10 management VM is the control point for SSH, Ansible, Terraform, Git, and maintenance scripts. The current Ansible project manages Proxmox, TrueNAS, Linux VMs, the monitoring LXC, and the management VM with platform-specific playbooks.

Remote management does not require public SSH. Alma-MGMT also runs a dedicated Cloudflare connector for the WARP/private-routing path to `192.168.1.252/32`; that path is separate from the Ubuntu Gateway tunnel used for web applications and administrative services.

## Storage Plane

TrueNAS owns the physical data drives through HBA passthrough and provides SMB and NFS storage. Proxmox stores backups on a TrueNAS NFS dataset. Jellyfin uses TrueNAS-backed media storage, while Immich uses an NFS-backed application/media path.

## Access Plane

The Ubuntu Gateway centralizes Nginx and the main Cloudflare Tunnel connector. Public application traffic for Jellyfin, Immich, and File Browser reaches Nginx directly through the normal public HTTPS path; those services use Cloudflare DNS but are not carried through the application tunnel.

The Cloudflare Tunnel remains the access path for intended internal or administrative web services such as Proxmox, the TrueNAS GUI, Uptime Kuma, Homepage, Grafana, and Prometheus.

Alma-MGMT remote SSH uses its own Cloudflare Zero Trust/WARP private-network path and still requires normal OpenSSH public-key authentication at the VM.

## Monitoring Plane

Prometheus, Grafana, and exporters run in the monitoring LXC. Uptime Kuma and Homepage share a Fedora VM and provide availability checks and a visual service portal. The Debian monitoring host uses the `prometheus-node-exporter.service` package service name where applicable.

## Application Plane

Dedicated VMs isolate Jellyfin, Immich, Minecraft, Technitium DNS, and Hermes Agent. Hermes uses a self-hosted Honcho stack on the same VM for persistent agent memory.

## November 2026 VMID Convention and Logical Pools

As of **November 6, 2026**, all eleven existing Proxmox guests use their IPv4 address's **final octet as VMID/CTID**. The physical Proxmox host `pve` remains `192.168.1.242`, outside the guest numbering scheme. The logical pool organization is Infrastructure (`239`, `252`, `254`), Storage (`253`), Applications (`208`), Monitoring (`224`, `226`), Jellyfin (`240`), Minecraft (`207`, `245`), and AI (`246`).

Jellyfin's existing Debian VM `240` is **planned** to become the primary K3s server/control plane, with a **future** second VM `241` as a worker. Kubernetes was **not deployed** as part of the VMID reorganization. In Proxmox's Pool View, the physical `pve` node does not appear in the tree; use Server View for node administration.

For the full before/after mapping, storage safeguards, testing evidence, and pool administration commands, see [Proxmox VMID renumbering and resource pools](../proxmox/vmid-renumbering-and-resource-pools.md).
