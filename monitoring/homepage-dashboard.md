# Homepage Dashboard: Docker Compose Migration and Security Hardening

**Environment:** Zaman Labs | Fedora Dashboard VM 226 | December 5, 2026

**Status:** Implemented and validated

**Security remediation:** HSH-P2-001 (Zaman Labs Security Hardening Audit: Phase II)

I migrated my native Homepage installation from v1.13.2 to v2.9.1 using Docker Compose. I preserved my existing YAML configuration, dashboard appearance, bookmarks, widgets, and custom assets while keeping Uptime Kuma running on the same VM. I secured external access through my existing Cloudflare Access application and replaced the full-administrator TrueNAS credential with a dedicated, expiring read-only API key.

> [!IMPORTANT]
> This is my completed implementation record. I keep real configuration files, API credentials, and backups outside Git. I use placeholders in public examples and verify live paths and versions before reusing these commands.

## 1. Deployment overview

| Component | My implementation |
|---|---|
| Dashboard VM | Fedora Linux, VMID 226, `192.168.1.226` |
| Homepage | `ghcr.io/gethomepage/homepage:v2.9.1` |
| Original native application | `/opt/homepage/app` (retained, service disabled) |
| Docker application directory | `/opt/homepage-docker/app` |
| Homepage production endpoint | `http://192.168.1.226:3000` |
| Homepage external endpoint | `https://homepage.zaman-labs.dev` |
| External authentication | Cloudflare Access |
| Uptime Kuma | Native service at the time of this migration, port `3001`; subsequently [migrated to Docker Compose](uptime-kuma.md) |
| TrueNAS integration | HTTPS, v2 widget, read-only API key |

Homepage is my service portal. Uptime Kuma remains responsible for availability monitoring; Prometheus and Grafana provide metrics and observability.

## 2. Secure the existing Cloudflare Access application

Before migrating, I opened the [Cloudflare One dashboard](https://one.dash.cloudflare.com/) and navigated to **Access controls → Policies**. I created `Homepage - Authorized Access` with action **Allow**, an **Emails** Include rule for my authorized identity, and a 24-hour session duration. Under **Access controls → Applications**, I attached this policy to the existing Homepage application, removed its previous Bypass policy, and saved the configuration. I retained the existing Ubuntu Gateway tunnel and hostname.

I checked the public hostname from an unauthenticated browser session and then authenticated using my authorized identity. External requests now require Cloudflare Access before reaching Homepage.

```bash
curl -sI https://homepage.zaman-labs.dev
```

## 3. Inspect and back up my native installation

On the Dashboard VM, I identified the native systemd service, its configuration and environment files, and the existing listener ports.

```bash
cat /etc/os-release
sudo systemctl show homepage.service \
  -p User -p Group -p WorkingDirectory -p FragmentPath \
  -p EnvironmentFiles -p MainPID
sudo ss -lntp | grep -E ':(3000|3001|3100)\b'
getenforce
```

I kept a protected copy of the YAML files, environment file, systemd unit, and custom assets, and retained the original application for recovery.

```bash
HP_UNIT=homepage.service
HP_APP=/opt/homepage/app
HP_CONFIG="$HP_APP/config"
HP_ENV=/etc/homepage/homepage.env
BACKUP="/root/homepage-backups/$(date +%F_%H%M%S)"

sudo test -f "$HP_CONFIG/services.yaml"
sudo test -f "$HP_ENV"
sudo find "$HP_CONFIG" -type l -ls
sudo install -d -m 0700 "$BACKUP"
sudo cp -a "$HP_CONFIG" "$BACKUP/config"
sudo cp -a "$HP_ENV" "$BACKUP/homepage.env"
sudo systemctl cat "$HP_UNIT" | sudo tee "$BACKUP/homepage.service" >/dev/null
sudo chmod 600 "$BACKUP/homepage.env" "$BACKUP/homepage.service"

for folder in icons images; do
  if sudo test -d "$HP_APP/public/$folder"; then
    sudo cp -a "$HP_APP/public/$folder" "$BACKUP/"
  fi
done

sudo diff -qr "$HP_CONFIG" "$BACKUP/config"
sudo cmp "$HP_ENV" "$BACKUP/homepage.env"
```

I checked the existing Proxmox backup before continuing. The protected backup stays on the VM, outside this repository.

## 4. Prepare Docker Engine and Compose

I used Docker Engine and the Compose plugin on Fedora, with the official Docker repository. I verified that Docker was operational and that the existing native services remained available.

```bash
sudo dnf install dnf-plugins-core
sudo dnf config-manager addrepo \
  --from-repofile https://download.docker.com/linux/fedora/docker-ce.repo
sudo dnf install docker-ce docker-ce-cli containerd.io \
  docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
sudo docker version
sudo docker compose version
```

I retained the existing host security controls and used `sudo docker` for administration.

## 5. Prepare my parallel Docker application

I created a dedicated service identity and a separate application directory so the copied configuration would not overwrite the original deployment.

```bash
getent passwd homepage-docker >/dev/null || \
  sudo useradd --system --user-group --no-create-home \
    --shell /usr/sbin/nologin homepage-docker

HP_DOCKER=/opt/homepage-docker/app
sudo install -d -m 0700 /opt/homepage-docker "$HP_DOCKER"
sudo install -d -m 0700 \
  "$HP_DOCKER/config" "$HP_DOCKER/icons" "$HP_DOCKER/images"
sudo cp -a "$BACKUP/config/." "$HP_DOCKER/config/"

for folder in icons images; do
  if sudo test -d "$BACKUP/$folder"; then
    sudo cp -a "$BACKUP/$folder/." "$HP_DOCKER/$folder/"
  fi
done

sudo diff -qr "$BACKUP/config" "$HP_DOCKER/config"
sudo chown -R homepage-docker:homepage-docker \
  "$HP_DOCKER/config" "$HP_DOCKER/icons" "$HP_DOCKER/images"
sudo chmod -R u=rwX,go= \
  "$HP_DOCKER/config" "$HP_DOCKER/icons" "$HP_DOCKER/images"

sudo sh -c '
  umask 077
  printf "PUID=%s\nPGID=%s\n" \
    "$(id -u homepage-docker)" "$(id -g homepage-docker)" \
    > /opt/homepage-docker/app/.env
'
```

My application directory is organized as follows:

```text
/opt/homepage-docker/app/
├── compose.yaml
├── .env             # numeric PUID and PGID
├── homepage.env     # protected credentials; not tracked in Git
├── config/
├── icons/
└── images/
```

## 6. Migrate my environment variables

I copied the existing `HOMEPAGE_VAR_` values from the running native service into the new protected environment file without printing their contents.

```bash
HP_PID="$(sudo systemctl show homepage.service -p MainPID --value)"
sudo python3 - "$HP_PID" <<'PYTHON'
import os
import sys

pid = int(sys.argv[1])
if pid <= 1:
    raise SystemExit("Homepage is not running")
with open(f"/proc/{pid}/environ", "rb") as f:
    entries = f.read().split(b"\0")
variables = [entry for entry in entries if entry.startswith(b"HOMEPAGE_VAR_")]
if not variables or any(b"\n" in v or b"\r" in v for v in variables):
    raise SystemExit("Review environment variable format before migration")
fd = os.open("/opt/homepage-docker/app/homepage.env",
             os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "wb") as f:
    f.write(b"\n".join(variables) + b"\n")
print(f"Migrated {len(variables)} environment variables")
PYTHON

sudo grep -q '^HOMEPAGE_VAR_TRUENAS_KEY=' \
  /opt/homepage-docker/app/homepage.env
sudo cut -d= -f1 /opt/homepage-docker/app/homepage.env
```

I used the raw Compose environment-file format to preserve literal values. My actual API keys remain in the root-owned environment file with mode `0600`.

## 7. Replace the privileged TrueNAS API credential

In my TrueNAS management interface, I navigated to **Credentials → Users** and created a dedicated monitoring user, `homepage_monitor`, with the **Readonly Admin** role. I granted TrueNAS access without SMB, SSH, shell, or sudo privileges.

I generated a user-linked API key named `homepage-monitoring` through the API key management interface, associated it with the monitoring user, and set a 90-day expiration. I stored the new key only in my protected Docker environment file:

```bash
sudo vim /opt/homepage-docker/app/homepage.env
sudo chmod 600 /opt/homepage-docker/app/homepage.env
sudo stat -c '%a %U:%G %n' /opt/homepage-docker/app/homepage.env
```

The variable is `HOMEPAGE_VAR_TRUENAS_KEY`. I retained my TrueNAS v2 widget configuration and used HTTPS for the API connection. The key reference in the YAML remains a variable, never a literal secret:

```yaml
widget:
  type: truenas
  url: https://YOUR-TRUENAS-IP
  version: 2
  key: "{{HOMEPAGE_VAR_TRUENAS_KEY}}"
  enablePools: true
  nasType: scale
```

I revoked the previous full-administrator Homepage key after confirming its replacement. I use the new read-only credential for storage health and pool information.

## 8. Deploy Homepage with Docker Compose

I created `/opt/homepage-docker/app/compose.yaml` with a pinned image version, dedicated UID/GID, persistent configuration, SELinux-labeled mounts, and restricted container privileges. For parallel testing I initially bound the container to `127.0.0.1:3100:3000`.

The following is my final production Compose definition (the test binding was replaced with the production binding in section 10):

```yaml
services:
  homepage:
    image: ghcr.io/gethomepage/homepage:v2.9.1
    container_name: homepage
    restart: unless-stopped
    ports:
      - "192.168.1.226:3000:3000"
    env_file:
      - path: ./homepage.env
        format: raw
    environment:
      PUID: "${PUID}"
      PGID: "${PGID}"
      HOMEPAGE_CONFIG_DIR: /app/config
      HOMEPAGE_ALLOWED_HOSTS: "localhost:3100,127.0.0.1:3100,homepage.zaman-labs.dev,192.168.1.226:3000"
      LOG_TARGETS: both
    volumes:
      - ./config:/app/config:Z
      - ./icons:/app/public/icons:ro,Z
      - ./images:/app/public/images:ro,Z
    security_opt:
      - no-new-privileges:true
    privileged: false
    pids_limit: 256
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"
```

I kept the Compose file protected and validated the configuration without printing resolved credentials. With the loopback test binding in place, I pulled and started the image:

```bash
sudo chmod 600 /opt/homepage-docker/app/compose.yaml
sudo docker compose --project-directory /opt/homepage-docker/app config --quiet
sudo docker compose --project-directory /opt/homepage-docker/app pull
sudo docker compose --project-directory /opt/homepage-docker/app up -d
sudo docker compose --project-directory /opt/homepage-docker/app ps
sudo ss -lntp | grep -E ':(3000|3001|3100)\b'
curl -fsS http://127.0.0.1:3100/api/healthcheck
```

## 9. Validate my migrated dashboard

I tested the parallel deployment privately before switching the production listener. I verified the existing service groups, bookmarks, custom assets, layout, Proxmox widget, TrueNAS widget, monitoring integrations, and service links. My original Homepage and Uptime Kuma continued running during testing.

| Test listener | Purpose |
|---|---|
| `3000` | Existing native Homepage |
| `3001` | Existing native Uptime Kuma |
| `127.0.0.1:3100` | Parallel Docker Homepage |

## 10. Switch production to Docker

After testing, I changed the Compose port mapping from `127.0.0.1:3100:3000` to `192.168.1.226:3000:3000`, as shown in section 8. I retained the same Cloudflare Tunnel origin (`http://192.168.1.226:3000`) and public hostname.

```bash
sudo vim /opt/homepage-docker/app/compose.yaml
sudo docker compose --project-directory /opt/homepage-docker/app config --quiet
sudo systemctl stop homepage.service
sudo ss -lntp | grep ':3000\b'
sudo docker compose --project-directory /opt/homepage-docker/app up -d --force-recreate
sudo docker compose --project-directory /opt/homepage-docker/app ps
curl -fsS http://192.168.1.226:3000/api/healthcheck
```

I verified the dashboard through Cloudflare Access, including its read-only TrueNAS integration. Once production was healthy, I disabled the old native service while retaining the original application and protected backup.

```bash
sudo systemctl disable homepage.service
sudo systemctl is-enabled homepage.service
sudo systemctl is-enabled docker
sudo docker inspect homepage --format '{{.HostConfig.RestartPolicy.Name}}'
```

## 11. Verify the completed hardening

```bash
sudo docker inspect homepage --format '{{.Config.Image}}'
sudo docker inspect homepage --format 'Privileged: {{.HostConfig.Privileged}}'
sudo docker inspect homepage --format '{{json .HostConfig.SecurityOpt}}'
sudo docker inspect homepage --format '{{range .Mounts}}{{println .Source "->" .Destination}}{{end}}'
sudo docker top homepage -eo pid,user,group,args
sudo stat -c '%a %U:%G %n' /opt/homepage-docker/app/homepage.env
sudo ss -lntp | grep ':3001\b'
```

I checked the container image, application process identity, bind mounts, restart policy, privilege settings, credential file permissions, and Uptime Kuma listener. I also verified that my previous TrueNAS administrator key was revoked, my monitoring key was active, and external requests still required Cloudflare Access.

## 12. Maintain my dashboard configuration

I preserved my existing dashboard files rather than recreating the layout. I now manage the configuration under `/opt/homepage-docker/app/config/`.

| File | Purpose |
|---|---|
| `settings.yaml` | Appearance, layout, and background |
| `services.yaml` | Service cards and service widgets |
| `widgets.yaml` | Top-level information widgets |
| `bookmarks.yaml` | Bookmark groups and links |
| `custom.css`, `custom.js` | Custom dashboard styling and behavior, where present |
| `images/`, `icons/` | Custom assets mounted into the container's public directory |

I retained my dark slate theme, blue-hour background, frosted cards, service groups, and existing widgets. The following appearance example is preserved from my original documentation; my copied live files remain the source of truth.

```yaml
title: Zaman Labs
theme: dark
color: slate
headerStyle: clean
statusStyle: dot
target: _blank

background:
  image: /images/bluehour.jpg
  blur: lg
  opacity: 65

cardBlur: sm
hideVersion: true

layout:
  System:
    style: row
    columns: 1

  Monitoring:
    style: row
    columns: 2

  Entertainment:
    style: row
    columns: 2

  Infrastructure:
    style: row
    columns: 2

  Network:
    style: row
    columns: 3

  Links:
    style: row
    columns: 2
```

My Proxmox service widget uses a dedicated read-only API token with `PVEAuditor` permissions. I retain the widget under the System group in `services.yaml`, alongside the other service integrations. The following is a redacted example of my original service layout, updated for the read-only TrueNAS widget. I keep real credentials out of Git.

```yaml
- System:
    - Proxmox VE:
        icon: proxmox.png
        href: https://YOUR-PROXMOX-IP:8006
        description: Main virtualization host
        widget:
          type: proxmox
          url: https://YOUR-PROXMOX-IP:8006
          username: api@pam!homepage
          password: YOUR_TOKEN_SECRET
          node: pve
          fields:
            - vms
            - lxc
            - resources.cpu
            - resources.mem

- Monitoring:
    - Uptime Kuma:
        icon: uptime-kuma.png
        href: http://YOUR-FEDORA-VM-IP:3001
        description: Monitoring dashboard
        ping: http://YOUR-FEDORA-VM-IP:3001

    - Homepage:
        icon: homepage.png
        href: http://YOUR-FEDORA-VM-IP:3000
        description: Homelab dashboard
        ping: http://YOUR-FEDORA-VM-IP:3000

- Entertainment:
    - Jellyfin:
        icon: jellyfin.png
        href: http://YOUR-JELLYFIN-IP:8096
        description: Movies and shows
        ping: http://YOUR-JELLYFIN-IP:8096

    - Minecraft Server:
        icon: minecraft.png
        href: http://YOUR-MC-SERVER-IP
        description: Game server

- Infrastructure:
    - TrueNAS:
        icon: truenas.png
        href: https://YOUR-TRUENAS-IP
        description: NAS storage
        widget:
          type: truenas
          url: https://YOUR-TRUENAS-IP
          version: 2
          key: "{{HOMEPAGE_VAR_TRUENAS_KEY}}"
          enablePools: true
          nasType: scale

    - Alma Management:
        icon: almalinux.png
        href: http://YOUR-ALMA-IP
        description: Terraform and Ansible VM

- Network:
    - Technitium DNS:
        icon: technitium.png
        href: http://YOUR-TECHNITIUM-IP:5380
        description: DNS and ad blocking
        ping: http://YOUR-TECHNITIUM-IP:5380

    - Cloudflare Zero Trust:
        icon: cloudflare.png
        href: https://one.dash.cloudflare.com
        description: Tunnel and Access policies

    - Router:
        icon: router.png
        href: http://YOUR-ROUTER-IP
        description: Home router

- Links:
    - GitHub:
        icon: github.png
        href: https://github.com
        description: Code and projects

    - Cloudflare Dashboard:
        icon: cloudflare.png
        href: https://dash.cloudflare.com
        description: DNS and domain dashboard
```

My top-level information widgets include date/time and weather; service-specific widgets remain in `services.yaml`.

I edit the copied configuration directly and restart the Compose service when needed:

```bash
sudo vim /opt/homepage-docker/app/config/services.yaml
sudo docker compose --project-directory /opt/homepage-docker/app restart homepage
```

## 13. Current security posture

| Control | My implemented state |
|---|---|
| Homepage version | v2.9.1, pinned container release |
| External authentication | Cloudflare Access restricted to my authorized identity |
| TrueNAS API key | Dedicated read-only, expiring key; previous administrator key revoked |
| Application isolation | Docker Compose, dedicated UID/GID, no privileged mode |
| Privilege escalation | `no-new-privileges:true` |
| Docker socket | Not mounted |
| Configuration | Preserved in persistent bind mounts |
| Original native service | Disabled; original installation retained |
| Uptime Kuma | Unchanged |

I consider HSH-P2-001 remediated. This also addresses the Homepage-specific portions of HSH-P2-013 and HSH-P2-014. Cloudflare Access protects external requests through the tunnel; direct LAN access remains within my existing network trust boundary.

Related documentation: [system overview](../architecture/system-overview.md), [monitoring stack](prometheus-grafana-monitoring-stack.md), [Uptime Kuma](uptime-kuma.md), and [security hardening](../security/README.md).

## 14. December 24, 2026 update

I kept my deployment notes above. I later moved the Proxmox widget credential into a [read-only file mount and rotated the token](homepage-proxmox-token.md). I use that procedure when recovering the widget.
