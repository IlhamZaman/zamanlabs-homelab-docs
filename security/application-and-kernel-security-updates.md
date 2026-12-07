# Application and Kernel Security Updates (HSH-P2-012)

**Date:** December 7, 2026  
**Severity:** Medium  
**Status:** Remediated, per my final infrastructure assessment  
**Environment:** Zaman Labs

I addressed two application security upgrades, activated installed kernels through controlled reboots, and cleared the remaining Fedora security advisory on Dashboard. I retained the existing database engine, persistent data, monitoring configuration, firewall and service architecture.

This is a retrospective record of the successful remediation. I did not retain the original application upgrade command history or the reboot order. The command sequences below reconstruct the necessary operations from my deployment configuration and verified outcomes; they are not a verbatim execution log. The Dashboard package upgrade command is exact. Review the live configuration and release notes before using this record for future maintenance. No recovery materials, credentials, raw database dumps or private keys are included.

## Finding 1 — Application security upgrades

The initial assessment identified an Immich motion-photo resource-exhaustion issue (reported fixed in v3.4.0) and outstanding Prometheus security fixes. I upgraded Immich from v3.3.3 to v3.4.2 and Prometheus from 3.11.3 to 3.13.6.

### A. Immich VM 208

**All steps in this subsection run on VM 208.** The existing [Immich deployment](../applications/immich/immich-truenas-nginx-remote-access.md) uses `/opt/immich/docker-compose.yml`, `/opt/immich/.env`, local PostgreSQL storage at `/opt/immich/postgres`, and NFS media at `/media/immich`. PostgreSQL remained at 17.12 throughout the upgrade.

#### A1. Enter the deployment and capture the baseline

**VM 208, Bash:**

```bash
cd /opt/immich
ls -lah
docker compose config --services
docker compose config --images
docker compose ps
docker inspect immich_server --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}'
docker inspect immich_server --format '{{index .Config.Labels "com.docker.compose.project.config_files"}}'
findmnt /media/immich
df -h /opt/immich /media/immich
docker exec immich_postgres postgres --version
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:2283/
curl -sS -o /dev/null -w '%{http_code}\n' https://immich.zaman-labs.dev/
```

Record container state and image identity without dumping their environment variables:

```bash
docker inspect --format '{{.Name}} {{.Config.Image}} {{.Image}} restarts={{.RestartCount}}' \
  immich_server immich_machine_learning immich_postgres immich_redis
```

My original baseline recorded 11,358 assets, one user and 100 schema migrations. For a reproducible read-only count, discover the relevant tables and use the same count definitions before and after the upgrade. The original SQL and table names were not retained.

```bash
immich_sql() {
  docker exec -i immich_postgres sh -c 'exec psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1'
}
immich_sql <<'SQL'
SELECT table_schema, table_name
FROM information_schema.tables
WHERE table_schema = 'public'
  AND table_type = 'BASE TABLE'
  AND (table_name IN ('asset','assets','user','users') OR table_name ILIKE '%migration%')
ORDER BY table_name;
SELECT format('SELECT %L AS table_name, count(*) AS row_count FROM %I.%I;', table_name, table_schema, table_name)
FROM information_schema.tables
WHERE table_schema = 'public'
  AND table_type = 'BASE TABLE'
  AND (table_name IN ('asset','assets','user','users') OR table_name ILIKE '%migration%')
\gexec
SQL
```

Check the discovered schema rather than assuming every migration-related table represents the same metric.

#### A2. Preserve a protected recovery set

**VM 208, same Bash session:** my actual recovery directory was `/home/izaman/.config/immich-backups/immich-app-security-20261207T022916-0500`. The following illustrates a new recovery set with a unique timestamp. The exact original dump format and contents have not been independently recovered.

```bash
cd /opt/immich
umask 077
BACKUP="$HOME/.config/immich-backups/immich-app-security-$(date +%Y%m%dT%H%M%S%z)"
install -d -m 0700 "$BACKUP"
cp -a docker-compose.yml .env "$BACKUP/"
chmod 600 "$BACKUP/.env"
docker compose config --images > "$BACKUP/original-compose-images.txt"
docker inspect --format '{{.Name}} {{.Config.Image}} {{.Image}}' \
  immich_server immich_machine_learning immich_postgres immich_redis \
  > "$BACKUP/original-container-images.txt"
cmp docker-compose.yml "$BACKUP/docker-compose.yml"
cmp .env "$BACKUP/.env"
df -h "$BACKUP"
```

A reproducible database recovery procedure uses a consistent logical dump, with global objects stored separately. Confirm successful exit codes before continuing and keep these files outside Git. Do not assume that a database dump protects the NFS library. Media recovery requires a separate backup.

```bash
docker exec immich_postgres sh -c 'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom' \
  > "$BACKUP/immich-database.dump" || exit 1
docker exec immich_postgres sh -c 'exec pg_dumpall -U "$POSTGRES_USER" --globals-only' \
  > "$BACKUP/postgresql-globals.sql" || exit 1
chmod 600 "$BACKUP/immich-database.dump" "$BACKUP/postgresql-globals.sql"
test -s "$BACKUP/immich-database.dump" || exit 1
docker exec -i immich_postgres pg_restore --list < "$BACKUP/immich-database.dump" \
  > "$BACKUP/database-archive-inventory.txt" || exit 1
(
  cd "$BACKUP" || exit 1
  sha256sum docker-compose.yml .env immich-database.dump postgresql-globals.sql > SHA256SUMS
  sha256sum -c SHA256SUMS
)
```

Archive inspection and checksums do not establish that an actual restore was tested. Preserve a compatible database recovery point for any schema-changing rollback and keep the corresponding previous application images available. The actual recovery safeguard was confirmed inactive after successful validation; its original script and unit name are not available.

#### A3. Inspect and download the patched application images

**VM 208:**

```bash
cd /opt/immich
grep -E '^(IMMICH_VERSION|UPLOAD_LOCATION|DB_DATA_LOCATION|TZ)=' .env
grep -nE '^[[:space:]]*image:' docker-compose.yml
docker inspect immich_postgres --format '{{.Config.Image}} {{.Image}}'
docker inspect immich_redis --format '{{.Config.Image}} {{.Image}}'
```

Review the [v3.4.2 release](https://github.com/immich-app/immich/releases/tag/v3.4.2) and [upgrading instructions](https://docs.immich.app/install/upgrading/). Pull the server and machine-learning builds for the intended release. Preserve any existing hardware-accelerated ML variant rather than switching it to a different variant.

```bash
docker pull ghcr.io/immich-app/immich-server:v3.4.2
docker pull ghcr.io/immich-app/immich-machine-learning:v3.4.2
SERVER_IMAGE="$(docker image inspect ghcr.io/immich-app/immich-server:v3.4.2 \
  --format '{{range .RepoDigests}}{{println .}}{{end}}' | grep '^ghcr.io/immich-app/immich-server@sha256:' | head -n 1)"
ML_IMAGE="$(docker image inspect ghcr.io/immich-app/immich-machine-learning:v3.4.2 \
  --format '{{range .RepoDigests}}{{println .}}{{end}}' | grep '^ghcr.io/immich-app/immich-machine-learning@sha256:' | head -n 1)"
printf '%s\n' "$SERVER_IMAGE" "$ML_IMAGE"
[[ "$SERVER_IMAGE" =~ ^ghcr\.io/immich-app/immich-server@sha256:[0-9a-f]{64}$ ]] || exit 1
[[ "$ML_IMAGE" =~ ^ghcr\.io/immich-app/immich-machine-learning@sha256:[0-9a-f]{64}$ ]] || exit 1
printf '%s\n' "$SERVER_IMAGE" "$ML_IMAGE" > "$BACKUP/patched-image-digests.txt"
```

I pinned both application images to immutable SHA-256 digests. The original report does not include their exact values, so no fabricated digest appears in this record.

#### A4. Adjust the existing configuration

**VM 208:**

```bash
cd /opt/immich
vim /opt/immich/docker-compose.yml
```

Change only the two application image declarations to the verified digest references. The following snippets show the intended changes, not a complete replacement Compose file:

```yaml
services:
  immich-server:
    image: ghcr.io/immich-app/immich-server@sha256:<SERVER_DIGEST>
  immich-machine-learning:
    image: ghcr.io/immich-app/immich-machine-learning@sha256:<ML_DIGEST>
```

Retain the customized PostgreSQL 17.12 image, Valkey configuration, existing volumes, health checks, networks and port bindings. Do not replace the entire file with an upstream template. The original `.env` uses `IMMICH_VERSION`; if it remains an active version setting, keep it consistent with the selected release by editing only that setting (`IMMICH_VERSION=v3.4.2`) in `vim /opt/immich/.env`. The actual `.env` edit was not independently confirmed, and explicit digest references do not require the variable for those two images. Keep its existing storage settings and credentials unchanged.

```bash
chmod 600 /opt/immich/.env
docker compose config --quiet
docker compose config --images
diff -u "$BACKUP/docker-compose.yml" docker-compose.yml
```

Review the diff locally; do not publish configuration contents containing credentials. Verify that the configured service names and digest references match the intended two application images before activation.

#### A5. Activate the upgrade

**VM 208:**

```bash
cd /opt/immich
findmnt /media/immich
docker compose up -d --no-deps immich-server immich-machine-learning
docker compose logs --tail=150 -f immich-server
```

I retained the existing database and supporting service and allowed automatic application schema migrations to complete. Exit the log viewer with `Ctrl+C` after initialization. No database-engine upgrade was needed.

#### A6. Verify the running application and data

**VM 208:**

```bash
cd /opt/immich
docker compose ps
docker inspect --format '{{.Name}}: {{.State.Status}} | {{if .State.Health}}{{.State.Health.Status}}{{else}}not-configured{{end}} | restarts={{.RestartCount}}' \
  immich_server immich_machine_learning immich_postgres immich_redis
docker exec immich_postgres postgres --version
curl -fsS http://127.0.0.1:2283/api/server/version
```

Verify the container image IDs against the pulled digest references in the same shell session:

```bash
test "$(docker inspect immich_server --format '{{.Image}}')" = "$(docker image inspect "$SERVER_IMAGE" --format '{{.Id}}')" || exit 1
test "$(docker inspect immich_machine_learning --format '{{.Image}}')" = "$(docker image inspect "$ML_IMAGE" --format '{{.Id}}')" || exit 1
docker inspect immich_server immich_machine_learning --format '{{.Name}} {{.Config.Image}}'
```

Repeat the SQL count procedure in A1 against the same tables. Verify NFS media and network exposure:

```bash
findmnt /media/immich
test -r /media/immich
docker port immich_postgres
docker inspect immich_postgres --format '{{json .HostConfig.PortBindings}}'
sudo ss -lntp 'sport = :5432'
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:2283/
curl -sS -o /dev/null -w '%{http_code}\n' https://immich.zaman-labs.dev/
```

My final verification recorded:

| Check | Before | After |
|---|---|---|
| Immich | v3.3.3 | v3.4.2 |
| Assets | 11,358 | 11,358 |
| Users | 1 | 1 |
| Database migrations | 100 | 104 (expected) |
| PostgreSQL | 17.12 | 17.12 |
| Containers | Existing stack | All 4 healthy, zero restarts |
| Application images | Mutable tags | Immutable SHA-256 digests |
| Local/public HTTP | Available | 200 / 200 |
| NFS media | Mounted | Readable |
| PostgreSQL TCP 5432 | Unpublished | Unpublished |

#### A7. Finalize recovery safeguards

**VM 208:** inspect the associated automatic recovery timer with `sudo systemctl list-timers --all --no-pager`, and verify that its exact unit is inactive after acceptance. The original unit name and timer creation/deactivation commands were not retained. I preserved the recovery set after the successful upgrade. No firewall or database-engine changes were made.

### B. Prometheus Monitoring LXC 224

**All steps in this subsection run on LXC 224 unless noted.** My [native Prometheus installation](../monitoring/prometheus-grafana-monitoring-stack.md) uses `/usr/local/bin/prometheus`, `/usr/local/bin/promtool`, `/etc/prometheus/prometheus.yml`, `/var/lib/prometheus` and `/etc/systemd/system/prometheus.service`. The service runs under its existing `prometheus` account.

#### B1. Capture the existing service and binary state

**LXC 224, root Bash shell:**

```bash
sudo -i
uname -m
/usr/local/bin/prometheus --version
/usr/local/bin/promtool --version
systemctl cat prometheus
systemctl show prometheus -p ExecStart
PID="$(systemctl show prometheus -p MainPID --value)"
readlink -f "/proc/$PID/exe"
stat -c '%a %U:%G %n' /usr/local/bin/prometheus /usr/local/bin/promtool
systemctl is-active prometheus
systemctl is-active grafana-server
curl -fsS http://127.0.0.1:9090/-/ready
df -h /root /var/lib/prometheus /tmp
```

#### B2. Create the recovery set

**LXC 224:** the actual recovery set was `/root/prometheus-security-20261207T024159-0500`. The reconstructed backup layout below separates the executable from the same-named configuration directory, avoiding a filename collision.

```bash
umask 077
BACKUP="/root/prometheus-security-$(date +%Y%m%dT%H%M%S%z)"
install -d -m 0700 "$BACKUP" "$BACKUP/bin" "$BACKUP/config"
cp -a /usr/local/bin/prometheus /usr/local/bin/promtool "$BACKUP/bin/"
cp -a /etc/prometheus "$BACKUP/config/"
cp -a /etc/systemd/system/prometheus.service "$BACKUP/"
if test -d /etc/systemd/system/prometheus.service.d; then
  cp -a /etc/systemd/system/prometheus.service.d "$BACKUP/"
fi
systemctl cat prometheus > "$BACKUP/prometheus-effective-service.txt"
stat -c '%a %u %g %n' /usr/local/bin/prometheus /usr/local/bin/promtool > "$BACKUP/binary-permissions.txt"
cmp /usr/local/bin/prometheus "$BACKUP/bin/prometheus"
cmp /usr/local/bin/promtool "$BACKUP/bin/promtool"
diff -qr /etc/prometheus "$BACKUP/config/prometheus"
(cd "$BACKUP/bin" && sha256sum prometheus promtool > SHA256SUMS && sha256sum -c SHA256SUMS)
curl -fsS http://127.0.0.1:9090/api/v1/targets > "$BACKUP/pre-upgrade-targets.json"
curl -fsS http://127.0.0.1:9090/api/v1/alerts > "$BACKUP/pre-upgrade-alerts.json"
curl -fsS http://127.0.0.1:9090/api/v1/status/buildinfo > "$BACKUP/pre-upgrade-buildinfo.json"
```

Preserve the existing TSDB and retention policy. A binary/configuration backup alone is not a complete TSDB rollback point. I used a temporary automatic rollback safeguard; the exact script and unit names are not retained, so this record does not invent them. Confirm a compatible recovery path before any future activation.

#### B3. Download and validate the official release

**LXC 224:** use the [official Prometheus 3.13.6 release](https://github.com/prometheus/prometheus/releases/tag/v3.13.6) and its published SHA-256 manifest for Linux AMD64.

```bash
WORKDIR="$(mktemp -d /tmp/prometheus-security.XXXXXX)"
cd "$WORKDIR" || exit 1
PROM_VERSION=3.13.6
ARCHIVE="prometheus-${PROM_VERSION}.linux-amd64.tar.gz"
curl -fLO "https://github.com/prometheus/prometheus/releases/download/v${PROM_VERSION}/${ARCHIVE}" || exit 1
curl -fLO "https://github.com/prometheus/prometheus/releases/download/v${PROM_VERSION}/sha256sums.txt" || exit 1
awk -v archive="$ARCHIVE" '$2 == archive || $2 == "*" archive' sha256sums.txt > "$ARCHIVE.sha256"
test "$(wc -l < "$ARCHIVE.sha256")" -eq 1 || exit 1
sha256sum -c "$ARCHIVE.sha256" || exit 1
tar -xzf "$ARCHIVE" || exit 1
cd "$WORKDIR/prometheus-${PROM_VERSION}.linux-amd64" || exit 1
./prometheus --version
./promtool --version
```

The official archive checksum passed during my upgrade.

#### B4. Validate the new release against the existing configuration

**LXC 224, extracted release directory:**

```bash
cd "$WORKDIR/prometheus-${PROM_VERSION}.linux-amd64" || exit 1
./promtool check config /etc/prometheus/prometheus.yml || exit 1
grep -A10 '^rule_files:' /etc/prometheus/prometheus.yml
```

The configuration and all 14 alerting rules passed validation. No edits to the existing configuration, alerting rules or systemd unit were necessary for the successful upgrade.

#### B5. Replace only the native binaries

**LXC 224, root shell:** after verifying recovery readiness, preserve the existing executable modes and owners and replace both binaries at their established paths.

```bash
cd "$WORKDIR/prometheus-${PROM_VERSION}.linux-amd64" || exit 1
PROM_UID="$(stat -c '%u' /usr/local/bin/prometheus)"
PROM_GID="$(stat -c '%g' /usr/local/bin/prometheus)"
PROM_MODE="$(stat -c '%a' /usr/local/bin/prometheus)"
TOOL_UID="$(stat -c '%u' /usr/local/bin/promtool)"
TOOL_GID="$(stat -c '%g' /usr/local/bin/promtool)"
TOOL_MODE="$(stat -c '%a' /usr/local/bin/promtool)"
systemctl stop prometheus
install -o "$PROM_UID" -g "$PROM_GID" -m "$PROM_MODE" prometheus /usr/local/bin/prometheus
install -o "$TOOL_UID" -g "$TOOL_GID" -m "$TOOL_MODE" promtool /usr/local/bin/promtool
/usr/local/bin/prometheus --version
/usr/local/bin/promtool --version
/usr/local/bin/promtool check config /etc/prometheus/prometheus.yml
systemctl start prometheus
```

Existing configuration, TSDB data path, retention and Grafana remain unchanged. No systemd daemon reload is necessary when the unit itself has not changed.

#### B6. Verify readiness and the active executable

**LXC 224:** wait for the API to be ready before evaluating scrape health.

```bash
for attempt in $(seq 1 60); do
  if curl -fsS --max-time 5 http://127.0.0.1:9090/-/ready; then break; fi
  sleep 5
done
curl -fsS http://127.0.0.1:9090/-/ready || exit 1
systemctl is-active prometheus
journalctl -u prometheus -n 100 --no-pager
PID="$(systemctl show prometheus -p MainPID --value)"
readlink -f "/proc/$PID/exe"
cmp "/proc/$PID/exe" /usr/local/bin/prometheus
curl -fsS http://127.0.0.1:9090/api/v1/status/buildinfo | python3 -c 'import json,sys; print(json.load(sys.stdin)["data"]["version"])'
```

The running version was 3.13.6 and readiness returned HTTP 200.

#### B7. Allow targets to settle and verify alerts

**LXC 224:**

```bash
set -o pipefail
check_targets() {
  curl -fsS --max-time 10 http://127.0.0.1:9090/api/v1/targets | python3 -c '
import json, sys
targets = json.load(sys.stdin)["data"]["activeTargets"]
up = sum(t["health"] == "up" for t in targets)
print(f"Targets up: {up}/{len(targets)}")
sys.exit(0 if up == len(targets) == 18 else 1)
'
}
for attempt in $(seq 1 30); do
  if check_targets; then break; fi
  sleep 10
done
check_targets || exit 1
curl -fsS http://127.0.0.1:9090/api/v1/alerts | python3 -c '
import json,sys
alerts=json.load(sys.stdin)["data"]["alerts"]
print("Active alerts:", len(alerts))
'
```

My final result was 18/18 scrape targets up and zero active alerts. The target count is the December 7 baseline, not a permanent requirement for an expanded monitoring inventory.

#### B8. Verify preserved configuration and Grafana

**LXC 224:**

```bash
diff -qr /etc/prometheus "$BACKUP/config/prometheus"
cmp /etc/systemd/system/prometheus.service "$BACKUP/prometheus.service"
systemctl show prometheus -p ExecStart
systemctl is-active grafana-server
curl -fsS http://127.0.0.1:3000/api/health
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:3000/api/health
```

**Personal computer:** verify the existing public Prometheus route and Cloudflare Access authentication. The unauthenticated HTTP 302 redirect was expected.

#### B9. Finalize the upgrade

**LXC 224:** verify the exact temporary recovery timer is inactive (`systemctl list-timers --all --no-pager`), preserve the recovery set, and leave the working directory (`cd /root`). No timer names or commands were inferred from the report.

| Check | Confirmed final result |
|---|---|
| Prometheus | 3.13.6 |
| Official archive checksum | Passed |
| Config and alerting rules | Valid; 14/14 rules |
| API readiness | HTTP 200 |
| Targets | 18/18 up |
| Alerts | 0 |
| Grafana health | HTTP 200 |
| Public route | HTTP 302 (Cloudflare Access) |
| Rollback safeguards | Inactive |

I retained the existing TSDB, retention settings, firewall and Grafana configuration. Both application upgrades were completed successfully.

## Finding 2 — Pending kernel activations

I activated previously installed kernels through controlled reboots. The exact reboot sequence, interface and individual commands were not retained. The following documents the standard equivalent operations, not an independently verified reboot transcript.

### 2.1. Identify running and installed kernels

**Each affected system individually:**

```bash
uname -r
uptime -s
```

**APT-based VMs (Immich 208, Ubuntu Gateway 254, Hermes 246):**

```bash
ls -lh /boot/vmlinuz-*
dpkg -l 'linux-image-*' | grep '^ii'
if test -f /var/run/reboot-required; then echo 'Reboot required'; fi
```

**Dashboard 226, Gitea 229, Alma-MGMT 252:**

```bash
rpm -q kernel-core --last
sudo grubby --default-kernel
sudo dnf needs-restarting -r
```

**Physical Proxmox host:**

```bash
pveversion -v
dpkg -l 'proxmox-kernel-*' | grep '^ii'
ls -lh /boot/vmlinuz-*
proxmox-boot-tool status
```

Compare the running kernel to the latest applicable installed kernel and configured default boot target. Verify recovery console access before any reboot, especially for the management and gateway VMs.

### 2.2. Activate guest kernels

**Each affected VM individually:** verify services and remote recovery access, then perform the controlled reboot and reconnect before proceeding to another host.

```bash
sudo systemctl --failed
sudo reboot
```

After reconnecting:

```bash
uname -r
uptime
sudo systemctl --failed
```

### 2.3. Activate the Proxmox host kernel

**Physical Proxmox host only:** review running guests, storage and startup arrangements before scheduling the host reboot. Maintain an independent recovery path because the host reboot temporarily affects all guests and remote routes.

```bash
qm list
pct list
pvesm status
systemctl --failed
for vmid in $(qm list | awk 'NR > 1 {print $1}'); do
  echo "VM $vmid"
  qm config "$vmid" | grep -E '^(onboot|startup):'
done
for ctid in $(pct list | awk 'NR > 1 {print $1}'); do
  echo "LXC $ctid"
  pct config "$ctid" | grep -E '^(onboot|startup):'
done
```

The controlled host reboot is equivalent to `sudo reboot` after confirming recovery access and guest shutdown/startup readiness. After reconnecting:

```bash
uname -r
uptime
pveversion -v
qm list
pct list
pvesm status
systemctl is-active pveproxy pvedaemon pvestatd pve-cluster
```

### 2.4. Verify dependent services

**Monitoring LXC 224:** it shares the Proxmox host kernel; it does not boot a separate kernel.

```bash
uname -r
sudo systemctl is-active prometheus grafana-server
curl -fsS http://127.0.0.1:9090/-/ready
```

**Dashboard VM 226:**

```bash
docker ps --format 'table {{.Names}}\t{{.Status}}'
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:3000/
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:3001/
```

**Immich VM 208:**

```bash
cd /opt/immich
docker compose ps
findmnt /media/immich
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:2283/
```

**Hermes Agent VM 246:**

```bash
docker ps --format 'table {{.Names}}\t{{.Status}}'
sudo systemctl --failed
```

Verify the Hermes Agent and Honcho services.

**Ubuntu Gateway VM 254:**

```bash
sudo systemctl is-active cloudflared nginx
```

Verify existing public routes.

**Gitea VM 229:**

```bash
docker ps --format 'table {{.Names}}\t{{.Status}}'
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:3000/
```

**Alma-MGMT VM 252:**

```bash
sudo systemctl is-active sshd crond chronyd firewalld qemu-guest-agent
cd ~/homelab/ansible
ansible all -m ping
ansible-playbook playbooks/check-services.yml
```

The latter commands are the existing management verification workflow, not a claim that a new Ansible transcript was captured after these reboots.

### 2.5. Verify the remaining package security state

**Each applicable host:** use the distribution's security advisory mechanisms (DNF security advisories for RPM systems and security repository/advisory classification for APT systems). `apt-get -s upgrade` lists pending upgrades but is not itself a security-only check.

```bash
# RPM-based hosts
sudo dnf updateinfo list --security --available
```

```bash
# APT-based hosts
sudo apt-get -s upgrade
```

The subsequent assessment explicitly reported the newest installed kernel active on Proxmox, Monitoring (shared host kernel), Immich, Hermes, Gateway and Dashboard. Individual final running-kernel results for Alma-MGMT and Gitea were not included in the supplied summary. I recorded the finding as resolved based on the final overall assessment, without claiming separate proof for those two guests. Dashboard's remaining advisory was then addressed below.

## Finding 3 — Remaining Fedora security advisory

**Execution target: Dashboard VM 226 ONLY.** The subsequent assessment identified one moderate advisory, `FEDORA-2026-a275b9fb03`, affecting curl and libcurl (`8.18.0-16.fc44.x86_64` reported as the pending security packages). There were 11 total pending package updates.

### 3.1. Identify the outstanding advisory

**VM 226:**

```bash
sudo dnf advisory list --security --available
sudo dnf advisory info FEDORA-2026-a275b9fb03
sudo dnf check-upgrade
rpm -q curl libcurl
```

### 3.2. Apply all available package updates

**VM 226:** this is the exact command I executed:

```bash
sudo dnf update -y && sudo dnf upgrade -y
```

### 3.3. Verify security and package update status

**VM 226:**

```bash
rpm -q curl libcurl
sudo dnf advisory list --security --available
sudo dnf check-upgrade --security
echo "Exit status: $?"
sudo dnf check-upgrade
echo "Exit status: $?"
uname -r
rpm -q kernel-core --last
sudo grubby --default-kernel
sudo dnf needs-restarting -r
echo "Exit status: $?"
```

DNF check-upgrade returns 0 when no upgrades are available and 100 when applicable upgrades are available. A reboot check must be interpreted according to the installed DNF plugin/version. My final result was zero pending security packages, zero total pending updates, kernel `7.3.7-200.fc44.x86_64` active and no reboot required.

### 3.4. Verify Dashboard applications and system services

**VM 226:**

```bash
sudo systemctl is-active docker
docker inspect --format '{{.Name}}: {{.State.Status}} | {{if .State.Health}}{{.State.Health.Status}}{{else}}not-configured{{end}}' homepage uptime-kuma
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:3000/
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:3001/
sudo systemctl --failed
```

| Check | Confirmed final result |
|---|---|
| Pending security packages | 0 |
| All pending package updates | 0 |
| Active kernel | `7.3.7-200.fc44.x86_64` |
| Reboot required | No |
| Homepage | Healthy, HTTP 200 |
| Uptime Kuma | Healthy, HTTP 302 as expected |
| Failed systemd units | 0 |

## Final state

I completed both application upgrades, reported kernel activation and resolved the remaining Fedora advisory. The final assessment closed HSH-P2-012, bringing my Zaman Labs Security Hardening Audit: Phase II tracker to **6 of 18 findings (33.3%)**, with 2 of 6 High and 4 of 10 Medium findings remediated. No Low findings were remediated at this checkpoint. Individual Alma-MGMT and Gitea kernel evidence, exact application digests and the original recovery scripts remain unavailable in this documentation; the overall closure is based on the final assessment.

References: [Immich upgrading](https://docs.immich.app/install/upgrading/), [Immich backup and restore](https://docs.immich.app/administration/backup-and-restore/), [Prometheus v3.13.6 release](https://github.com/prometheus/prometheus/releases/tag/v3.13.6), [promtool reference](https://prometheus.io/docs/prometheus/latest/command-line/promtool/).
