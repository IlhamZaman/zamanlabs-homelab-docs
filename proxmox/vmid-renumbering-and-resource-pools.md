# Proxmox VMID Renumbering and Resource Pool Organization

**Completed:** November 6, 2026  
**Platform:** Zaman Labs single-node Proxmox VE 9.x homelab (`pve`, `192.168.1.242`)  
**Outcome:** 11 of 11 existing guests renumbered successfully; their IP addresses and application data were preserved. Logical resource pools were then organized for easier navigation.  
**Scope:** 10 QEMU virtual machines, 1 unprivileged LXC container, storage dependencies, firewall associations, automation references, and the Proxmox resource tree.

> [!IMPORTANT]
> This is a **completed change record**, not a general-purpose or officially supported VMID-rename procedure. The project used manual, offline disk/path/configuration renames because the guests had known, simple storage layouts. An incorrect in-place rename can make a guest unbootable or detach its disks. **Do not execute the examples against other guests without checking their current configuration, storage backend, snapshots, mount points, HA/replication setup, passthrough devices, and external references.** Proxmox's supported alternative is backup and restore under a different VMID.
>
> Existing backups were kept as a safety net; **no new backups were created and no backup restores were performed** for the renumbering.

## 1. Why this project was done

Previously, guests had sequential VMIDs (`100`–`110`), which made it difficult to identify a system's address just by looking at the Proxmox sidebar. The goals were to:

1. Set each guest's **VMID/CTID to the final octet of its IPv4 address**. For example, `192.168.1.240` became VMID `240`.
2. Preserve **existing VMs and LXCs, operating systems, application state, MAC addresses, static/DHCP addresses, mounted shares, and firewall rules**.
3. Keep the **current Jellyfin Debian VM** as the future **main K3s server/control-plane node**. It is VMID `240`; a second, separate worker is planned for VMID/IP `.241`.
4. Organize the left-hand resource tree into purpose-based **resource pools**, with the cluster group named **`Jellyfin`**, not `Kubernetes`.
5. Avoid moving disks to new datastores, reinstalling guests, reconfiguring the LAN, or restoring older backup images over current data.

The rule applies to **guests**, not the host or router. The physical Proxmox node remains `pve` at `192.168.1.242`; the LAN router is `192.168.1.1`. IP addresses are all in `192.168.1.0/24`.

## 2. Final guest inventory and change log

All VMIDs below refer to actual existing guests, unless marked as planned. `Monitoring` is an **LXC**, not a QEMU VM. The renamed Minecraft server labels are intentional: the guest originally named `Minecraft-2` became `Minecraft-Server-1`, and the guest originally named `Minecraft-1` became `Minecraft-Server-2`.

| Original ID | Final ID | Final name | Guest type | IPv4 address | Resource pool |
|---:|---:|---|---|---|---|
| 108 | **207** | Minecraft-Server-1 | QEMU | `192.168.1.207` | `Minecraft` |
| 109 | **208** | Immich | QEMU | `192.168.1.208` | `Applications` |
| 107 | **224** | Monitoring | LXC | `192.168.1.224` | `Monitoring` |
| 106 | **226** | Dashboard | QEMU | `192.168.1.226` | `Monitoring` |
| 104 | **239** | Technitium-DNS | QEMU | `192.168.1.239` | `Infrastructure` |
| 105 | **240** | Jellyfin | QEMU | `192.168.1.240` | `Jellyfin` |
| 103 | **245** | Minecraft-Server-2 | QEMU | `192.168.1.245` | `Minecraft` |
| 110 | **246** | Hermes-Agent | QEMU | `192.168.1.246` | `AI` |
| 100 | **252** | Management (Alma-MGMT) | QEMU | `192.168.1.252` | `Infrastructure` |
| 101 | **253** | TrueNAS | QEMU | `192.168.1.253` | `Storage` |
| 102 | **254** | Gateway | QEMU | `192.168.1.254` | `Infrastructure` |

**Future only:** a new Jellyfin/K3s worker is proposed as VMID `241` at `192.168.1.241`, subject to verifying the IP is free before provisioning. No new VM or Kubernetes cluster was deployed during this project.

### Migration sequence and results

The guests were processed **one at a time**, with shutdown, renumbering, startup, and service verification before proceeding:

| Order | Guest | Change | What was confirmed |
|---:|---|---|---|
| 1 | Minecraft-Server-1 (formerly Minecraft-2) | `108 → 207` | VM running; 3/3 ICMP responses; TCP port `2025` open |
| 2 | Minecraft-Server-2 (formerly Minecraft-1) | `103 → 245` | VM running; 3/3 ICMP responses; no packet loss |
| 3 | Hermes-Agent | `110 → 246` | Owner confirmed migrated guest worked |
| 4 | Dashboard / Uptime Kuma | `106 → 226` | Owner confirmed migrated guest worked |
| 5 | Monitoring LXC | `107 → 224` | RAW root disk and firewall moved; container and monitoring services working |
| 6 | Immich | `109 → 208` | NFS mounted, all four Docker services healthy, application working |
| 7 | Jellyfin | `105 → 240` | SMB media mount, Jellyfin service, and application playback working |
| 8 | Alma-MGMT | `100 → 252` | Control VM available; Ansible Core `2.21.3` and Terraform `1.17.1` executed |
| 9 | Technitium DNS | `104 → 239` | External UDP/TCP queries and authoritative local `pve.home.arpa` query succeeded |
| 10 | Ubuntu Gateway | `102 → 254` | Nginx config valid; service active; ports `80` and `443` listening on IPv4/IPv6 |
| 11 | TrueNAS SCALE | `101 → 253` | PCI passthrough preserved; eight-drive RAIDZ3 and boot pool online, data intact |

The owner subsequently confirmed **Immich and Jellyfin work correctly after the final TrueNAS restart**, that the Proxmox NFS backup storage is **active**, and that **Terraform is working**. Testing of every publicly routed URL was not captured in the command output, so the Nginx listener checks are not presented as proof of external reachability.

## 3. Environment and storage architecture

The Proxmox storage configuration at the time of the work was:

| Proxmox storage ID | Backend | Path / use |
|---|---|---|
| `VMs` | Directory on ext4 (`/dev/sdj`) | `/mnt/VMs`; guest virtual disks, templates, ISOs, and selected backups |
| `TrueNAS-PVE-BAK` | NFS from `192.168.1.253` | `/mnt/pve/TrueNAS-PVE-BAK`; export `/mnt/SeagateNAS/Proxmox-Backups` |
| `local` | Directory | `/var/lib/vz`; ISOs, backups, templates |
| `local-lvm` | LVM-thin | Additional local images/rootdir storage; not involved in these moves |

For the migrated QEMU guests, a typical disk reference was:

```ini
scsi0: VMs:108/vm-108-disk-0.qcow2,...
```

On disk, this corresponded to:

```text
/mnt/VMs/images/108/vm-108-disk-0.qcow2
```

Renumbering the guest in place required changing **all three** connected pieces: the directory ID, the disk filename, and the reference in `/etc/pve/qemu-server/<VMID>.conf`. Any `/etc/pve/firewall/<VMID>.fw` also had to follow the new ID. The LXC used the same directory-based naming convention but a `.raw` root filesystem and a configuration under `/etc/pve/lxc/`.

`/mnt/VMs` was verified mounted as an **ext4 filesystem** before renaming. The same-filesystem `mv` operations renamed paths **without duplicating or converting the guest disk data**.

### Backup placement and dependencies

- Existing **TrueNAS (`101`)** and **Immich (`109`)** backups were stored on the independent `VMs` filesystem, not on a filesystem served by TrueNAS.
- Other existing guest backups were on `TrueNAS-PVE-BAK`; older backup archives retain **their original VMIDs** (`100`–`110`). Renumbering does not rename or reassign those archive identifiers.
- Since TrueNAS itself exports the NFS backup storage, that storage becomes unavailable when TrueNAS is shut down. For the final cutover it was temporarily disabled in Proxmox and then re-enabled.
- Older backups remained available for recovery, but **they were not restored**. Restoring an older archive would have reverted guest data to its backup timestamp, one reason the owner chose a carefully controlled in-place migration.

> [!CAUTION]
> A backup saved on the same underlying physical storage as the original guest is **not independent protection** against that storage failing. This project deliberately reused existing backups and did not change the broader backup strategy.

## 4. Repeated migration workflow (QEMU guests)

The repeated process was manual and **performed only after reviewing each guest's real configuration**. Typical read-only checks on the Proxmox host:

```bash
sudo qm list
sudo pct list
sudo qm config <OLD_ID>
sudo qm listsnapshot <OLD_ID>
sudo pvesm list VMs --vmid <OLD_ID>
sudo ls -lah /mnt/VMs/images/<OLD_ID>
sudo ls -lah /etc/pve/firewall/<OLD_ID>.fw 2>/dev/null || true
sudo pvesm status
```

`pvesm config` **is not a valid command** on this system; storage definitions were inspected with:

```bash
sudo cat /etc/pve/storage.cfg
```

### Preconditions checked on every ordinary QEMU guest

- The intended destination VMID was unused by **both** QEMU and LXC.
- The guest had **no snapshots** (`qm listsnapshot` showed only `current`).
- Its configuration pointed to the expected **single** QCOW2 disk in `VMs` and the disk existed on the host.
- A corresponding per-VM firewall file existed and would be transferred.
- No other disk files, passthrough devices, special mounts, or automation references were overlooked.
- The original VM was **gracefully stopped** before renaming. It was never started concurrently with the new ID.

The actual sequence was:

1. `sudo qm shutdown <OLD_ID> --timeout 120` followed by `sudo qm status <OLD_ID>`; proceed only at `status: stopped`.
2. Confirm the new configuration, disk directory, disk filename, and firewall path **did not exist**.
3. Rename the old directory on the same filesystem; rename the QCOW2 file so its basename uses the new ID.
4. Create `/etc/pve/qemu-server/<NEW_ID>.conf` based on the existing config, changing the disk reference to the new volume ID; do not invent new CPU, network, or firmware values.
5. Check the new config using `qm config`, and the new volume with `pvesm path` / `pvesm list`.
6. Move the per-VM firewall file from `<OLD_ID>.fw` to `<NEW_ID>.fw`.
7. Only after successful validation, remove the old `.conf` to unregister the old ID.
8. Start the new VM and verify guest networking and **application behavior**, not merely QEMU's running state.

For example, the first move mapped these paths:

```text
/etc/pve/qemu-server/108.conf   -> /etc/pve/qemu-server/207.conf
/etc/pve/firewall/108.fw       -> /etc/pve/firewall/207.fw
/mnt/VMs/images/108/           -> /mnt/VMs/images/207/
vm-108-disk-0.qcow2            -> vm-207-disk-0.qcow2
VMs:108/vm-108-disk-0.qcow2    -> VMs:207/vm-207-disk-0.qcow2
```

**Representative shell operations for the verified simple-disk case** (shown as a historical example, **not** a copy/paste-safe universal script):

```bash
# Example only: source VM 108 was already stopped, snapshots were absent,
# and all old/new paths and relevant Proxmox references were checked.
OLD=108
NEW=207
sudo mv "/mnt/VMs/images/$OLD" "/mnt/VMs/images/$NEW"
sudo mv "/mnt/VMs/images/$NEW/vm-$OLD-disk-0.qcow2" \
        "/mnt/VMs/images/$NEW/vm-$NEW-disk-0.qcow2"
sudo sed "s@VMs:$OLD/vm-$OLD-disk-0.qcow2@VMs:$NEW/vm-$NEW-disk-0.qcow2@" \
    "/etc/pve/qemu-server/$OLD.conf" | \
    sudo tee "/etc/pve/qemu-server/$NEW.conf" >/dev/null
sudo qm config "$NEW"
sudo pvesm path "VMs:$NEW/vm-$NEW-disk-0.qcow2"
sudo mv "/etc/pve/firewall/$OLD.fw" "/etc/pve/firewall/$NEW.fw"
# Remove old registration only after validating the new configuration:
sudo rm "/etc/pve/qemu-server/$OLD.conf"
```

> [!WARNING]
> The example above deliberately **omits the full safety checks used in the actual one-at-a-time migration scripts**. Do not apply it directly to a live VM. These individual operations are not an all-or-nothing transaction. On an error, leave the guest stopped; inspect the actual files and configuration before doing anything else. Renaming only the config file, while leaving stale disk volumes or firewall associations, is not equivalent to this workflow.

### Post-migration validation pattern

```bash
sudo qm config <NEW_ID>
sudo pvesm list VMs --vmid <NEW_ID>
sudo ls -lah /etc/pve/firewall/<NEW_ID>.fw
sudo qm status <NEW_ID>
sudo qm start <NEW_ID>     # only after the stopped-state checks passed
sudo qm status <NEW_ID>
ping -c 3 192.168.1.<NEW_ID>
```

Application-specific checks are documented below. An ICMP response alone is not proof that data, mounts, or services are functioning.

## 5. The Monitoring LXC exception: 107 → 224

Monitoring differed from QEMU guests:

```ini
# /etc/pve/lxc/107.conf before
rootfs: VMs:107/vm-107-disk-0.raw,size=32G
net0: name=veth0,bridge=vmbr0,firewall=1,hwaddr=BC:24:11:DA:BD:39,ip=dhcp,type=veth
unprivileged: 1
features: nesting=1
```

The container had one **32 GiB RAW** root filesystem (about 16 GiB actually used), no snapshots, and no listed external bind mounts. It was gracefully stopped using `pct shutdown`, and its root filesystem was verified not mounted before any renaming. The files renamed were:

```text
/etc/pve/lxc/107.conf       -> /etc/pve/lxc/224.conf
/etc/pve/firewall/107.fw    -> /etc/pve/firewall/224.fw
/mnt/VMs/images/107/        -> /mnt/VMs/images/224/
vm-107-disk-0.raw           -> vm-224-disk-0.raw
VMs:107/vm-107-disk-0.raw   -> VMs:224/vm-224-disk-0.raw
```

The new container config was validated using `pct config 224` and the volume listing using `pvesm list VMs --vmid 224`. After `pct start 224`, Prometheus, Grafana, and the monitoring environment were confirmed working. The guest's MAC address and DHCP-based network identity remained the same.

For future LXC migrations, check **bind mounts and non-root volumes separately**: the absence of `mp0`/`mp1` in this particular container was an important reason this move was straightforward.

## 6. Service-specific checks and exceptions

### Minecraft: preserving names and service ports

The two guests were successfully renumbered and then renamed by the owner:

- `108 → 207`: **Minecraft-2** was renamed **Minecraft-Server-1**; ping succeeded with `0%` loss and TCP port **2025** was open.
- `103 → 245`: **Minecraft-1** was renamed **Minecraft-Server-2**; ping succeeded with `0%` loss.

The checks confirmed connectivity and VM startup. Actual gameplay/world integrity should be validated by joining the servers after maintenance; port reachability alone does not prove this.

### Immich: 109 → 208

Immich's virtual disk was a single 80 GiB QCOW2 file. Its photo library is supplied separately by TrueNAS using **NFSv4.2**:

```text
NFS server: 192.168.1.253
Export:     /mnt/SeagateNAS/Immich
Guest path: /media/immich
```

Before and after the renumbering, the in-guest checks were:

```bash
findmnt -t nfs,nfs4,cifs
docker ps --format 'table {{.Names}}\t{{.Status}}'
```

`immich_server`, `immich_machine_learning`, `immich_postgres`, and `immich_redis` were healthy after the direct VMID migration. During the subsequent TrueNAS reboot they briefly reported `health: starting` immediately after restart, which is normal during Docker health-check initialization; the owner later confirmed that Immich worked correctly.

A `systemd-1` **autofs** line plus the actual **nfs4** mount may both appear under `/media/immich`; that is expected with systemd automount.

### Jellyfin: 105 → 240, future K3s main

Jellyfin's existing Debian VM was retained; it was **not** replaced with a newly deployed Kubernetes VM. Its media resides on TrueNAS via SMB/CIFS:

```text
SMB share:  //192.168.1.253/samba
Guest path: /media/Network
Protocol:   SMB 3.1.1
```

Pre/postflight checks inside Debian:

```bash
findmnt -t nfs,nfs4,cifs
systemctl is-active jellyfin
systemctl status wait-for-truenas-smb.service --no-pager
```

`jellyfin` was `active`, and `wait-for-truenas-smb.service` was **`active (exited)` with `status=0/SUCCESS`**, consistent with a successful one-shot service. After the TrueNAS shutdown/restart, the SMB mount and Jellyfin service returned; playback was confirmed working.

The **future** K3s architecture remains:

```text
Jellyfin resource pool
├── 240  Jellyfin      (current Debian VM; future K3s main/server)
└── 241  Jellyfin worker (proposed new VM; not created yet)

TrueNAS (253) -> shared media storage for Jellyfin
```

One K3s server plus one worker is useful for learning but is **not** a highly available control plane. **No K3s installation or migration of the Jellyfin application into Kubernetes happened in this VMID project.**

### Alma-MGMT: 100 → 252

The Ansible/Terraform management VM retained its disk, MAC address, and SSH/network identity. After boot, the owner verified:

```text
Ansible Core 2.21.3
Terraform v1.17.1 (linux_amd64)
Python 3.12.15
```

The owner subsequently reported Terraform working. That is an operational confirmation, but a future change should still use `terraform plan` and review any VMID-specific desired state or imported resources before applying changes.

### Technitium DNS: 104 → 239

Technitium was briefly unavailable during its guest shutdown. The same IP `192.168.1.239`, original VirtIO MAC, zones, and filtering configuration were preserved. After startup, these checks passed:

```bash
dig @192.168.1.239 google.com
dig @192.168.1.239 pve.home.arpa
dig +tcp @192.168.1.239 google.com
```

The public A-record lookup succeeded over UDP **and TCP**. The local authoritative `pve.home.arpa` query returned `192.168.1.242`, a `NOERROR` response and the `aa` authoritative-answer flag. Proxmox was reachable directly at `https://192.168.1.242:8006` without depending on DNS while the service was offline.

### Ubuntu Gateway: 102 → 254 and the stale `unused0` reference

The Gateway differed from the simpler guests because its original configuration had **two disk references but only one physical file**:

```ini
scsi0: VMs:102/vm-102-disk-0.qcow2,size=40G
unused0: VMs:102/vm-102-disk-0.raw
```

A read-only file check confirmed `vm-102-disk-0.raw` **did not exist** under `/mnt/VMs/images/102`. Accordingly, the migration kept and renamed the real QCOW2 boot disk and **removed only that stale `unused0` line** when generating the new configuration. No real RAW disk was deleted.

Before and after the migration, Nginx passed:

```bash
sudo nginx -t
systemctl is-active nginx
sudo ss -tlnp | grep -E ':(80|443)\b'
```

Nginx was active with ports 80 and 443 listening over IPv4 and IPv6. Existing Nginx configuration and TLS files were retained inside the guest. The reverse-proxy endpoints associated with this gateway include `jf.zaman-labs.dev`, `immich.zaman-labs.dev`, and `files.zaman-labs.dev`; their external availability was not individually captured in the terminal transcript.

## 7. Final TrueNAS cutover: 101 → 253

TrueNAS was migrated **last**, because the physical drives and several dependent services relied on it. Its configuration included:

```ini
hostpci0: 0000:82:00.0,rombar=0
scsi0: VMs:101/vm-101-disk-0.qcow2,iothread=1,size=32G
startup: order=1
```

The LSI/HBA controller and physical Seagate drives are **PCI passed through** to the TrueNAS guest; only its **32 GiB virtual boot disk** lived on `/mnt/VMs`. Renumbering the boot disk did **not** mean recreating or reformatting the underlying RAIDZ3 pool.

### Shutdown/dependency order

1. Inside TrueNAS, `sudo zpool status -x` returned `all pools are healthy`.
2. On Proxmox, Immich (`208`) and Jellyfin (`240`) were gracefully stopped and verified `status: stopped`.
3. `TrueNAS-PVE-BAK` (the TrueNAS-hosted NFS datastore) was temporarily disabled:

   ```bash
   sudo pvesm set TrueNAS-PVE-BAK --disable 1
   ```

4. TrueNAS (`101`) was gracefully shut down and verified stopped. Its old and new VMIDs were **never started simultaneously**.
5. The same directory/disk/config/firewall rename procedure was performed, with an explicit guard for `hostpci0: 0000:82:00.0,rombar=0` and the `startup: order=1` property.
6. The resulting VMID `253` configuration was inspected **before boot**. Its disk pointed to `VMs:253/vm-253-disk-0.qcow2` while the original LSI controller, VM UUID, MAC address, and startup configuration remained intact.
7. TrueNAS started successfully, and ZFS was checked before restarting dependent applications.

### ZFS verification after startup

```bash
sudo zpool status -v
sudo zfs list
```

Observed results:

| Check | Observed result |
|---|---|
| `SeagateNAS` | `ONLINE` |
| RAID layout | `raidz3-0`; **8 / 8 disks ONLINE** |
| Read / write / checksum errors | `0 / 0 / 0` |
| ZFS data errors | `No known data errors` |
| `boot-pool` | `ONLINE`; zero errors |
| `SeagateNAS` USED | approximately **2.42 TiB** |
| `SeagateNAS` AVAIL | approximately **1.59 TiB** |
| Expected datasets | `samba`, `Immich`, `Proxmox-Backups`, `File_Browser`, etc. present |

**Maintenance follow-up:** `SeagateNAS` showed its previous scrub was **canceled on May 18, 2026**. That did not indicate an active failure or any known data errors, but a completed routine scrub should be scheduled separately. The `boot-pool` scrub on **October 31, 2026** completed with **0 bytes repaired / 0 errors**.

### Restart/dependency order

After TrueNAS storage came online, Proxmox NFS backup storage was re-enabled:

```bash
sudo pvesm set TrueNAS-PVE-BAK --disable 0
sudo pvesm status
```

The owner confirmed the NFS backup storage was **active**. Then Immich (`208`) and Jellyfin (`240`) restarted. Immich's NFS mount, Docker services, Jellyfin's CIFS mount, Jellyfin service, and the custom SMB wait unit were checked. The owner confirmed **both applications worked** after the cutover.

## 8. Resource pools and Proxmox Pool View

Once the renumbering was complete, guests were organized into the following **intended operational groupings**. These are the pool assignments used in the organization plan; the conversation did not include an exported `pveum pool list` of all live memberships. Verify against the host if reviewing the exact current ACL/pool configuration.

| Pool ID | Included existing guests | Purpose |
|---|---|---|
| `Infrastructure` | `239` Technitium-DNS; `252` Management; `254` Gateway | DNS, control, ingress |
| `Storage` | `253` TrueNAS | NAS/storage plane |
| `Applications` | `208` Immich | Hosted application |
| `Monitoring` | `224` Monitoring LXC; `226` Dashboard | Metrics, Grafana, Homepage, Uptime Kuma |
| **`Jellyfin`** | `240` Jellyfin | Existing Jellyfin, future K3s cluster; `241` later |
| `Minecraft` | `207` Minecraft-Server-1; `245` Minecraft-Server-2 | Game services |
| `AI` | `246` Hermes-Agent | Agent and automation |

Create pools (if they do not already exist) using the Proxmox UI **Datacenter → Permissions → Pools**, or with:

```bash
sudo pveum pool add Infrastructure
sudo pveum pool add Storage
sudo pveum pool add Applications
sudo pveum pool add Monitoring
sudo pveum pool add Jellyfin
sudo pveum pool add Minecraft
sudo pveum pool add AI
```

Assign guests (these operations affect **pool membership**, not guest storage or running state):

```bash
sudo pveum pool modify Infrastructure --vms 239,252,254
sudo pveum pool modify Storage --vms 253
sudo pveum pool modify Applications --vms 208
sudo pveum pool modify Monitoring --vms 224,226
sudo pveum pool modify Jellyfin --vms 240
sudo pveum pool modify Minecraft --vms 207,245
sudo pveum pool modify AI --vms 246
```

For validation:

```bash
sudo pveum pool list
sudo pveum pool list --poolid Jellyfin
sudo pveum pool list --poolid Infrastructure
```

Resource pools can also be used for delegated permissions, so **review existing pool ACLs before moving a guest between pools**. One guest can belong to one pool at a time. Do not add the future `241` to Jellyfin until that worker VM exists and its proposed IP has been verified free.

### Pool View versus Server View

In the Proxmox web UI, select **Pool View** from the resource-tree dropdown to display groups of guests. In the **Tree Settings** dialog of the installed UI, the available controls were **Sort Key**, **Group Templates**, **Group Guest Types**, and **Nest Pools**. There was **no option to show the physical node alongside pools**.

This is why the physical **`pve` node is not visible in the Pool View tree** even though it continues running normally. The node is not a guest and cannot be added to the `Infrastructure` pool. Switch to **Server View** for node-level settings, storage, and the host shell. `Nest Pools` is not a setting for displaying physical hosts.

## 9. Automation, backup-job, and reference cleanup

Renumbering Proxmox does **not** automatically update external systems. Checks included:

- **Terraform** definitions and state: most VMs had been created with Terraform. Avoid blindly applying old VMID references; inspect `terraform plan` and reconcile provider-managed resource IDs if needed. The owner reported Terraform operational after the changes, but specific state-import/move commands were not captured in this record.
- **Ansible** inventory, connection targets, and custom automation: IPs did not change, so address-based connections generally continued working. Any scripts keyed to old guest IDs still require review.
- **Backups**: archives keep historical VMID names; update scheduled jobs, selection lists, retention policies, and restore expectations wherever they name guests explicitly.
- **ACLs, pool assignments, monitoring, scripts, HA and replication**: inspect for old IDs. The TrueNAS preflight found no match for `101` in the checked Proxmox jobs, replication, and HA configuration files.
- **Per-guest firewall rules**: each checked guest had a VMID-specific `.fw` file. These were transferred to the new IDs during renumbering.

Quick read-only current-state checks:

```bash
sudo qm list
sudo pct list
sudo pvesm status
sudo pveum pool list
sudo pveum pool list --poolid Jellyfin
```

Review any older documentation and backups with care: references such as VMID `100` for Management, `101` for TrueNAS, or `105` for Jellyfin can be **historically correct** but are **not current guest IDs after November 6, 2026**.

## 10. Risks, recovery approach, and lessons learned

| Risk | How it was handled |
|---|---|
| Wrong disk renamed | Verified each volume with `qm config`/`pct config`, `pvesm list`, and on-disk listing before the change |
| Destination ID collision | Verified new guest config, LXC config, disk directory, and firewall path were absent |
| Active writes during rename | Graceful guest shutdown and stopped-status verification before editing paths |
| VM-specific firewall lost | Migrated matching `/etc/pve/firewall/<OLD_ID>.fw` to the new ID |
| Incomplete migration | Stopped on errors rather than repeating a partially completed set of `mv`/config operations |
| Terraform re-creates a guest | Paused applies during renumbering; reviewed automation dependencies afterward |
| Immich/Jellyfin media unavailable | Verified guest-mounted TrueNAS NFS/SMB paths before and after VMID moves |
| Gateway leftover RAW disk | Checked the `unused0` file was missing and dropped only the stale config entry |
| DNS downtime | Used direct host IP access; validated Technitium's local and public UDP/TCP answers after startup |
| Physical NAS data damaged | Gracefully stopped dependent services and TrueNAS; preserved LSI passthrough; checked ZFS pool/datasets before restart |
| TrueNAS-hosted NFS backup availability | Temporarily disabled and then restored the Proxmox NFS storage definition |
| Host vanished in Pool View | Confirmed it was a UI view difference; switched to Server View for node administration |

**If a manual rename fails:** do **not** start an uncertain or partially configured VM, and do **not** run the same migration script again. Determine which of the old/new disk paths, configuration files, and firewall files exist; reconcile them while the guest is stopped. If recovery by manual reconciliation is unsafe, consult the pre-existing backup and restore method, taking into account that older snapshots may not contain the latest guest data. For a passed-through storage controller, never let two TrueNAS instances attach to that controller at once.

## 11. Outcome and next steps

- **11/11 guests successfully renumbered**; all now use the last octet of their IPv4 address as the Proxmox VMID/CTID.
- **No guest OS reinstallations, disk clones, new backups, or backup restores** occurred as part of the migration.
- The **TrueNAS RAIDZ3 pool remained ONLINE**, with eight drives and no reported data errors. Jellyfin and Immich were verified working afterward.
- **Terraform and Proxmox backup storage** were reported operational by the owner.
- Logical resource pool grouping was established as the organizational direction, with the Jellyfin group specifically called **`Jellyfin`** rather than `Kubernetes`.
- **Kubernetes remains future work.** The existing Jellyfin VM (`240`) is the planned K3s **main/server**; the proposed worker (`241`) will be created separately.
- **Follow-up maintenance:** validate actual pool membership/ACLs with `pveum`, review legacy VMID references in automation, and schedule a complete scrub for the TrueNAS data pool.

## References

- [Proxmox VE resource pools and permissions](https://pve.proxmox.com/pve-docs/chapter-pveum.html)
- [Proxmox `pveum` command syntax (upstream docs)](https://github.com/proxmox/pve-docs/blob/master/generated/pveum.1-synopsis.adoc)
- [Proxmox storage management](https://pve.proxmox.com/pve-docs/chapter-pvesm.html)
- [Proxmox VM configuration (`qm`)](https://pve.proxmox.com/pve-docs/qm.1.html)
- [Proxmox container management (`pct`)](https://pve.proxmox.com/pve-docs/pct.1.html)
- Related repo docs: [TrueNAS RAIDZ3](../storage/truenas-hba-raidz3-smb.md), [Proxmox backups](proxmox-backups-to-truenas-nfs.md), [Jellyfin](../media/jellyfin-debian-vm.md), [Immich](../applications/immich/immich-truenas-nginx-remote-access.md), and [Terraform](../automation/terraform/README.md).
