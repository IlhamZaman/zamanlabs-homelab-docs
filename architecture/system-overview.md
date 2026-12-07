# System Overview

## Platform

The homelab is centered on a single Proxmox VE host. Infrastructure services run in dedicated VMs or an LXC rather than directly on the hypervisor.

## Management Plane

The AlmaLinux 10 management VM is the control point for SSH, Ansible, Terraform, Git, and maintenance scripts. The current Ansible project manages Proxmox, TrueNAS, Linux VMs, the monitoring LXC, and the management VM with platform-specific playbooks.

Remote management does not require public SSH. Alma-MGMT also runs a dedicated Cloudflare connector for the WARP/private-routing path to `192.168.1.252/32`; that path is separate from the Ubuntu Gateway tunnel used for web applications and administrative services.

## Storage Plane

TrueNAS owns the physical data drives through HBA passthrough and provides SMB and NFS storage. Proxmox stores backups on a TrueNAS NFS dataset. Jellyfin uses TrueNAS-backed media storage, while Immich uses an NFS-backed application/media path.

On December 5, 2026, I upgraded TrueNAS VM 253 (`192.168.1.253`) from `25.10.7` to `25.10.8` and confirmed normal operation afterward, completing HSH-P2-002. See my [TrueNAS security update record](../storage/truenas-25-10-8-security-update.md).

## Access Plane

The Ubuntu Gateway centralizes Nginx and the main Cloudflare Tunnel connector. Public application traffic for Jellyfin, Immich, and File Browser reaches Nginx directly through the normal public HTTPS path; those services use Cloudflare DNS but are not carried through the application tunnel.

The Cloudflare Tunnel remains the access path for intended internal or administrative web services such as Proxmox, the TrueNAS GUI, Uptime Kuma, Homepage, Grafana, and Prometheus.

I also publish Gitea (`git.zaman-labs.dev`) through the existing dashboard-managed Ubuntu Gateway tunnel. The connector forwards HTTP traffic directly to `192.168.1.229:3000`; LAN clients can reach that origin independently. See [Gitea deployment](../applications/gitea/gitea-rocky-linux-docker-cloudflare-tunnel.md).

On December 7, 2026, I enabled Proxmox NIC-level firewall enforcement for Gitea VM 229 on IPv4 and IPv6, verified the effective inbound and outbound firewall attachments, and confirmed SSH access from Alma-MGMT and HTTP availability. I retained the existing LAN policy. See my [HSH-P2-008 remediation record](../proxmox/proxmox-and-vm-firewall-configuration.md#december-2026-gitea-nic-firewall-enforcement-hsh-p2-008).

Alma-MGMT remote SSH uses its own Cloudflare Zero Trust/WARP private-network path and still requires normal OpenSSH public-key authentication at the VM.

## Monitoring Plane

Prometheus, Grafana, and exporters run in the monitoring LXC. I run Uptime Kuma and Homepage using separate Docker Compose projects on Fedora Dashboard VM 226 (`192.168.1.226`), providing availability checks and a visual service portal. On December 5, 2026, I migrated Homepage to v2.9.1 under `/opt/homepage-docker/app`, preserved the existing dashboard configuration, secured external access with Cloudflare Access, and replaced its TrueNAS administrator key with an expiring read-only credential. See my [Homepage migration record](../monitoring/homepage-dashboard.md). I subsequently migrated Uptime Kuma from native PM2 v2.3.2 to the v2.5.13 rootless image under `/opt/uptime-kuma-docker/app`, retaining port `3001`, its existing monitoring data and Cloudflare Access policy. See my [Uptime Kuma migration record](../monitoring/uptime-kuma.md). The Debian monitoring host uses the `prometheus-node-exporter.service` package service name where applicable.

I collect host metrics from `rocky-gitea` (`192.168.1.229:9100`) and authenticated application metrics from its native `/metrics` endpoint (`192.168.1.229:3000`) using Prometheus on Monitoring LXC 224. I visualize both in my dedicated [Gitea Grafana dashboard](../monitoring/dashboards/gitea-rocky-grafana.json), alongside my Uptime Kuma availability checks and Homepage service entry.

## Application Plane

Dedicated VMs isolate Immich, Minecraft, Technitium DNS, Hermes Agent, and Gitea. I deployed Gitea on Rocky Linux 9.9 (`rocky-gitea`, VMID 229) on November 30, 2026, using Docker Compose, SQLite, and persistent data under `/opt/gitea`. Jellyfin now runs as a single active Kubernetes workload across a three-server K3s embedded-etcd cluster: `jellyfin-main` (`192.168.1.240`) is preferred, `jellyfin-failover` (`192.168.1.243`) is the failover node, and `jellyfin-k3s-control-plane` (`192.168.1.244`) is a tainted control-plane/quorum-only server. Longhorn maintains two Jellyfin-state replicas on `.240` and `.243`; `.244` does not host Jellyfin or Longhorn storage. Hermes uses a self-hosted Honcho stack on the same VM for persistent agent memory.

## November 2026 VMID Convention and Logical Pools

On **November 6, 2026**, the eleven guests that existed at the time were renumbered so their VMID/CTID matched the final octet of their IPv4 address. The physical Proxmox host `pve` remains `192.168.1.242`, outside the guest numbering scheme. The later Jellyfin HA build added VMIDs `243` and `244`; the Jellyfin pool now contains `240`, `243`, and `244`.

As of **November 9, 2026**, the Jellyfin cluster is live: `.240`, `.243`, and `.244` are all K3s `control-plane,etcd` servers. Only `.240` and `.243` are labeled Jellyfin-capable and hold Longhorn storage replicas; `.244` is tainted `dedicated=control-plane:NoSchedule`. Controlled Jellyfin moves between `.240` and `.243` were validated at roughly 27 seconds, and automatic hard-failure recovery was validated in both directions. See [Jellyfin K3s + Longhorn Conversion](../media/Jellyfin-K3s-Longhorn-Conversion.md). In Proxmox's Pool View, the physical `pve` node does not appear in the tree; use Server View for node administration.

For the full before/after mapping, storage safeguards, testing evidence, and pool administration commands, see [Proxmox VMID renumbering and resource pools](../proxmox/vmid-renumbering-and-resource-pools.md).

## December 2026 Security Baseline Updates

On December 7, 2026, I hardened all three Jellyfin K3s servers with root-owned `0600` administrative kubeconfigs and AES-CBC Kubernetes Secrets encryption. The existing embedded-etcd membership, Jellyfin placement and Longhorn replication remain unchanged. Administrative checks use authorized privilege elevation rather than a world-readable kubeconfig. See [HSH-P2-009](../security/k3s-credentials-and-secrets-hardening.md).

I upgraded Immich on VM 208 to v3.4.2 using immutable server and machine-learning image digests, retaining PostgreSQL 17.12 and the existing NFS media library. I upgraded Prometheus on LXC 224 to 3.13.6 without changing its configuration, TSDB path, retention or Grafana integration. My final patch-management assessment reported kernel activation resolved and Dashboard VM 226 clear of pending package updates. See [HSH-P2-012](../security/application-and-kernel-security-updates.md) for confirmed results and remaining evidence limitations.
