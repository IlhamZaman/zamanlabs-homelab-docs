# Uptime Kuma: Docker Compose Migration and Security Hardening

**Environment:** Zaman Labs | Fedora Dashboard VM 226 | December 5, 2026

**Security remediation:** HSH-P2-007 (Zaman Labs Security Hardening Audit: Phase II)

**Status:** Remediated (software vulnerability and excessive service privileges)

I migrated my existing native Uptime Kuma installation from v2.3.2 to the v2.5.13 rootless Docker image. I preserved my SQLite data, monitors, historical uptime records, existing account, and notification configuration while removing the application's dependency on my root-capable host account. I retained my existing Cloudflare Access policy and production endpoint, and kept Homepage operational throughout the migration.

> [!IMPORTANT]
> This is my completed implementation record. I keep database files, credentials, PM2 process exports and backups outside Git. I verify live paths and versions before reusing these commands.

## 1. Deployment overview

| Component | My implementation |
|---|---|
| Dashboard VM | Fedora Server, VMID 226, `192.168.1.226` |
| Previous installation | `/home/izaman/uptime-kuma`, native Node.js / PM2 |
| Previous version | `2.3.2` |
| Current image | `louislam/uptime-kuma:2.5.13-rootless` |
| Compose project | `/opt/uptime-kuma-docker/app` |
| Persistent data | `/opt/uptime-kuma-docker/app/data` |
| Database | SQLite |
| Local endpoint | `http://192.168.1.226:3001` |
| External endpoint | `https://kuma.zaman-labs.dev` |
| External authentication | Existing Cloudflare Access policy |
| Homepage | Docker Compose, port `3000` |

I reused Docker Engine and Docker Compose from my [Homepage migration](homepage-dashboard.md). The rootless image runs the application as a non-root user inside the container; it does not make the host Docker daemon rootless.

## 2. Identify my active database

I ran the following inspection commands as my normal SSH user on Dashboard VM 226, using Bash for the migration variables:

```bash
bash
pm2 list
pm2 describe uptime-kuma
KUMA_PID="$(pm2 pid uptime-kuma)"
sudo ls -l "/proc/$KUMA_PID/fd" | grep 'kuma.db'
sudo readlink -f "/proc/$KUMA_PID/cwd"
sudo find /opt /home /srv -type f -name kuma.db 2>/dev/null
```

I found two SQLite database files:

```text
/home/izaman/uptime-kuma/db/kuma.db
/home/izaman/uptime-kuma/data/kuma.db
```

I identified the live database using the running process's open file descriptors and checked its data-directory settings. I retained both directories instead of combining their contents. The exact active directory is not recorded in these notes, so I use the verified live path when setting `KUMA_DATA` rather than assuming which database is current.

```bash
KUMA_NATIVE=/home/izaman/uptime-kuma
KUMA_DOCKER=/opt/uptime-kuma-docker/app
# Set this to the verified active directory (db or data).
KUMA_DATA="/home/izaman/uptime-kuma/<active-directory>"
```

The placeholder above must be replaced before running the remaining commands. I also verified the SQLite backend, existing Docker installation, SELinux state and listening ports:

```bash
sudo docker version
sudo docker compose version
getenforce
sudo docker ps
sudo ss -lntp | grep -E ':(3000|3001)\b'
```

## 3. Prepare my Docker Compose deployment

I created a separate root-owned project directory and persistent data directory:

```bash
sudo install -d -m 0700 "$KUMA_DOCKER" "$KUMA_DOCKER/data"
sudo vim "$KUMA_DOCKER/compose.yaml"
```

I used the following Compose configuration:

```yaml
services:
  uptime-kuma:
    image: louislam/uptime-kuma:2.5.13-rootless
    container_name: uptime-kuma
    restart: unless-stopped
    ports:
      - "192.168.1.226:3001:3001"
    environment:
      TZ: America/New_York
    volumes:
      - ./data:/app/data:Z
    security_opt:
      - no-new-privileges:true
    privileged: false
    pids_limit: 256
    stop_grace_period: 60s
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"
```

I pinned the application version, bound the published port to the LAN IPv4 address, used private SELinux labeling for persistent data, restricted privilege escalation, limited processes and enabled log rotation. I did not mount the Docker socket or any unrelated host directories.

Before interrupting monitoring, I validated the Compose definition, downloaded the image and checked its runtime identity:

```bash
sudo chmod 600 "$KUMA_DOCKER/compose.yaml"
sudo docker compose --project-directory "$KUMA_DOCKER" config --quiet
sudo docker compose --project-directory "$KUMA_DOCKER" pull
sudo docker run --rm --entrypoint id louislam/uptime-kuma:2.5.13-rootless
```

The rootless image uses UID/GID `1000:1000` for persistent data.

## 4. Preserve my native installation and both databases

I reviewed my existing monitors, notification settings and recovery prerequisites before the cutover. I checked available storage and symbolic links and created a protected backup location:

```bash
BACKUP="/root/uptime-kuma-backups/$(date +%F_%H%M%S)"
sudo install -d -m 0700 "$BACKUP"
sudo du -sh "$KUMA_NATIVE/db" "$KUMA_NATIVE/data"
df -h /root /opt /home
sudo find "$KUMA_NATIVE/db" "$KUMA_NATIVE/data" -type l -ls
pm2 describe uptime-kuma | sudo tee "$BACKUP/pm2-process.txt" >/dev/null
sudo chmod 600 "$BACKUP/pm2-process.txt"
if test -f "$HOME/.pm2/dump.pm2"; then
  sudo cp -a "$HOME/.pm2/dump.pm2" "$BACKUP/"
  sudo chmod 600 "$BACKUP/dump.pm2"
fi
```

I stopped only Uptime Kuma, checked that its listener was released, and copied both data directories while the application was stopped. This kept the SQLite database and its companion files consistent without running two monitoring instances at once.

```bash
pm2 stop uptime-kuma
pm2 list
sudo ss -lntp | grep ':3001\b'
sudo cp -a "$KUMA_NATIVE/db" "$BACKUP/db"
sudo cp -a "$KUMA_NATIVE/data" "$BACKUP/data"
printf '%s\n' "$KUMA_DATA" | sudo tee "$BACKUP/active-data-directory.txt" >/dev/null
sudo diff -qr "$KUMA_NATIVE/db" "$BACKUP/db"
sudo diff -qr "$KUMA_NATIVE/data" "$BACKUP/data"
```

I retained the original native application and both original database directories. My backup and PM2 export contain sensitive application material and remain outside this repository.

## 5. Migrate the verified active data

I selected the backup corresponding to the active directory identified earlier, confirmed the new data directory was empty and copied the complete data directory. I did not merge the two SQLite databases.

```bash
ACTIVE_BACKUP="$BACKUP/$(basename "$KUMA_DATA")"
sudo test -f "$ACTIVE_BACKUP/kuma.db"
sudo ls -la "$KUMA_DOCKER/data"
sudo cp -a "$ACTIVE_BACKUP/." "$KUMA_DOCKER/data/"
sudo diff -qr "$ACTIVE_BACKUP" "$KUMA_DOCKER/data"
```

I checked SQLite integrity and compared the monitor, notification and account counts with my existing dashboard before starting the new container:

```bash
sudo python3 - "$KUMA_DOCKER/data/kuma.db" <<'PY'
import sqlite3
import sys
from pathlib import Path

path = Path(sys.argv[1]).resolve()
with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
    result = db.execute("PRAGMA quick_check").fetchall()
    print("Integrity check:", result)
    if result != [("ok",)]:
        raise SystemExit("Database integrity check failed")
    tables = {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )}
    for table in ("monitor", "notification", "user"):
        if table in tables:
            print(table, db.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
    if "monitor" in tables:
        columns = {row[1] for row in db.execute("PRAGMA table_info(monitor)")}
        if "active" in columns:
            print("Active monitors:", db.execute(
                "SELECT COUNT(*) FROM monitor WHERE active=1"
            ).fetchone()[0])
PY
```

I applied the image's expected numeric ownership and restricted data permissions only on the migrated copy:

```bash
sudo chown -R 1000:1000 "$KUMA_DOCKER/data"
sudo chmod -R u=rwX,go= "$KUMA_DOCKER/data"
sudo stat -c '%a %u:%g %n' "$KUMA_DOCKER/data" "$KUMA_DOCKER/data/kuma.db"
```

The root-owned parent directory restricts host-user traversal. The migrated database uses mode `0600`; the data directory uses mode `0700`.

## 6. Start and validate Uptime Kuma

I launched the new container on the existing production port:

```bash
sudo docker compose --project-directory "$KUMA_DOCKER" up -d
sudo docker compose --project-directory "$KUMA_DOCKER" ps
sudo docker logs --tail 100 uptime-kuma
sudo ss -lntp | grep -E ':(3000|3001)\b'
curl -sI http://192.168.1.226:3001
sudo docker inspect uptime-kuma \
  --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}'
```

I confirmed the original dashboard, login, monitors, uptime history and existing notification settings were preserved. I retained the existing Cloudflare Tunnel origin (`http://192.168.1.226:3001`) and Access policy. My monitoring endpoints continue to use the appropriate LAN addresses rather than assuming a container shares the host loopback interface.

My existing [Gitea monitoring configuration](../applications/gitea/gitea-rocky-linux-docker-cloudflare-tunnel.md#14-integrate-uptime-kuma) remains documented alongside the application deployment. Homepage, Prometheus and Grafana remained operational.

## 7. Remove the native PM2 startup entry

After validating the Docker deployment, I removed the old Uptime Kuma process entry from my normal user's PM2 list and saved the configuration:

```bash
pm2 delete uptime-kuma
pm2 save --force
pm2 list
```

I retained the native application files and original databases separately from the upgraded Docker data. The Docker container now owns the production listener and uses the `unless-stopped` restart policy.

## 8. Verify security controls

I checked the running image, process identity, privileges, mounts, SELinux and restart configuration:

```bash
sudo docker inspect uptime-kuma --format '{{.Config.Image}}'
sudo docker exec uptime-kuma id
sudo docker top uptime-kuma -eo pid,user,group,args
sudo docker inspect uptime-kuma --format '{{.HostConfig.Privileged}}'
sudo docker inspect uptime-kuma --format '{{json .HostConfig.SecurityOpt}}'
sudo docker inspect uptime-kuma --format '{{range .Mounts}}{{println .Source "->" .Destination}}{{end}}'
getenforce
sudo ls -Zd "$KUMA_DOCKER/data"
sudo docker inspect uptime-kuma --format '{{.ProcessLabel}}'
sudo stat -c '%a %u:%g %n' "$KUMA_DOCKER" "$KUMA_DOCKER/data" "$KUMA_DOCKER/data/kuma.db"
sudo docker inspect uptime-kuma --format '{{.HostConfig.RestartPolicy.Name}}'
sudo systemctl is-enabled docker
sudo docker ps --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'
```

The expected application UID is `1000`, the container is not privileged, and `no-new-privileges` is enabled. The persistent data bind mount points to `/app/data`, without a Docker socket mount. The image's non-root user is isolated from host sudo configuration; matching numeric UIDs do not themselves grant host administrative rights.

## 9. Remediation result

| Control | Before | After |
|---|---|---|
| Uptime Kuma | `2.3.2` | `2.5.13-rootless` |
| Deployment | Native PM2 | Docker Compose |
| Application execution | Root-capable host account | Non-root container process |
| Reported software vulnerability | Affected release | Patched release |
| Privilege escalation | Unrestricted host sudo available | Container privilege escalation restricted |
| Active database | Broad file permissions | Restricted persistent data permissions |
| Original database directories | Native files | Both retained and backed up |
| Public endpoint | Cloudflare Access | Preserved |
| Monitoring and historical data | Existing | Preserved |

I completed the software and service-privilege remediation on December 5, 2026. This record covers the implemented controls, not independent verification of every audit recommendation. My Phase II remediation tracker counts this as the third finding addressed, following HSH-P2-001 and HSH-P2-002.

## References

- [Uptime Kuma releases](https://github.com/louislam/uptime-kuma/releases)
- [Uptime Kuma Docker installation](https://github.com/louislam/uptime-kuma/wiki/Installation)
- [Homepage migration](homepage-dashboard.md)
- [Zaman Labs security documentation](../security/README.md)
