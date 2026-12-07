# Jellyfin K3s + Longhorn 3-Node High Availability

> [!IMPORTANT]
> This is the **final known-good build** for the Zaman Labs Jellyfin HA deployment as validated in November 2026. It documents the complete production path from native Jellyfin through a three-server K3s/etcd cluster, Longhorn replication, Nginx failover, and tested recovery procedures.
>
> The deployment order in this document matters. Build the **three-server K3s/etcd cluster first**, verify quorum, and only then install Longhorn and migrate Jellyfin.

> [!NOTE]
> December 7, 2026 security baseline (HSH-P2-009): I hardened the existing three-server cluster with root-only kubeconfigs and AES-CBC Secrets encryption. For a new cluster, the installation examples below now enable encryption on every server from the outset; use `sudo k3s kubectl` for authorized administration. These are updated rebuild examples, not a claim that I reinstalled the live cluster. For the successful in-place migration, see my [K3s hardening record](../security/k3s-credentials-and-secrets-hardening.md).

> [!CAUTION]
> This is **active-passive Jellyfin HA**, not active-active Jellyfin. Exactly one Jellyfin pod runs at a time. Do not scale the Deployment above `1` replica.

> [!NOTE]
> The setup is automatic, but a hard VM failure is not instantaneous. In the final validation:
>
> - controlled `.240 -> .243` and `.243 -> .240` transfers were about **27 seconds**;
> - a tested hard `.243 -> .240` failover recovered automatically in **8 minutes 4 seconds** (`23:48:02` first HTTP 502 to `23:56:06` first HTTP 302).
>
> The long hard-failure window is caused primarily by safe Kubernetes/Longhorn cleanup of the dead node's `ReadWriteOncePod` ownership. Do not mistake the several-minute `Terminating`/`Pending` phase for a broken cluster if the surviving control-plane nodes remain healthy.

---

## 1. Final Architecture

```text
Public URL
============================================================
jf.zaman-labs.dev

                         Nginx gateway
                        192.168.1.254
                              |
              +---------------+---------------+
              |                               |
       primary backend                  backup backend
     192.168.1.240:8096              192.168.1.243:8096
              |                               |
              v                               v
    +-------------------+           +-------------------+
    |  jellyfin-main    |           | jellyfin-failover |
    |  192.168.1.240    |           | 192.168.1.243     |
    |                   |           |                   |
    | K3s server        |           | K3s server        |
    | control-plane     |           | control-plane     |
    | etcd              |           | etcd              |
    | Jellyfin primary  |           | Jellyfin failover |
    | Longhorn replica  |           | Longhorn replica  |
    +---------+---------+           +---------+---------+
              \                               /
               \                             /
                \                           /
                 +-------------------------+
                 | jellyfin-k3s-control-   |
                 | plane                   |
                 | 192.168.1.244           |
                 |                         |
                 | K3s server              |
                 | control-plane           |
                 | etcd                    |
                 | NO Jellyfin             |
                 | NO Longhorn storage     |
                 +-------------------------+

K3s embedded-etcd quorum
============================================================
3 servers total
2 votes required
Any 1 K3s server may fail and the control plane remains usable.

Shared media
============================================================
TrueNAS:   192.168.1.253
SMB:       //192.168.1.253/samba
Host path: /media/Network
Mounted on .240 and .243

Persistent Jellyfin state
============================================================
/etc/jellyfin       -> Longhorn PVC
/var/lib/jellyfin   -> Longhorn PVC
/var/log/jellyfin   -> Longhorn PVC

Ephemeral Jellyfin state
============================================================
/var/cache/jellyfin -> Kubernetes emptyDir

Container-owned path
============================================================
/usr/share/jellyfin/web -> supplied by jellyfin/jellyfin:12.4
```

### 1.1 Node naming used by this guide

| IP | VMID | Linux / VM role | K3s node name | Jellyfin | Longhorn storage |
|---|---:|---|---|---|---|
| `192.168.1.240` | `240` | Existing main Jellyfin VM | `jellyfin-main` | Preferred primary | Yes |
| `192.168.1.243` | `243` | `jellyfin-k3s-failover` | `jellyfin-failover` | Failover | Yes |
| `192.168.1.244` | `244` | `jellyfin-k3s-control-plane` | `jellyfin-k3s-control-plane` | Never | No |
| `192.168.1.253` | `253` | TrueNAS | N/A | Media source | N/A |
| `192.168.1.254` | `254` | Nginx gateway | N/A | Reverse proxy | N/A |

### 1.2 Software versions validated

```text
Debian:    13 (trixie)
K3s:       v1.36.6+k3s1
Longhorn:  v1.13.0
Jellyfin:  12.4
```

---

## 2. Non-Negotiable Build Order

Use this order exactly:

```text
1. Audit and back up native Jellyfin on .240.
2. Make sure .240 has enough local disk for Longhorn.
3. Build .243 and .244.
4. Make /media/Network reliable on .243.
5. Configure host prerequisites and Proxmox firewall rules.
6. Install .243 as K3s server #1 with --cluster-init.
7. Join .244 directly as K3s server #2.
8. Join .240 directly as K3s server #3.
9. Verify all 3 are Ready control-plane,etcd.
10. Verify .244 is tainted control-plane-only.
11. Take an etcd snapshot and test quorum.
12. Install Longhorn only now.
13. Keep Longhorn storage on .240 + .243 only.
14. Apply the Longhorn dead-node Deployment pod policy.
15. Create the 2-replica Retain StorageClass and Jellyfin PVC.
16. Pre-pull images on .240 + .243.
17. Stop native Jellyfin.
18. Migrate the existing Jellyfin state once.
19. Verify the copied state.
20. Deploy the final Jellyfin Deployment.
21. Configure every Nginx Jellyfin proxy_pass to use the HA upstream.
22. Validate controlled transfers.
23. Validate hard failover in both directions.
```

Do **not** install Longhorn while the K3s topology is still being changed.

---

## 3. Audit the Existing Native Jellyfin VM

Run on `.240` before changing anything.

The validated source installation used:

```text
Jellyfin server: 12.4+deb13
Jellyfin web:    12.4+deb13
HTTP listener:   0.0.0.0:8096
Jellyfin UID:    1000
Jellyfin GID:    1000
```

Confirm:

```bash
id jellyfin
```

Expected core identity:

```text
uid=1000(jellyfin) gid=1000(jellyfin)
```

Check packages:

```bash
dpkg-query -W jellyfin-server jellyfin-web
```

Check listener:

```bash
sudo ss -lntp | grep ':8096'
```

Check source directory sizes:

```bash
sudo du -sh /etc/jellyfin /var/lib/jellyfin /var/log/jellyfin /var/cache/jellyfin
```

The audited installation was approximately:

```text
/etc/jellyfin       44K
/var/lib/jellyfin   5.9G
/var/cache/jellyfin 843M
```

The existing server uses these important paths:

```text
Config: /etc/jellyfin
Data:   /var/lib/jellyfin
Logs:   /var/log/jellyfin
Cache:  /var/cache/jellyfin
Media:  /media/Network
```

Check the media mount:

```bash
findmnt -t cifs /media/Network
```

The media source is:

```text
//192.168.1.253/samba
```

---

## 4. Back Up Native Jellyfin Before Migration

Run on `.240`.

Create the backup tree:

```bash
mkdir -p ~/jf-backup/etc-jellyfin
mkdir -p ~/jf-backup/var-lib-jellyfin
mkdir -p ~/jf-backup/var-log-jellyfin
mkdir -p ~/jf-backup/var-cache-jellyfin
```

Stop Jellyfin so SQLite-backed state is consistent while copying:

```bash
sudo systemctl stop jellyfin
sudo systemctl is-active jellyfin
```

Expected:

```text
inactive
```

Copy the persistent state:

```bash
sudo rsync -aHAX --numeric-ids --info=progress2 \
  /etc/jellyfin/ \
  ~/jf-backup/etc-jellyfin/
```

```bash
sudo rsync -aHAX --numeric-ids --info=progress2 \
  /var/lib/jellyfin/ \
  ~/jf-backup/var-lib-jellyfin/
```

```bash
sudo rsync -aHAX --numeric-ids --info=progress2 \
  /var/log/jellyfin/ \
  ~/jf-backup/var-log-jellyfin/
```

Cache is optional for recovery, but can also be copied once:

```bash
sudo rsync -aHAX --numeric-ids --info=progress2 \
  /var/cache/jellyfin/ \
  ~/jf-backup/var-cache-jellyfin/
```

Save the service configuration:

```bash
sudo cp -a /etc/default/jellyfin ~/jf-backup/
sudo cp -a /etc/systemd/system/jellyfin.service.d ~/jf-backup/
```

Verify sizes:

```bash
sudo du -sh ~/jf-backup/*
```

Bring native Jellyfin back online while the cluster is built:

```bash
sudo systemctl start jellyfin
```

Do not uninstall the native Jellyfin packages. They remain the rollback path.

---

## 5. Ensure `.240` Has Enough Disk for Longhorn

Longhorn stores its replica data under:

```text
/var/lib/longhorn
```

The validated `.240` VM was expanded from roughly `40 GiB` to `80 GiB` before Longhorn was installed.

If `.240` already has ample free space, skip this section.

### 5.1 Inspect the existing layout

```bash
lsblk -f
df -Th /
cat /proc/swaps
grep -nE '\bswap\b' /etc/fstab
```

The original layout was approximately:

```text
/dev/sda       80G after Proxmox resize
├─/dev/sda1   37.9G  ext4  /
├─/dev/sda2      1K  extended
└─/dev/sda5    2.1G  swap
```

The obsolete `sda2`/`sda5` layout physically blocked `sda1` from growing.

> [!CAUTION]
> Only follow the deletion sequence below if the machine has this same layout and `sda5` is the obsolete swap partition. Never delete `sda1`.

Back up the partition table:

```bash
sudo sfdisk -d /dev/sda | sudo tee ~/sda-partition-table-backup.txt
```

If an obsolete swap entry exists in `/etc/fstab`, comment it out.

Open fdisk:

```bash
sudo fdisk /dev/sda
```

Inside `fdisk`:

```text
p

d
5

d
2

p

w
```

Confirm `sda1` still begins at sector `2048` before writing.

Reboot:

```bash
sudo reboot
```

Then extend partition 1:

```bash
sudo apt update
sudo apt install -y cloud-guest-utils
sudo growpart /dev/sda 1
sudo resize2fs /dev/sda1
```

Verify:

```bash
lsblk
df -h /
swapon --show
```

---

## 6. Prepare `.243` and `.244`

### 6.1 `.243` failover VM

Validated role:

```text
IP:       192.168.1.243
Hostname: jellyfin-k3s-failover
OS:       Debian 13
Suggested resources: 4 vCPU, 8 GiB RAM, 64 GiB+ disk
```

Set the hostname if needed:

```bash
sudo hostnamectl set-hostname jellyfin-k3s-failover
```

### 6.2 `.244` dedicated quorum VM

Validated role:

```text
VMID:     244
IP:       192.168.1.244
VM name:  jellyfin-k3s-control-plane
Hostname: jellyfin-k3s-control-plane
OS:       Debian 13
Suggested resources: 2 vCPU, 4 GiB RAM, 32 GiB SSD-backed disk
```

Set the hostname:

```bash
sudo hostnamectl set-hostname jellyfin-k3s-control-plane
```

Check both VMs:

```bash
hostnamectl
ip -br addr
```

Test connectivity to the existing nodes:

```bash
ping -c 3 192.168.1.240
ping -c 3 192.168.1.243
ping -c 3 192.168.1.244
ping -c 3 192.168.1.253
```

---

## 7. Make the TrueNAS SMB Mount Reliable on `.243`

The Jellyfin library already references `/media/Network`, so `.243` must expose the exact same host path.

Install CIFS support:

```bash
sudo apt update
sudo apt install -y cifs-utils
sudo mkdir -p /media/Network
sudo mkdir -p /etc/samba
```

Create the credentials file:

```bash
sudo vim /etc/samba/credentials-jellyfin
```

Use the same TrueNAS SMB credentials as `.240`.

Do not commit the credentials file to Git.

Secure it:

```bash
sudo chown root:root /etc/samba/credentials-jellyfin
sudo chmod 600 /etc/samba/credentials-jellyfin
```

Add the working mount entry to `/etc/fstab`:

```fstab
//192.168.1.253/samba /media/Network cifs credentials=/etc/samba/credentials-jellyfin,uid=1000,gid=1000,file_mode=0664,dir_mode=0775,vers=3.1.1,nodfs,nofail,_netdev 0 0
```

Reload and test:

```bash
sudo systemctl daemon-reload
sudo mount /media/Network
findmnt -t cifs /media/Network
mountpoint /media/Network
ls -lah /media/Network | head
```

### 7.1 Fix the boot-time SMB race on `.243`

`/etc/fstab` alone was not reliable at boot because networking/SMB could become available after the initial mount attempt.

Create a retrying systemd service:

```bash
sudo tee /etc/systemd/system/jellyfin-media-mount.service >/dev/null <<'EOF_SYSTEMD'
[Unit]
Description=Ensure Jellyfin SMB media share is mounted
Wants=network-online.target
After=network-online.target
ConditionPathIsDirectory=/media/Network

[Service]
Type=oneshot
ExecStart=/bin/sh -c 'until /usr/bin/mountpoint -q /media/Network || /usr/bin/mount /media/Network; do echo "SMB mount not ready; retrying in 5 seconds..."; sleep 5; done'
RemainAfterExit=yes
TimeoutStartSec=0

[Install]
WantedBy=multi-user.target
EOF_SYSTEMD
```

Enable it:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now jellyfin-media-mount.service
```

Verify:

```bash
systemctl is-enabled jellyfin-media-mount.service
systemctl status jellyfin-media-mount.service --no-pager
findmnt -t cifs /media/Network
```

A successful service normally shows:

```text
Active: active (exited)
```

The final setup was reboot-tested successfully. After any future `.243` reboot, verify:

```bash
findmnt -t cifs /media/Network
```

---

## 8. Prepare All Three Nodes for K3s

Run the following on `.240`, `.243`, and `.244`:

```bash
sudo apt update
sudo apt install -y curl ca-certificates jq netcat-openbsd
```

Check swap:

```bash
swapon --show
```

If swap is enabled:

```bash
sudo swapoff -a
```

Remove or comment its persistent `/etc/fstab` entry.

Load bridge filtering:

```bash
sudo modprobe br_netfilter
echo br_netfilter | sudo tee /etc/modules-load.d/kubernetes.conf
```

Create K3s networking sysctls:

```bash
sudo tee /etc/sysctl.d/99-kubernetes.conf >/dev/null <<'EOF_SYSCTL'
net.ipv4.ip_forward = 1
net.bridge.bridge-nf-call-iptables = 1
net.bridge.bridge-nf-call-ip6tables = 1
EOF_SYSCTL
```

Apply:

```bash
sudo sysctl --system
```

Verify:

```bash
sysctl net.ipv4.ip_forward
```

Expected:

```text
net.ipv4.ip_forward = 1
```

---

## 9. Install Longhorn Host Prerequisites on `.240` and `.243`

Do this only on the two Longhorn storage/Jellyfin nodes:

```text
192.168.1.240
192.168.1.243
```

Run on both:

```bash
sudo apt update
sudo apt install -y \
  open-iscsi \
  nfs-common \
  cryptsetup \
  dmsetup \
  jq
```

Enable iSCSI:

```bash
sudo modprobe iscsi_tcp
echo iscsi_tcp | sudo tee /etc/modules-load.d/iscsi_tcp.conf
sudo systemctl enable --now iscsid
```

Verify:

```bash
systemctl is-active iscsid
```

Expected:

```text
active
```

`.244` is intentionally not a Longhorn storage node.

---

## 10. Configure the Proxmox Firewall

K3s embedded-etcd servers need private communication among `.240`, `.243`, and `.244`.

Allow these between the three K3s servers:

```text
TCP 2379   etcd client traffic
TCP 2380   etcd peer traffic
TCP 6443   K3s / Kubernetes API
UDP 8472   Flannel VXLAN
TCP 10250  kubelet API / metrics
```

Nginx also needs:

```text
192.168.1.254 -> 192.168.1.240:8096/TCP
192.168.1.254 -> 192.168.1.243:8096/TCP
```

Do not expose etcd or VXLAN ports to the Internet.

### 10.1 PVE-shell method

The validated Proxmox node is named `pve`.

From the Proxmox host shell:

```bash
PVE_NODE=pve
```

Define a helper that creates enabled rules immediately:

```bash
add_k3s_peer_rules() {
  VMID="$1"
  shift

  for SRC in "$@"; do
    for PORT in 2379 2380 6443 10250; do
      pvesh create /nodes/${PVE_NODE}/qemu/${VMID}/firewall/rules \
        --enable 1 \
        --action ACCEPT \
        --type in \
        --proto tcp \
        --source "$SRC" \
        --dport "$PORT"
    done

    pvesh create /nodes/${PVE_NODE}/qemu/${VMID}/firewall/rules \
      --enable 1 \
      --action ACCEPT \
      --type in \
      --proto udp \
      --source "$SRC" \
      --dport 8472
  done
}
```

Add the K3s triangle:

```bash
add_k3s_peer_rules 240 192.168.1.243 192.168.1.244
add_k3s_peer_rules 243 192.168.1.240 192.168.1.244
add_k3s_peer_rules 244 192.168.1.240 192.168.1.243
```

Allow Nginx to both Jellyfin backends:

```bash
pvesh create /nodes/${PVE_NODE}/qemu/240/firewall/rules \
  --enable 1 \
  --action ACCEPT \
  --type in \
  --proto tcp \
  --source 192.168.1.254 \
  --dport 8096
```

```bash
pvesh create /nodes/${PVE_NODE}/qemu/243/firewall/rules \
  --enable 1 \
  --action ACCEPT \
  --type in \
  --proto tcp \
  --source 192.168.1.254 \
  --dport 8096
```

Verify rules:

```bash
pvesh get /nodes/${PVE_NODE}/qemu/240/firewall/rules
pvesh get /nodes/${PVE_NODE}/qemu/243/firewall/rules
pvesh get /nodes/${PVE_NODE}/qemu/244/firewall/rules
```

The `enable` column for the new rules must be `1`.

> [!NOTE]
> If a broad existing LAN allow rule such as `+dc/lan` exists, the specific K3s rules may be redundant for LAN reachability, but the explicit rules document the intended K3s/etcd policy. Do not remove a broad existing rule without understanding what other services depend on it.

---

## 11. Build the 3-Server K3s Embedded-etcd Cluster

**Do not install Longhorn before this entire section passes.**

### 11.1 Install `.243` as server #1

Run on `.243`:

```bash
curl -sfL https://get.k3s.io | sudo env \
  INSTALL_K3S_VERSION='v1.36.6+k3s1' \
  sh -s - server \
    --cluster-init \
    --node-name jellyfin-failover \
    --node-ip 192.168.1.243 \
    --advertise-address 192.168.1.243 \
    --write-kubeconfig-mode 0600 \
    --secrets-encryption \
    --secrets-encryption-provider aescbc \
    --disable traefik \
    --disable servicelb
```

Verify:

```bash
sudo systemctl status k3s --no-pager
sudo k3s kubectl get nodes -o wide
```

Expected role:

```text
jellyfin-failover   Ready   control-plane,etcd
```

### 11.2 Obtain the server token

On `.243`:

```bash
sudo cat /var/lib/rancher/k3s/server/token
```

Keep this token private.

### 11.3 Join `.244` directly as server #2

On `.244`, read the token without echoing it:

```bash
printf "Paste K3s server token: "
read -s K3S_TOKEN
printf "\n"
```

Install:

```bash
curl -sfL https://get.k3s.io | sudo env \
  INSTALL_K3S_VERSION='v1.36.6+k3s1' \
  K3S_TOKEN="$K3S_TOKEN" \
  sh -s - server \
    --server https://192.168.1.243:6443 \
    --node-name jellyfin-k3s-control-plane \
    --node-ip 192.168.1.244 \
    --advertise-address 192.168.1.244 \
    --write-kubeconfig-mode 0600 \
    --secrets-encryption \
    --secrets-encryption-provider aescbc \
    --disable traefik \
    --disable servicelb \
    --node-taint 'dedicated=control-plane:NoSchedule'
```

Clear the shell variable:

```bash
unset K3S_TOKEN
```

Verify on `.243`:

```bash
sudo k3s kubectl get nodes -o wide
```

You should now see `.243` and `.244` as `control-plane,etcd`.

### 11.4 Join `.240` directly as server #3

Install `.240` directly as K3s server #3.

On `.240`:

```bash
printf "Paste K3s server token: "
read -s K3S_TOKEN
printf "\n"
```

Install:

```bash
curl -sfL https://get.k3s.io | sudo env \
  INSTALL_K3S_VERSION='v1.36.6+k3s1' \
  K3S_TOKEN="$K3S_TOKEN" \
  sh -s - server \
    --server https://192.168.1.243:6443 \
    --node-name jellyfin-main \
    --node-ip 192.168.1.240 \
    --advertise-address 192.168.1.240 \
    --write-kubeconfig-mode 0600 \
    --secrets-encryption \
    --secrets-encryption-provider aescbc \
    --disable traefik \
    --disable servicelb
```

Clear the token:

```bash
unset K3S_TOKEN
```

### 11.5 Mandatory quorum checkpoint

From any K3s server:

```bash
sudo k3s kubectl get nodes -o wide
```

Do not continue until the output is equivalent to:

```text
NAME                         STATUS   ROLES                INTERNAL-IP
jellyfin-main                Ready    control-plane,etcd   192.168.1.240
jellyfin-failover            Ready    control-plane,etcd   192.168.1.243
jellyfin-k3s-control-plane   Ready    control-plane,etcd   192.168.1.244
```

Modern K3s may omit the deprecated `master` role label. `control-plane,etcd` is correct.

For the hardened rebuild baseline, verify on **each of VM 243, VM 244 and VM 240** before installing Longhorn:

```bash
sudo stat -c '%a %U:%G %n' /etc/rancher/k3s/k3s.yaml
sudo k3s secrets-encrypt status
```

Require root-owned mode `0600`, encryption enabled with the AES-CBC provider and consistent server hashes. A freshly encrypted cluster need not report `reencrypt_finished` until a key rotation has been performed. Do not repeat the in-place enable procedure on an already encrypted cluster.

---

## 12. Label the Jellyfin Nodes and Protect `.244`

Label `.240` as the preferred Jellyfin node:

```bash
sudo k3s kubectl label node jellyfin-main \
  jellyfin-capable=true \
  jellyfin-role=primary \
  --overwrite
```

Label `.243` as the failover Jellyfin node:

```bash
sudo k3s kubectl label node jellyfin-failover \
  jellyfin-capable=true \
  jellyfin-role=failover \
  --overwrite
```

Optionally label `.244` descriptively:

```bash
sudo k3s kubectl label node jellyfin-k3s-control-plane \
  jellyfin-role=control-plane-only \
  --overwrite
```

Never add `jellyfin-capable=true` to `.244`.

Verify the `.244` taint created during installation:

```bash
sudo k3s kubectl describe node jellyfin-k3s-control-plane | grep -A2 '^Taints:'
```

Expected:

```text
dedicated=control-plane:NoSchedule
```

Verify labels:

```bash
sudo k3s kubectl get nodes --show-labels
```

---

## 13. Snapshot and Test etcd Before Installing Storage

Take a snapshot from `.243`:

```bash
sudo k3s etcd-snapshot save --name pre-longhorn-clean-ha
sudo k3s etcd-snapshot ls
```

### 13.1 Quick quorum sanity test

Before Longhorn exists, stop K3s temporarily on `.244`:

```bash
sudo systemctl stop k3s
```

From `.243` or `.240`:

```bash
sudo k3s kubectl get nodes
```

The API must remain usable because `.240 + .243` still provide `2/3` etcd quorum.

Bring `.244` back:

```bash
sudo systemctl start k3s
```

Wait until all three are `Ready` again.

Only then continue.

---

## 14. Install Longhorn on the Finalized Cluster

Install Longhorn once from any K3s server, for example `.243`:

```bash
sudo k3s kubectl apply -f \
  https://raw.githubusercontent.com/longhorn/longhorn/v1.13.0/deploy/longhorn.yaml
```

Watch startup:

```bash
sudo k3s kubectl -n longhorn-system get pods -o wide -w
```

Wait until the Longhorn pods settle into `Running` state.

The validated deployment had Longhorn components on `.240` and `.243`, not `.244`.

Check:

```bash
sudo k3s kubectl -n longhorn-system get pods -o wide
```

There should be no Longhorn instance-manager or engine-image workload on `.244`.

### 14.1 Keep `.244` out of Longhorn storage

Check whether Longhorn created a node CR:

```bash
sudo k3s kubectl -n longhorn-system get node.longhorn.io jellyfin-k3s-control-plane
```

If it does not exist, leave it alone.

If it exists, explicitly disable scheduling:

```bash
sudo k3s kubectl -n longhorn-system patch \
  node.longhorn.io jellyfin-k3s-control-plane \
  --type=merge \
  -p '{"spec":{"allowScheduling":false}}'
```

Verify if applicable:

```bash
sudo k3s kubectl -n longhorn-system get \
  node.longhorn.io jellyfin-k3s-control-plane \
  -o jsonpath='{.spec.allowScheduling}{"\n"}'
```

Expected:

```text
false
```

---

## 15. Configure Longhorn for Dead-Node Jellyfin Failover

The default Longhorn behavior can leave a Deployment pod stuck `Terminating` on a dead node and block the RWO/RWOP volume.

Set the tested policy:

```bash
sudo k3s kubectl -n longhorn-system patch \
  settings.longhorn.io node-down-pod-deletion-policy \
  --type=merge \
  -p '{"value":"delete-deployment-pod"}'
```

Verify:

```bash
sudo k3s kubectl -n longhorn-system get \
  settings.longhorn.io node-down-pod-deletion-policy \
  -o jsonpath='{.value}{"\n"}'
```

Expected:

```text
delete-deployment-pod
```

This setting must be re-applied after a full Longhorn reinstall.

---

## 16. Create the 2-Replica Retain StorageClass

Create the exact StorageClass used by Jellyfin:

```bash
cat <<'EOF_STORAGECLASS' | sudo k3s kubectl apply -f -
apiVersion: storage.k8s.io/v1
kind: StorageClass
metadata:
  name: longhorn-2replica-retain
provisioner: driver.longhorn.io
allowVolumeExpansion: true
reclaimPolicy: Retain
volumeBindingMode: Immediate
parameters:
  numberOfReplicas: "2"
  staleReplicaTimeout: "30"
  dataLocality: "disabled"
  fsType: "ext4"
EOF_STORAGECLASS
```

Verify:

```bash
sudo k3s kubectl get storageclass
```

It is acceptable if both `local-path` and the default Longhorn class are also marked default. Jellyfin explicitly specifies `longhorn-2replica-retain`, so it does not rely on the cluster default.

---

## 17. Create the `media` Namespace and Jellyfin PVC

Create the namespace:

```bash
sudo k3s kubectl create namespace media
```

If it already exists, `AlreadyExists` is harmless.

Create the 30 GiB state claim:

```bash
cat <<'EOF_PVC' | sudo k3s kubectl apply -f -
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: jellyfin-state
  namespace: media
spec:
  accessModes:
    - ReadWriteOncePod
  storageClassName: longhorn-2replica-retain
  resources:
    requests:
      storage: 30Gi
EOF_PVC
```

Watch:

```bash
sudo k3s kubectl -n media get pvc jellyfin-state -w
```

Wait for:

```text
STATUS = Bound
```

Capture the Longhorn volume ID:

```bash
VOL=$(sudo k3s kubectl -n media get pvc jellyfin-state -o jsonpath='{.spec.volumeName}')
echo "$VOL"
```

Check replicas:

```bash
sudo k3s kubectl -n longhorn-system get replicas.longhorn.io -o wide | grep "$VOL"
```

For a fresh detached volume, replicas may be `stopped` and robustness may show `unknown`. That is normal.

The important placement is:

```text
one replica on jellyfin-main
one replica on jellyfin-failover
no replica on jellyfin-k3s-control-plane
```

---

## 18. Pre-Pull Images on `.240` and `.243`

Do this before cutover so transfers do not wait on image downloads.

On `.240`:

```bash
sudo k3s ctr images pull docker.io/jellyfin/jellyfin:12.4
sudo k3s ctr images pull docker.io/library/debian:13-slim
sudo k3s ctr images pull docker.io/library/busybox:1.37
```

On `.243`:

```bash
sudo k3s ctr images pull docker.io/jellyfin/jellyfin:12.4
sudo k3s ctr images pull docker.io/library/debian:13-slim
sudo k3s ctr images pull docker.io/library/busybox:1.37
```

Verify on both:

```bash
sudo k3s ctr images list | grep -E 'jellyfin/jellyfin|debian|busybox'
```

---

## 19. Stop Native Jellyfin for the Final Cutover

On `.240`:

```bash
sudo systemctl disable --now jellyfin
sudo systemctl is-active jellyfin
sudo systemctl is-enabled jellyfin
sudo ss -lntp | grep ':8096' || echo "8096 is free"
```

Expected:

```text
inactive
disabled
8096 is free
```

Do not uninstall Jellyfin packages.

---

## 20. Migrate the Existing Jellyfin State into Longhorn

Submit the Job from any K3s server. The `nodeSelector` forces the actual copy to execute on `.240`, where the native directories exist.

```bash
cat <<'EOF_MIGRATION' | sudo k3s kubectl apply -f -
apiVersion: batch/v1
kind: Job
metadata:
  name: jellyfin-migrate
  namespace: media

spec:
  backoffLimit: 0

  template:
    spec:
      nodeSelector:
        kubernetes.io/hostname: jellyfin-main

      restartPolicy: Never

      containers:
        - name: migrate
          image: debian:13-slim

          securityContext:
            runAsUser: 0

          command:
            - /bin/sh
            - -c
            - |
              set -eux

              mkdir -p /destination/etc-jellyfin
              mkdir -p /destination/var-lib-jellyfin
              mkdir -p /destination/var-log-jellyfin

              echo "Copying /etc/jellyfin..."
              cp -a /source-config/. /destination/etc-jellyfin/

              echo "Copying /var/lib/jellyfin..."
              cp -a /source-data/. /destination/var-lib-jellyfin/

              echo "Copying /var/log/jellyfin..."
              cp -a /source-logs/. /destination/var-log-jellyfin/

              echo "Fixing ownership once..."
              chown -R 1000:1000 \
                /destination/etc-jellyfin \
                /destination/var-lib-jellyfin \
                /destination/var-log-jellyfin

              sync

              echo "Copied sizes:"
              du -sh /destination/etc-jellyfin
              du -sh /destination/var-lib-jellyfin
              du -sh /destination/var-log-jellyfin

              echo "Migration complete."

          volumeMounts:
            - name: jellyfin-state
              mountPath: /destination

            - name: old-config
              mountPath: /source-config
              readOnly: true

            - name: old-data
              mountPath: /source-data
              readOnly: true

            - name: old-logs
              mountPath: /source-logs
              readOnly: true

      volumes:
        - name: jellyfin-state
          persistentVolumeClaim:
            claimName: jellyfin-state

        - name: old-config
          hostPath:
            path: /etc/jellyfin
            type: Directory

        - name: old-data
          hostPath:
            path: /var/lib/jellyfin
            type: Directory

        - name: old-logs
          hostPath:
            path: /var/log/jellyfin
            type: Directory
EOF_MIGRATION
```

Watch placement:

```bash
sudo k3s kubectl -n media get pods -l job-name=jellyfin-migrate -o wide -w
```

The Job must run on:

```text
jellyfin-main
```

Follow logs:

```bash
sudo k3s kubectl -n media logs -f job/jellyfin-migrate
```

The end must include:

```text
Migration complete.
```

Check Job completion:

```bash
sudo k3s kubectl -n media get job jellyfin-migrate
```

Expected:

```text
COMPLETIONS = 1/1
```

Delete the completed Job:

```bash
sudo k3s kubectl -n media delete job jellyfin-migrate
```

Deleting the Job does not delete the PVC.

> [!IMPORTANT]
> The recursive `chown -R` exists **only in this one-time migration Job**. Do not put it in a recurring init container. Running it at every Jellyfin start materially slowed controlled transfers.

---

## 21. Verify the Migrated State Before Starting Jellyfin

Create a one-shot verification pod:

```bash
cat <<'EOF_CHECK' | sudo k3s kubectl apply -f -
apiVersion: v1
kind: Pod
metadata:
  name: jellyfin-state-check
  namespace: media
spec:
  restartPolicy: Never

  nodeSelector:
    kubernetes.io/hostname: jellyfin-main

  containers:
    - name: check
      image: debian:13-slim

      command:
        - /bin/sh
        - -c
        - |
          echo "=== Jellyfin state verification ==="

          echo
          echo "/etc/jellyfin:"
          du -sh /state/etc-jellyfin
          ls -lah /state/etc-jellyfin | head

          echo
          echo "/var/lib/jellyfin:"
          du -sh /state/var-lib-jellyfin
          ls -lah /state/var-lib-jellyfin | head

          echo
          echo "/var/log/jellyfin:"
          du -sh /state/var-log-jellyfin
          ls -lah /state/var-log-jellyfin | head

          echo
          echo "Ownership samples:"
          stat -c '%u:%g %n' \
            /state/etc-jellyfin \
            /state/var-lib-jellyfin \
            /state/var-log-jellyfin

          echo
          echo "Verification complete."

      volumeMounts:
        - name: jellyfin-state
          mountPath: /state

  volumes:
    - name: jellyfin-state
      persistentVolumeClaim:
        claimName: jellyfin-state
EOF_CHECK
```

Watch:

```bash
sudo k3s kubectl -n media get pod jellyfin-state-check -w
```

A successful one-shot pod ends as:

```text
READY 0/1
STATUS Completed
```

`0/1 Completed` is correct because the container finished successfully and is no longer running.

Read the output:

```bash
sudo k3s kubectl -n media logs jellyfin-state-check
```

The validated migration showed approximately:

```text
/etc/jellyfin       44K
/var/lib/jellyfin   5.9G
/var/log/jellyfin   1.2M
```

Ownership samples must be:

```text
1000:1000 /state/etc-jellyfin
1000:1000 /state/var-lib-jellyfin
1000:1000 /state/var-log-jellyfin
```

Delete the check pod:

```bash
sudo k3s kubectl -n media delete pod jellyfin-state-check
```

---

## 22. Deploy the Final Jellyfin Workload

Before deployment, verify `/media/Network` is mounted on `.240` and `.243`:

```bash
findmnt -t cifs /media/Network
```

The final Deployment contains all tested quick-transfer settings:

```text
replicas                              1
strategy                              Recreate
terminationGracePeriodSeconds         11
not-ready toleration                  5s
unreachable toleration                5s
startup probe period                  1s
readiness initial delay               1s
readiness probe period                1s
required node label                   jellyfin-capable=true
preferred primary                     jellyfin-role=primary
preferred failover                    jellyfin-role=failover
recurring chown init container        NONE
media safety init container           verify-media-mount
```

Apply:

```bash
cat <<'EOF_JELLYFIN' | sudo k3s kubectl apply -f -
apiVersion: apps/v1
kind: Deployment
metadata:
  name: jellyfin
  namespace: media

spec:
  replicas: 1

  strategy:
    type: Recreate

  selector:
    matchLabels:
      app: jellyfin

  template:
    metadata:
      labels:
        app: jellyfin

    spec:
      terminationGracePeriodSeconds: 11

      affinity:
        nodeAffinity:
          requiredDuringSchedulingIgnoredDuringExecution:
            nodeSelectorTerms:
              - matchExpressions:
                  - key: jellyfin-capable
                    operator: In
                    values:
                      - "true"

          preferredDuringSchedulingIgnoredDuringExecution:
            - weight: 100
              preference:
                matchExpressions:
                  - key: jellyfin-role
                    operator: In
                    values:
                      - primary

            - weight: 50
              preference:
                matchExpressions:
                  - key: jellyfin-role
                    operator: In
                    values:
                      - failover

      tolerations:
        - key: node.kubernetes.io/not-ready
          operator: Exists
          effect: NoExecute
          tolerationSeconds: 5

        - key: node.kubernetes.io/unreachable
          operator: Exists
          effect: NoExecute
          tolerationSeconds: 5

      initContainers:
        - name: verify-media-mount
          image: busybox:1.37

          command:
            - /bin/sh
            - -c
            - |
              echo "Checking host media mount..."

              until grep -Fq " /media/Network " /host-proc/1/mountinfo
              do
                echo "/media/Network is not mounted on this node."
                echo "Jellyfin will NOT start against an empty directory."
                sleep 5
              done

              echo "/media/Network is mounted."

          volumeMounts:
            - name: host-proc
              mountPath: /host-proc
              readOnly: true

      containers:
        - name: jellyfin
          image: jellyfin/jellyfin:12.4
          imagePullPolicy: IfNotPresent

          securityContext:
            runAsUser: 1000
            runAsGroup: 1000
            allowPrivilegeEscalation: false

          ports:
            - name: http
              containerPort: 8096
              hostPort: 8096
              protocol: TCP

            - name: discovery
              containerPort: 7359
              hostPort: 7359
              protocol: UDP

          resources:
            requests:
              cpu: 500m
              memory: 1Gi

          env:
            - name: JELLYFIN_CACHE_DIR
              value: /var/cache/jellyfin

            - name: JELLYFIN_CONFIG_DIR
              value: /etc/jellyfin

            - name: JELLYFIN_DATA_DIR
              value: /var/lib/jellyfin

            - name: JELLYFIN_LOG_DIR
              value: /var/log/jellyfin

            - name: JELLYFIN_PublishedServerUrl
              value: https://jf.zaman-labs.dev

          startupProbe:
            tcpSocket:
              port: 8096
            periodSeconds: 1
            failureThreshold: 120

          readinessProbe:
            tcpSocket:
              port: 8096
            initialDelaySeconds: 1
            periodSeconds: 1
            failureThreshold: 3

          livenessProbe:
            tcpSocket:
              port: 8096
            initialDelaySeconds: 30
            periodSeconds: 20
            failureThreshold: 3

          volumeMounts:
            - name: jellyfin-state
              mountPath: /etc/jellyfin
              subPath: etc-jellyfin

            - name: jellyfin-state
              mountPath: /var/lib/jellyfin
              subPath: var-lib-jellyfin

            - name: jellyfin-state
              mountPath: /var/log/jellyfin
              subPath: var-log-jellyfin

            - name: jellyfin-cache
              mountPath: /var/cache/jellyfin

            - name: media
              mountPath: /media/Network

      volumes:
        - name: jellyfin-state
          persistentVolumeClaim:
            claimName: jellyfin-state

        - name: jellyfin-cache
          emptyDir: {}

        - name: media
          hostPath:
            path: /media/Network
            type: Directory

        - name: host-proc
          hostPath:
            path: /proc
            type: Directory
EOF_JELLYFIN
```

### 22.1 Verify the quick-transfer settings

```bash
sudo k3s kubectl -n media get deployment jellyfin \
  -o jsonpath='{.spec.template.spec.terminationGracePeriodSeconds}{"\n"}'
```

Expected:

```text
11
```

```bash
sudo k3s kubectl -n media get deployment jellyfin \
  -o jsonpath='{.spec.template.spec.containers[0].startupProbe.periodSeconds}{"\n"}'
```

Expected:

```text
1
```

```bash
sudo k3s kubectl -n media get deployment jellyfin \
  -o jsonpath='{.spec.template.spec.containers[0].readinessProbe.initialDelaySeconds}{" "}{.spec.template.spec.containers[0].readinessProbe.periodSeconds}{"\n"}'
```

Expected:

```text
1 1
```

```bash
sudo k3s kubectl -n media get deployment jellyfin \
  -o jsonpath='{range .spec.template.spec.tolerations[*]}{.key}{" = "}{.tolerationSeconds}{"s\n"}{end}'
```

Expected:

```text
node.kubernetes.io/not-ready = 5s
node.kubernetes.io/unreachable = 5s
```

```bash
sudo k3s kubectl -n media get deployment jellyfin \
  -o jsonpath='{range .spec.template.spec.initContainers[*]}{.name}{"\n"}{end}'
```

Expected only:

```text
verify-media-mount
```

---

## 23. Validate Normal Primary Operation

Watch the pod:

```bash
sudo k3s kubectl -n media get pods -o wide -w
```

The preferred node is `.240`, so the target is:

```text
READY 1/1
STATUS Running
NODE jellyfin-main
```

Capture the volume ID if needed:

```bash
VOL=$(sudo k3s kubectl -n media get pvc jellyfin-state -o jsonpath='{.spec.volumeName}')
```

Check Longhorn:

```bash
sudo k3s kubectl -n longhorn-system get volumes.longhorn.io "$VOL" \
  -o custom-columns='STATE:.status.state,NODE:.status.currentNodeID,ROBUSTNESS:.status.robustness'
```

Target:

```text
STATE      NODE            ROBUSTNESS
attached   jellyfin-main   healthy
```

Test the backend:

```bash
curl -I http://192.168.1.240:8096
```

A healthy Jellyfin backend normally responds with:

```text
HTTP/1.1 302 Found
Location: web/
Server: Kestrel
```

---

## 24. Configure Nginx Primary/Backup Failover

Perform this section on the Nginx gateway:

```text
192.168.1.254
```

Locate the active Jellyfin config:

```bash
sudo grep -Rni "jf.zaman-labs.dev" /etc/nginx
```

Confirm the enabled site points to the available site:

```bash
ls -l /etc/nginx/sites-enabled/jellyfin
```

Back it up:

```bash
sudo cp /etc/nginx/sites-available/jellyfin \
  /etc/nginx/sites-available/jellyfin.pre-ha-backup
```

Add this upstream block outside the Jellyfin `server {}` block but inside the Nginx `http` context:

```nginx
upstream jellyfin_ha {
    server 192.168.1.240:8096 max_fails=1 fail_timeout=5s;
    server 192.168.1.243:8096 backup;
}
```

Inside the HTTPS Jellyfin server block, use:

```nginx
proxy_connect_timeout 3s;
proxy_next_upstream error timeout http_502 http_503 http_504;
proxy_next_upstream_tries 2;
```

### 24.1 Every active Jellyfin `proxy_pass` must use the HA upstream

Audit for hardcoded `.240` references:

```bash
sudo grep -Rni \
  'proxy_pass http://192\.168\.1\.240:8096' \
  /etc/nginx/sites-available \
  /etc/nginx/sites-enabled
```

Replace every active Jellyfin occurrence in the live source file:

```bash
sudo sed -i \
  's|proxy_pass http://192\.168\.1\.240:8096;|proxy_pass http://jellyfin_ha;|g' \
  /etc/nginx/sites-available/jellyfin
```

Verify:

```bash
grep -n 'proxy_pass' /etc/nginx/sites-available/jellyfin
```

Every Jellyfin location, including authentication-specific locations, must use:

```nginx
proxy_pass http://jellyfin_ha;
```

Do not edit historical backup directories just to remove old strings.

Test and reload:

```bash
sudo nginx -t
sudo systemctl reload nginx
```

Test both backends from the Nginx VM:

```bash
curl -v --connect-timeout 3 http://192.168.1.240:8096
curl -v --connect-timeout 3 http://192.168.1.243:8096
```

Only the node currently hosting Jellyfin should answer on `8096`.

Test the public URL:

```bash
curl -I https://jf.zaman-labs.dev
```

The URL and DNS record never change during failover.

---

## 25. Controlled Transfer: `.240 -> .243`

Controlled transfers are much faster than hard-failure recovery.

First verify `.243` has its SMB mount:

```bash
findmnt -t cifs /media/Network
```

Cordon `.240`:

```bash
sudo k3s kubectl cordon jellyfin-main
```

Watch the workload:

```bash
sudo k3s kubectl -n media get pods -o wide -w
```

Delete the active Jellyfin pod:

```bash
sudo k3s kubectl -n media delete pod -l app=jellyfin
```

The replacement should schedule to:

```text
jellyfin-failover
```

The normal sequence is:

```text
Terminating on .240
-> Pending
-> Init:0/1 on .243
-> PodInitializing
-> Running 0/1
-> Running 1/1
```

Watch Longhorn in another terminal:

```bash
VOL=$(sudo k3s kubectl -n media get pvc jellyfin-state -o jsonpath='{.spec.volumeName}')

watch -n 1 "sudo k3s kubectl -n longhorn-system get volumes.longhorn.io $VOL \
  -o custom-columns='STATE:.status.state,NODE:.status.currentNodeID,ROBUSTNESS:.status.robustness'"
```

Target:

```text
attached   jellyfin-failover   healthy
```

Once Jellyfin is `1/1 Running` on `.243`, return `.240` to scheduling:

```bash
sudo k3s kubectl uncordon jellyfin-main
```

Jellyfin will stay on `.243` because Kubernetes does not move an already-healthy pod simply because a preferred node returned.

The final validated controlled-transfer time was about **27 seconds** after the readiness probe was tuned to `1s / 1s`.

---

## 26. Controlled Transfer: `.243 -> .240`

Make sure `.240` is `Ready` and not cordoned:

```bash
sudo k3s kubectl get nodes
```

Make sure Longhorn is healthy before moving the workload:

```bash
sudo k3s kubectl -n longhorn-system get volumes.longhorn.io "$VOL" \
  -o custom-columns='STATE:.status.state,NODE:.status.currentNodeID,ROBUSTNESS:.status.robustness'
```

Then delete the active Jellyfin pod:

```bash
sudo k3s kubectl -n media delete pod -l app=jellyfin
```

Because `.240` has the stronger `jellyfin-role=primary` preference, the replacement should schedule to:

```text
jellyfin-main
```

Watch:

```bash
sudo k3s kubectl -n media get pods -o wide -w
```

Final target:

```text
1/1 Running on jellyfin-main
```

Longhorn target:

```text
attached   jellyfin-main   healthy
```

---

## 27. Measure Public Downtime

Use this loop from `.244` or another unaffected host:

```bash
while true; do
    date '+%H:%M:%S'
    curl -sk -o /dev/null \
      -w 'HTTP %{http_code}\n' \
      --connect-timeout 2 \
      https://jf.zaman-labs.dev
    sleep 1
done
```

For controlled moves, measure the gap from the last successful response to the first successful response after the transfer.

For hard failures, expect substantially longer downtime than a controlled move.

---

## 28. Hard Failure Test: `.240` Dies, `.243` Takes Over

This validates:

```text
.240 dies
-> .243 + .244 retain 2/3 etcd quorum
-> dead .240 pod is eventually force-cleared
-> Longhorn volume moves to .243
-> Jellyfin starts on .243
-> Nginx uses the backup backend
```

### 28.1 Baseline

From `.244`:

```bash
sudo k3s kubectl get nodes
sudo k3s kubectl -n media get pods -o wide
```

Jellyfin should be on `.240`.

Longhorn should show:

```text
attached   jellyfin-main   healthy
```

### 28.2 Monitor from `.244`

Terminal 1:

```bash
sudo k3s kubectl get nodes -w
```

Terminal 2:

```bash
sudo k3s kubectl -n media get pods -o wide -w
```

Terminal 3:

```bash
while true; do
    date '+%H:%M:%S'
    curl -sk -o /dev/null \
      -w 'HTTP %{http_code}\n' \
      --connect-timeout 2 \
      https://jf.zaman-labs.dev
    sleep 1
done
```

Terminal 4:

```bash
watch -n 2 "sudo k3s kubectl -n longhorn-system get volumes.longhorn.io $VOL \
  -o custom-columns='STATE:.status.state,NODE:.status.currentNodeID,ROBUSTNESS:.status.robustness'"
```

### 28.3 Hard-stop VM 240

In Proxmox:

```text
VM 240
-> Stop
```

Use `Stop`, not a graceful guest shutdown.

Expected node state:

```text
jellyfin-main                NotReady
jellyfin-failover            Ready
jellyfin-k3s-control-plane   Ready
```

Expected Jellyfin behavior during dead-node cleanup:

```text
old pod on .240 -> Terminating
new pod          -> Pending
```

This can persist for several minutes during a hard failure. Do not manually force-delete it during a validation test if the surviving control plane is healthy.

Eventually the replacement schedules to `.243` and reaches:

```text
1/1 Running   jellyfin-failover
```

While `.240` is still offline, Longhorn may report:

```text
attached   jellyfin-failover   degraded
```

`degraded` is expected because one of the two storage nodes is offline.

The public URL must recover automatically.

---

## 29. Hard Failure Test: `.243` Dies, `.240` Takes Over

This is the mirror-image test and proves `.240 + .244` retain etcd quorum while `.243` is unavailable.

### 29.1 Place Jellyfin on `.243`

```bash
sudo k3s kubectl cordon jellyfin-main
sudo k3s kubectl -n media delete pod -l app=jellyfin
sudo k3s kubectl -n media get pods -o wide -w
```

Wait for:

```text
1/1 Running   jellyfin-failover
```

Then make `.240` schedulable again:

```bash
sudo k3s kubectl uncordon jellyfin-main
```

Do not continue until Longhorn is healthy on `.243`:

```bash
sudo k3s kubectl -n longhorn-system get volumes.longhorn.io "$VOL" \
  -o custom-columns='STATE:.status.state,NODE:.status.currentNodeID,ROBUSTNESS:.status.robustness'
```

Target:

```text
attached   jellyfin-failover   healthy
```

### 29.2 Monitor from `.244`

Use the same node, pod, volume, and HTTP monitoring commands from the previous section.

### 29.3 Hard-stop VM 243

In Proxmox:

```text
VM 243
-> Stop
```

Expected node state:

```text
jellyfin-failover            NotReady
jellyfin-main                Ready
jellyfin-k3s-control-plane   Ready
```

The old `.243` pod can remain `Terminating` while the replacement remains `Pending` for several minutes because the `ReadWriteOncePod` claim is still associated with the dead-node pod.

A typical intermediate state from the validated test was:

```text
old Jellyfin pod   1/1 Terminating   jellyfin-failover
new Jellyfin pod   0/1 Pending
```

Then, after Longhorn/Kubernetes dead-node cleanup:

```text
new pod -> Pending on jellyfin-main
        -> Init:0/1
        -> Running
        -> 1/1 Running
```

### 29.4 Validated measured result

The final mirror hard-failure test produced:

```text
23:48:02  HTTP 502 begins
23:56:06  HTTP 302 returns
```

Measured public outage:

```text
8 minutes 4 seconds
```

This was automatic. No manual pod deletion or volume intervention was required.

---

## 30. Bring a Failed Node Back Safely

After a hard failure, do not immediately move Jellyfin back.

Boot the failed VM in Proxmox.

Watch:

```bash
sudo k3s kubectl get nodes -w
```

Wait for it to return `Ready`.

Then watch Longhorn:

```bash
watch -n 2 "sudo k3s kubectl -n longhorn-system get volumes.longhorn.io $VOL \
  -o custom-columns='STATE:.status.state,NODE:.status.currentNodeID,ROBUSTNESS:.status.robustness'"
```

Longhorn normally transitions from:

```text
attached on surviving Jellyfin node / degraded
```

to:

```text
attached on surviving Jellyfin node / healthy
```

Do not force failback until `ROBUSTNESS` is `healthy`.

Jellyfin stays on the surviving node automatically after the failed node comes back. That is intentional and avoids unnecessary movement.

To return Jellyfin to preferred `.240` after both nodes and Longhorn are healthy:

```bash
sudo k3s kubectl -n media delete pod -l app=jellyfin
```

The replacement should prefer `jellyfin-main`.

---

## 31. What Happens if `.244` Fails

`.244` runs no Jellyfin and stores no Longhorn replica.

If only `.244` fails:

```text
.240 + .243 remain = 2/3 etcd quorum
Jellyfin continues wherever it is already running
Longhorn continues on .240 + .243
```

Bring `.244` back when practical.

Do not intentionally leave `.244` offline while performing maintenance on `.240` or `.243`, because losing a second etcd member would remove quorum.

---

## 32. Quick Health Checklist

Use this after maintenance or any node reboot.

### 32.1 K3s quorum

```bash
sudo k3s kubectl get nodes -o wide
```

Healthy baseline:

```text
jellyfin-main                Ready   control-plane,etcd
jellyfin-failover            Ready   control-plane,etcd
jellyfin-k3s-control-plane   Ready   control-plane,etcd
```

### 32.2 Jellyfin workload

```bash
sudo k3s kubectl -n media get pods -o wide
```

Exactly one Jellyfin pod should be `1/1 Running` on `.240` or `.243`.

### 32.3 Longhorn volume

```bash
VOL=$(sudo k3s kubectl -n media get pvc jellyfin-state -o jsonpath='{.spec.volumeName}')

sudo k3s kubectl -n longhorn-system get volumes.longhorn.io "$VOL" \
  -o custom-columns='STATE:.status.state,NODE:.status.currentNodeID,ROBUSTNESS:.status.robustness'
```

Normal fully redundant state:

```text
STATE      attached
NODE       jellyfin-main OR jellyfin-failover
ROBUSTNESS healthy
```

### 32.4 Longhorn policy

```bash
sudo k3s kubectl -n longhorn-system get \
  settings.longhorn.io node-down-pod-deletion-policy \
  -o jsonpath='{.value}{"\n"}'
```

Expected:

```text
delete-deployment-pod
```

### 32.5 Media mounts

On `.240` and `.243`:

```bash
findmnt -t cifs /media/Network
```

On `.243` also verify:

```bash
systemctl status jellyfin-media-mount.service --no-pager
```

### 32.6 Public URL

```bash
curl -I https://jf.zaman-labs.dev
```

Healthy Jellyfin commonly returns:

```text
HTTP/1.1 302 Found
Location: web/
```

---

## 33. Correct Troubleshooting Commands

Use these exact forms.

Describe the active Jellyfin pod:

```bash
sudo k3s kubectl -n media describe \
  $(sudo k3s kubectl -n media get pod -l app=jellyfin -o name)
```

Do **not** prepend another `pod` when `-o name` already returns `pod/<name>`.

Check the media init container:

```bash
sudo k3s kubectl -n media logs \
  $(sudo k3s kubectl -n media get pod -l app=jellyfin -o name) \
  -c verify-media-mount
```

Check Jellyfin logs:

```bash
sudo k3s kubectl -n media logs deployment/jellyfin
```

Watch all Jellyfin pod transitions:

```bash
sudo k3s kubectl -n media get pods -o wide -w
```

Check Longhorn replicas:

```bash
sudo k3s kubectl -n longhorn-system get replicas.longhorn.io -o wide | grep "$VOL"
```

Check Longhorn volume state:

```bash
sudo k3s kubectl -n longhorn-system get volumes.longhorn.io "$VOL" \
  -o custom-columns='STATE:.status.state,NODE:.status.currentNodeID,ROBUSTNESS:.status.robustness'
```

---

## 34. Expected Hard-Failure Intermediate States

These states are expected and do not automatically mean the cluster is broken.

### 34.1 Dead node detected

```text
failed Jellyfin node = NotReady
other two K3s servers = Ready
```

This proves etcd quorum survived.

### 34.2 Old pod terminating + new pod pending

```text
old pod   Terminating on dead node
new pod   Pending
```

The new pod may report a scheduling event such as:

```text
PersistentVolumeClaim with ReadWriteOncePod access mode already in-use by another pod
```

This is the safe dead-node ownership cleanup phase.

With the final policy:

```text
node-down-pod-deletion-policy = delete-deployment-pod
```

Longhorn eventually force-clears the dead Deployment pod and releases the claim automatically.

### 34.3 Surviving-node volume is degraded

While one Longhorn storage node is physically down:

```text
ROBUSTNESS = degraded
```

This is expected because only one of the configured two replicas is available.

After the failed node returns and the replica is rebuilt:

```text
ROBUSTNESS = healthy
```

---

## 35. Native Jellyfin Rollback

If Kubernetes Jellyfin must be abandoned temporarily, preserve the PVC and stop the Kubernetes workload first.

Scale Kubernetes Jellyfin to zero:

```bash
sudo k3s kubectl -n media scale deployment jellyfin --replicas=0
```

Wait until no Jellyfin pod remains:

```bash
sudo k3s kubectl -n media get pods
```

On `.240`, re-enable native Jellyfin:

```bash
sudo systemctl enable --now jellyfin
```

Verify:

```bash
sudo systemctl status jellyfin --no-pager
curl -I http://192.168.1.240:8096
curl -I https://jf.zaman-labs.dev
```

The native copy represents the state from the last native-to-Longhorn migration unless state has subsequently been copied back intentionally.

Do not run native Jellyfin and the Kubernetes Jellyfin pod simultaneously on port `8096` on `.240`.

---

## 36. Disaster Rebuild Order

If the Kubernetes/Longhorn layer must ever be rebuilt from zero again, use this exact order:

```text
A. Keep or restore native Jellyfin on .240.
B. Back up /etc/jellyfin, /var/lib/jellyfin, /var/log/jellyfin.
C. Remove the broken Kubernetes/storage layer only after data is safe.
D. Build .243 with K3s --cluster-init.
E. Join .244 as K3s server #2 with the control-plane-only taint.
F. Join .240 directly as K3s server #3.
G. Verify all 3 = Ready control-plane,etcd.
H. Snapshot etcd.
I. Verify quorum by temporarily stopping one server.
J. Install Longhorn prerequisites on .240 + .243.
K. Install Longhorn.
L. Keep .244 out of storage.
M. Set node-down-pod-deletion-policy=delete-deployment-pod.
N. Create longhorn-2replica-retain.
O. Create the media namespace + RWOP Jellyfin PVC.
P. Pre-pull Jellyfin, Debian, and BusyBox images on .240 + .243.
Q. Stop native Jellyfin.
R. Run the one-time migration Job on jellyfin-main.
S. Run the state verification pod.
T. Deploy the final Jellyfin manifest from this document.
U. Verify Nginx has no active hardcoded .240 proxy_pass lines.
V. Validate controlled transfers.
W. Validate hard failover in both directions.
```


---

## 37. Final Known-Good State

```text
K3s / etcd
============================================================
192.168.1.240  jellyfin-main
  Ready
  control-plane,etcd

192.168.1.243  jellyfin-failover
  Ready
  control-plane,etcd

192.168.1.244  jellyfin-k3s-control-plane
  Ready
  control-plane,etcd
  dedicated=control-plane:NoSchedule

Jellyfin scheduling
============================================================
.240  jellyfin-capable=true
      jellyfin-role=primary

.243  jellyfin-capable=true
      jellyfin-role=failover

.244  NOT jellyfin-capable

Longhorn
============================================================
Version: 1.13.0
Storage nodes: .240 + .243
Replica count: 2
Access mode: ReadWriteOncePod
StorageClass: longhorn-2replica-retain
Reclaim policy: Retain
Dead-node Deployment policy: delete-deployment-pod

Jellyfin
============================================================
Image: jellyfin/jellyfin:12.4
Replicas: 1
Preferred node: .240
Failover node: .243
HTTP host port: 8096/TCP
Discovery host port: 7359/UDP
Termination grace: 11 seconds
Startup probe period: 1 second
Readiness: 1 second initial delay / 1 second period

Persistent state
============================================================
/etc/jellyfin
/var/lib/jellyfin
/var/log/jellyfin

Ephemeral state
============================================================
/var/cache/jellyfin

Media
============================================================
TrueNAS: 192.168.1.253
SMB: //192.168.1.253/samba
Host path: /media/Network
Required on .240 + .243
.243 has retrying jellyfin-media-mount.service

Nginx
============================================================
Gateway: 192.168.1.254
URL: jf.zaman-labs.dev
Primary: 192.168.1.240:8096
Backup:  192.168.1.243:8096
Every active Jellyfin proxy_pass: http://jellyfin_ha

Validated behavior
============================================================
Controlled .240 -> .243: automatic, ~27 sec
Controlled .243 -> .240: automatic, ~27 sec
Hard .240 failure -> .243: automatic
Hard .243 failure -> .240: automatic
Tested hard .243 -> .240 public outage: 8m04s
Returned node replica rebuild: automatic
Longhorn returns to healthy: automatic
```

---

## 38. Guardrails

Keep these rules with the deployment:

1. **Never run two Jellyfin replicas against this state volume.** Keep `replicas: 1`.
2. **Never install Longhorn before the final 3-server K3s/etcd topology exists.**
3. **Join `.240` directly as K3s server #3 in every rebuild.**
4. **Never add `jellyfin-capable=true` to `.244`.**
5. **Never schedule Longhorn storage on `.244`.**
6. **Never put a recurring `chown -R` init container back into Jellyfin.** Ownership is fixed once during migration.
7. **Never hardcode active Nginx Jellyfin locations to `.240`.** Every live Jellyfin `proxy_pass` must use `http://jellyfin_ha`.
8. **Never trust an empty `/media/Network` directory as media storage.** The init container intentionally checks the host mount table before Jellyfin can start.
9. **Never move Jellyfin back immediately after a failed node returns.** Wait for Longhorn `ROBUSTNESS=healthy` first.
10. **Never treat a several-minute Pending/Terminating phase during a hard VM loss as proof of failure if the surviving two K3s servers still have quorum.** The final tested hard recovery was automatic but took several minutes.
11. **Keep the native Jellyfin installation and an external backup until this environment has been stable long enough that you are comfortable retiring the rollback path.**

