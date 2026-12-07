# K3s Administrative Credentials and Secrets Hardening (HSH-P2-009)

**Date:** December 7, 2026  
**Severity:** Medium  
**Status:** Remediated  
**Environment:** Zaman Labs, three-server Jellyfin K3s embedded-etcd cluster (`v1.36.6+k3s1`)

I restricted the administrative kubeconfig to root, enabled AES-CBC encryption at rest for Kubernetes Secrets, and completed key rotation and re-encryption while preserving the three-member etcd quorum. This record documents the successful live-cluster procedure, not a fresh deployment. The [HA rebuild guide](../media/Jellyfin-K3s-Longhorn-Conversion.md) uses the hardened settings for new installations.

| VMID | Server | Address |
|---|---|---|
| 244 | jellyfin-k3s-control-plane | `192.168.1.244` |
| 243 | jellyfin-failover | `192.168.1.243` |
| 240 | jellyfin-main | `192.168.1.240` |

> I retained the existing workload, node placement, Longhorn volume and networking. Do not repeat the enable or rotate commands on an already remediated cluster. Recovery files contain sensitive material and remain outside Git. Commands below record the successful guided procedure; individual output not retained is not represented as independently verified evidence.

## 1. Preflight and recovery preparation

**All three servers:** inspect the service, K3s version, local API and original encryption state.

```bash
sudo systemctl is-active k3s
sudo k3s --version
sudo k3s kubectl get --raw='/readyz?verbose'
sudo k3s secrets-encrypt status
sudo stat -c '%a %U:%G %n' /etc/rancher/k3s/k3s.yaml
```

**VM 244:** inspect cluster workloads and the Jellyfin PVC before changing anything.

```bash
sudo k3s kubectl get nodes -o wide
sudo k3s kubectl get pods -A
sudo k3s kubectl get deployments,pods,pvc -n media -o wide
sudo k3s kubectl -n longhorn-system get volumes.longhorn.io
```

**All three servers, Bash:** preserve the original configuration, systemd files and server token under a root-only directory. The backup timestamp is generated independently on each server.

```bash
PRE_BACKUP="/root/k3s-backups/HSH-P2-009/pre-$(date +%F_%H%M%S)"
sudo install -d -m 0700 "$PRE_BACKUP"
sudo cp -a /etc/rancher/k3s "$PRE_BACKUP/"
for file in /etc/systemd/system/k3s.service /etc/systemd/system/k3s.service.env /etc/systemd/system/k3s.service.d; do
  if sudo test -e "$file"; then sudo cp -a "$file" "$PRE_BACKUP/"; fi
done
sudo install -m 0600 /var/lib/rancher/k3s/server/token "$PRE_BACKUP/server-token"
sudo diff -qr /etc/rancher/k3s "$PRE_BACKUP/k3s"
sudo cmp /var/lib/rancher/k3s/server/token "$PRE_BACKUP/server-token"
sudo ls -lah "$PRE_BACKUP"
```

**VM 244, same Bash session:** create the pre-encryption etcd snapshot and retain a verified copy. Use the actual snapshot path returned by K3s.

```bash
sudo k3s etcd-snapshot save --name hsh-p2-009-pre-encryption --etcd-s3=false
sudo k3s etcd-snapshot ls --etcd-s3=false
sudo ls -lht /var/lib/rancher/k3s/server/db/snapshots/
```

```bash
# Replace the placeholder with the snapshot just created.
PRE_SNAPSHOT='/var/lib/rancher/k3s/server/db/snapshots/<pre-encryption-snapshot-name>'
sudo install -m 0600 "$PRE_SNAPSHOT" "$PRE_BACKUP/"
sudo cmp "$PRE_SNAPSHOT" "$PRE_BACKUP/$(basename "$PRE_SNAPSHOT")"
sudo bash -c 'cd "$1" && sha256sum "$2" > snapshot.sha256 && sha256sum -c snapshot.sha256' _ "$PRE_BACKUP" "$(basename "$PRE_SNAPSHOT")"
```

## 2. Restrict the administrative kubeconfig

**All three servers:**

```bash
sudo chown root:root /etc/rancher/k3s/k3s.yaml
sudo chmod 600 /etc/rancher/k3s/k3s.yaml
sudo stat -c '%a %U:%G %n' /etc/rancher/k3s/k3s.yaml
```

I verified that an ordinary user could no longer read the file. Administrative commands use `sudo k3s kubectl` rather than restoring world-readable permissions.

```bash
if test -r /etc/rancher/k3s/k3s.yaml; then
  echo 'FAIL: kubeconfig readable by ordinary user'
else
  echo 'PASS: kubeconfig access restricted'
fi
```

**All three servers:** update the existing service argument using Vim. In `/etc/systemd/system/k3s.service`, replace the existing `--write-kubeconfig-mode` value `0644` (or `644`) with `0600`; preserve all other service arguments. The effective CLI argument takes precedence over the YAML setting. Inspect the unit locally; it may contain sensitive values.

```bash
sudo vim /etc/systemd/system/k3s.service
sudo systemctl daemon-reload
sudo install -d -m 0755 /etc/rancher/k3s/config.yaml.d
sudo install -m 0600 /dev/null /etc/rancher/k3s/config.yaml.d/99-security-hardening.yaml
sudo vim /etc/rancher/k3s/config.yaml.d/99-security-hardening.yaml
```

Initial drop-in content:

```yaml
write-kubeconfig-mode: "0600"
```

## 3. Verify etcd quorum before enabling encryption

**VM 244:** ensure the compatible `etcdctl` client is available, then define the local authenticated helper. Do not print or copy TLS private keys.

```bash
command -v etcdctl
etcd_check() {
  sudo etcdctl \
    --endpoints=https://127.0.0.1:2379 \
    --cacert=/var/lib/rancher/k3s/server/tls/etcd/server-ca.crt \
    --cert=/var/lib/rancher/k3s/server/tls/etcd/client.crt \
    --key=/var/lib/rancher/k3s/server/tls/etcd/client.key "$@"
}
etcd_check member list -w table
etcd_check endpoint health --cluster
etcd_check endpoint status --cluster -w table
```

I required three healthy voting members, one leader and no errors before proceeding. Only one server was restarted at a time.

## 4. Enable encryption on the existing cluster

**VM 244 only:** initialize encryption from the previously disabled state.

```bash
sudo k3s secrets-encrypt enable
```

**All three servers:** edit the existing drop-in, preserving root-only permissions.

```bash
sudo vim /etc/rancher/k3s/config.yaml.d/99-security-hardening.yaml
sudo chown root:root /etc/rancher/k3s/config.yaml.d/99-security-hardening.yaml
sudo chmod 600 /etc/rancher/k3s/config.yaml.d/99-security-hardening.yaml
```

Final content:

```yaml
write-kubeconfig-mode: "0600"
secrets-encryption: true
secrets-encryption-provider: aescbc
```

**First rolling restart:** VM 244, then VM 243, then VM 240. On each server individually:

```bash
sudo systemctl restart k3s
sudo systemctl is-active k3s
sudo k3s kubectl get --raw='/readyz?verbose'
sudo k3s kubectl get nodes
```

**VM 244:** verify quorum after each server returns, before moving to the next.

```bash
etcd_check endpoint health --cluster
etcd_check endpoint status --cluster -w table
```

After the first round, the expected transition state is `Disabled`, rotation stage `start`, and matching server hashes. This is the documented intermediate stage for enabling encryption on a previously unencrypted HA K3s cluster, not the final state.

## 5. Rotate keys and re-encrypt existing Secrets

**VM 244 only:**

```bash
sudo k3s secrets-encrypt rotate-keys
sudo k3s secrets-encrypt status
```

The reported result was `keys rotated, reencryption finished`. I then performed a second rolling restart in the same order: VM 244, VM 243, VM 240. I waited for local API readiness and a healthy three-member quorum between servers, using the checks in Step 4.

**All three servers:** verify final encryption state.

```bash
sudo k3s secrets-encrypt status
```

Confirmed final result from the cluster checkpoint:

```text
Encryption Status: Enabled
Current Rotation Stage: reencrypt_finished
Server Encryption Hashes: All hashes match
```

The active key type was AES-CBC. All three etcd members successfully committed health proposals; one was leader, none were learners, and the final Raft/applied indexes matched. No key material is recorded here.

## 6. Verify persistent permissions and Secret access

**All three servers:**

```bash
sudo stat -c '%a %U:%G %n' /etc/rancher/k3s/k3s.yaml
sudo stat -c '%a %U:%G %n' /var/lib/rancher/k3s/server/cred/encryption-config.json
sudo cat /etc/rancher/k3s/config.yaml.d/99-security-hardening.yaml
sudo k3s kubectl get --raw='/readyz?verbose'
```

The administrative kubeconfig and encryption configuration are intended to be root-owned and mode `0600`. I kept the encryption configuration contents private.

**VM 244:** verify API access to Secret metadata, not Secret values.

```bash
sudo k3s kubectl get secrets -A
```

The additional storage-level verification procedure checks the encrypted value prefix without printing records. The original numeric Secret count is not retained. A missing prefix must be investigated rather than treated as proof of encryption coverage.

```bash
set -o pipefail
etcd_check get /registry/secrets/ --prefix -w json | python3 -c '
import base64, json, sys
records = json.load(sys.stdin).get("kvs", [])
if not records:
    raise SystemExit("No records at this prefix; verify the configured storage prefix")
encrypted = sum(base64.b64decode(r["value"]).startswith(b"k8s:enc:aescbc:v1:") for r in records)
print("Total Secrets:", len(records))
print("Encrypted Secrets:", encrypted)
print("Unexpected storage format:", len(records) - encrypted)
sys.exit(0 if encrypted == len(records) else 1)
'
```

## 7. Preserve post-encryption recovery materials

**All three servers, Bash:**

```bash
POST_BACKUP="/root/k3s-backups/HSH-P2-009/post-$(date +%F_%H%M%S)"
sudo install -d -m 0700 "$POST_BACKUP"
sudo install -m 0600 /var/lib/rancher/k3s/server/cred/encryption-config.json "$POST_BACKUP/encryption-config.json"
sudo install -m 0600 /var/lib/rancher/k3s/server/token "$POST_BACKUP/server-token"
sudo cp -a /etc/rancher/k3s "$POST_BACKUP/"
for file in /etc/systemd/system/k3s.service /etc/systemd/system/k3s.service.env /etc/systemd/system/k3s.service.d; do
  if sudo test -e "$file"; then sudo cp -a "$file" "$POST_BACKUP/"; fi
done
sudo diff -qr /etc/rancher/k3s "$POST_BACKUP/k3s"
sudo cmp /var/lib/rancher/k3s/server/cred/encryption-config.json "$POST_BACKUP/encryption-config.json"
sudo cmp /var/lib/rancher/k3s/server/token "$POST_BACKUP/server-token"
```

**VM 244:** create and validate the post-encryption snapshot.

```bash
sudo k3s etcd-snapshot save --name hsh-p2-009-post-encryption --etcd-s3=false
sudo k3s etcd-snapshot ls --etcd-s3=false
sudo ls -lht /var/lib/rancher/k3s/server/db/snapshots/
```

```bash
# Replace the placeholder with the actual new snapshot name.
POST_SNAPSHOT='/var/lib/rancher/k3s/server/db/snapshots/<post-encryption-snapshot-name>'
sudo install -m 0600 "$POST_SNAPSHOT" "$POST_BACKUP/"
sudo cmp "$POST_SNAPSHOT" "$POST_BACKUP/$(basename "$POST_SNAPSHOT")"
sudo bash -c 'cd "$1" && sha256sum "$2" > snapshot.sha256 && sha256sum -c snapshot.sha256' _ "$POST_BACKUP" "$(basename "$POST_SNAPSHOT")"
```

Pre- and post-encryption recovery materials remain sensitive. Independent encrypted backup storage outside the physical host was not independently verified. Historical etcd revisions and old snapshots may contain plaintext Secrets; an etcd snapshot also does not back up Longhorn volume contents.

## 8. Validate workloads and automation

**VM 244:**

```bash
sudo k3s kubectl get nodes -o wide
sudo k3s kubectl get pods -A
sudo k3s kubectl get deployments,pods,pvc -n media -o wide
sudo k3s kubectl -n longhorn-system get volumes.longhorn.io \
  -o custom-columns='NAME:.metadata.name,STATE:.status.state,ROBUSTNESS:.status.robustness'
sudo k3s kubectl -n longhorn-system get replicas.longhorn.io \
  -o custom-columns='NAME:.metadata.name,NODE:.spec.nodeID,STATE:.status.currentState'
etcd_check endpoint health --cluster
etcd_check endpoint status --cluster -w table
```

**Alma-MGMT VM 252:** verify management access and run the deployed service health checks.

```bash
ssh jellyfin@192.168.1.244 'hostname'
ssh jellyfin@192.168.1.243 'hostname'
ssh jellyfin@192.168.1.240 'hostname'
cd ~/homelab/ansible
ansible-playbook playbooks/check-services.yml
```

The December 7 service-check transcript confirmed 3/3 K3s nodes Ready, 1/1 Jellyfin deployment available, a Ready pod, a Bound state PVC, an attached/healthy Longhorn volume and public HTTP 200. The play recap recorded 135 successful task results across 11 recap hosts, zero changes, failures or unreachable hosts, and five conditional skips. I also confirmed the Hermes Agent health checks. No automation permission relaxation was required.

## 9. Final state

| Control | Before | After |
|---|---|---|
| Admin kubeconfig | `0644` | `0600`, root-owned |
| Secrets encryption | Disabled | Enabled, AES-CBC |
| Key rotation | Not applicable | `reencrypt_finished`, all hashes match |
| etcd quorum | Three members | Three healthy voting members |
| Jellyfin and Longhorn | Operational | Operational |
| Ansible / Hermes health checks | Operational | Passed |

This closes HSH-P2-009, bringing my Phase II tracker to 5 of 18 findings at the time of closure. Backup isolation and the separate Kubernetes workload hardening finding remain outside this remediation's scope.

References: [K3s Secrets encryption CLI](https://docs.k3s.io/cli/secrets-encrypt), [K3s Secrets encryption](https://docs.k3s.io/security/secrets-encryption), [K3s etcd snapshots and restore](https://docs.k3s.io/cli/etcd-snapshot).
