# Gitea on Rocky Linux with Docker and Cloudflare Tunnel

**Deployment date:** November 30, 2026

**Monitoring integration:** November 30, 2026

> [!IMPORTANT]
> This is my completed deployment record. I pinned the Gitea version used during installation. Review versions, paths, addresses, and commands against the live environment before reproducing the deployment. Account credentials, access tokens, recovery codes, and tunnel secrets are not included.

## 1. Goal and deployment architecture

I deployed Gitea as a dedicated self-hosted Git service in my Zaman Labs homelab. I wanted private repository hosting, direct access from my local network, and remote HTTPS access through my existing Ubuntu Gateway Cloudflare Tunnel. I used Docker Compose and SQLite to keep the deployment lightweight and easy to maintain.

| Component | Configuration |
|---|---|
| Proxmox VMID | `229` |
| Hostname | `rocky-gitea` |
| Operating system | Rocky Linux 9.9 |
| IPv4 address | `192.168.1.229` |
| Gitea version at deployment | `28.4.0` |
| Container runtime | Docker Engine and Docker Compose |
| Database | SQLite3 |
| Installation directory | `/opt/gitea` |
| Persistent data | `/opt/gitea/data` |
| Application port | `3000/TCP` |
| LAN URL | `http://192.168.1.229:3000` |
| Remote URL | `https://git.zaman-labs.dev` |
| Tunnel connector | Ubuntu Gateway, VMID `254` |
| Tunnel management | Cloudflare dashboard |
| Authentication | Native Gitea authentication |
| Repository visibility | Private by default |
| Host metrics | Node Exporter on `9100/TCP` |
| Application metrics | Authenticated `/metrics` on `3000/TCP` |
| Monitoring collector | Debian LXC 224 (`192.168.1.224`) |
| Grafana dashboard | `Gitea \| Zaman Labs` |

```mermaid
flowchart TD
    Remote[Remote browser or Git client] -->|HTTPS| CF[Cloudflare Edge]
    CF -->|Encrypted tunnel| GW[Ubuntu Gateway VM 254]
    GW -->|HTTP 3000| Gitea[Gitea Docker container on VM 229]
    LAN[LAN browser or Git client] -->|HTTP 3000| Gitea
    Gitea --> Data[Persistent data and SQLite]
    MON[Prometheus / Grafana LXC 224] -->|Authenticated metrics 3000| Gitea
    MON -->|Host metrics 9100| NE[Node Exporter on VM 229]
```

The Cloudflare connector routes requests directly to Gitea's published HTTP port on the LAN. External HTTPS is handled by Cloudflare. LAN clients can connect to the VM directly without depending on Cloudflare or Internet connectivity. Gitea does not require a new router port forward.

## 2. Prepare Rocky Linux

I started with the existing Rocky Linux VM, whose VMID and IP address both end in `229`. I updated the operating system and installed the required utilities:

```bash
sudo dnf upgrade --refresh -y
sudo dnf install -y vim curl git firewalld dnf-plugins-core
```

I verified the hostname and static IPv4 address:

```bash
hostnamectl
ip -br addr
```

The configured hostname is `rocky-gitea`. I set the VM's timezone to match my infrastructure and enabled the host firewall:

```bash
sudo timedatectl set-timezone America/New_York
sudo systemctl enable --now firewalld
getenforce
```

I kept SELinux enforcing. The Docker data volume uses SELinux relabeling rather than disabling SELinux.

## 3. Install Docker Engine and Docker Compose

I added the official Docker repository for Rocky Linux and installed the engine, CLI, container runtime, Buildx, and Compose plugin:

```bash
sudo dnf config-manager --add-repo \
  https://download.docker.com/linux/rocky/docker-ce.repo

sudo dnf install -y \
  docker-ce \
  docker-ce-cli \
  containerd.io \
  docker-buildx-plugin \
  docker-compose-plugin

sudo systemctl enable --now docker
sudo systemctl enable --now containerd
```

I added my regular administrative user to the Docker group so I could manage containers without prefixing every command with `sudo`:

```bash
sudo usermod -a -G docker $(whoami)
newgrp docker
groups
```

I verified Docker and Compose with:

```bash
docker --version
docker compose version
docker run --rm hello-world
```

> [!CAUTION]
> Docker group membership grants effectively root-level control of the VM. I only use this membership for trusted administration.

## 4. Create persistent storage

I created a dedicated application directory and configured ownership for the Compose file and the container's data directory:

```bash
sudo mkdir -p /opt/gitea/data
sudo chown "$(id -u):$(id -g)" /opt/gitea
sudo chown 1000:1000 /opt/gitea/data
sudo chmod 750 /opt/gitea/data
cd /opt/gitea
```

The persistent layout is:

```text
/opt/gitea/
├── compose.yaml
└── data/
    ├── git/
    │   └── repositories/
    └── gitea/
        ├── conf/
        │   └── app.ini
        └── gitea.db
```

The database, application configuration, and repositories remain on the VM when I recreate or upgrade the container.

## 5. Configure Docker Compose

I created `/opt/gitea/compose.yaml` using Vim:

```bash
vim /opt/gitea/compose.yaml
```

This is the Compose configuration from my deployment:

```yaml
services:
  gitea:
    image: docker.gitea.com/gitea:28.4.0
    container_name: gitea
    hostname: gitea
    restart: unless-stopped

    environment:
      USER_UID: "1000"
      USER_GID: "1000"
      TZ: "America/New_York"

      # Application
      GITEA__DEFAULT__APP_NAME: "Zaman Labs | Gitea"

      # Database
      GITEA__database__DB_TYPE: sqlite3
      GITEA__database__PATH: /data/gitea/gitea.db

      # Web server
      GITEA__server__DOMAIN: git.zaman-labs.dev
      GITEA__server__ROOT_URL: https://git.zaman-labs.dev/
      GITEA__server__LOCAL_ROOT_URL: http://localhost:3000/
      GITEA__server__PUBLIC_URL_DETECTION: auto
      GITEA__server__HTTP_PORT: "3000"
      GITEA__server__PROTOCOL: http
      GITEA__server__DISABLE_SSH: "true"
      GITEA__server__LFS_START_SERVER: "true"

      # Security
      GITEA__security__INSTALL_LOCK: "true"
      GITEA__service__DISABLE_REGISTRATION: "true"
      GITEA__service__REQUIRE_SIGNIN_VIEW: "true"

      # Allow local HTTP and remote HTTPS
      GITEA__session__COOKIE_SECURE: "false"
      GITEA__session__SAME_SITE: lax

      # Repository configuration
      GITEA__repository__DEFAULT_PRIVATE: private

    volumes:
      - ./data:/data:Z

    ports:
      - "192.168.1.229:3000:3000"

    networks:
      - gitea

    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"

networks:
  gitea:
    driver: bridge
```

I pinned the container image instead of using a floating tag. The restart policy allows Docker to start the service automatically after a reboot. The `:Z` volume option supplies the appropriate SELinux labeling, and log rotation prevents unbounded growth of container logs.

I configured the external HTTPS URL as the canonical URL and enabled automatic public URL detection for direct LAN access. I locked the installation wizard, disabled open registration, required authentication to browse Gitea, and made new repositories private by default. Git operations use HTTP/HTTPS rather than Gitea's SSH service.

> [!WARNING]
> Direct LAN HTTP traffic and the Gateway-to-Gitea HTTP hop are unencrypted. I set `COOKIE_SECURE` to `false` specifically to support local HTTP authentication. I prefer the external HTTPS endpoint for sensitive operations. Docker's published port is reachable from permitted LAN networks; enabling firewalld alone is not a guarantee that published container ports are restricted.

## 6. Start and validate Gitea

I validated the Compose file, downloaded the pinned image, and started the container:

```bash
cd /opt/gitea
docker compose config -q
docker compose pull
docker compose up -d
docker compose ps
docker compose logs -f gitea
```

I used `Ctrl+C` to leave the log viewer without stopping the container, then verified the version and local health endpoint:

```bash
docker exec -u git gitea gitea --version
curl -fsS http://192.168.1.229:3000/api/healthz
sudo ss -tlnp | grep 3000
```

I verified that the web UI was reachable at `http://192.168.1.229:3000`. The local endpoint is also available to reachable LAN devices.

## 7. Create the initial administrator

I created the administrator from the Gitea CLI because the installation wizard was locked. The account identifiers below are placeholders, not my actual credentials.

```bash
docker exec -it -u git gitea \
  gitea admin user create \
  --username ADMIN_USERNAME \
  --email ADMIN_EMAIL \
  --random-password \
  --random-password-length 32 \
  --admin \
  --must-change-password=true
```

I stored the generated password securely and checked that the account existed:

```bash
docker exec -u git gitea gitea admin user list
```

The generated password and actual account details are not recorded in this repository.

## 8. Verify Ubuntu Gateway connectivity

Before publishing Gitea, I checked that the existing Ubuntu Gateway could reach the application over the LAN. From the Gateway VM:

```bash
curl -I http://192.168.1.229:3000/
curl -fsS http://192.168.1.229:3000/api/healthz
sudo systemctl status cloudflared --no-pager
```

I reused the existing running `cloudflared` connector on VMID `254`.

## 9. Publish Gitea through Cloudflare Tunnel

My tunnel is dashboard-managed. In the [Cloudflare Zero Trust dashboard](https://one.dash.cloudflare.com/), I opened the existing Ubuntu Gateway tunnel, navigated to its published application routes, and added the following route:

| Field | Value |
|---|---|
| Subdomain | `git` |
| Domain | `zaman-labs.dev` |
| Path | Blank |
| Service type | HTTP |
| Origin URL | `192.168.1.229:3000` |
| Public hostname | `git.zaman-labs.dev` |

The resulting public endpoint is `https://git.zaman-labs.dev`. Cloudflare handles HTTPS externally, while `cloudflared` forwards requests to the LAN origin over HTTP.

I checked the zone's DNS records for the proxied `git` CNAME targeting the existing tunnel. The actual tunnel identifier is omitted from this documentation.

## 10. Configure the Cloudflare cache bypass rule

In the standard Cloudflare dashboard, I selected `zaman-labs.dev` and navigated to **Caching > Cache Rules > Create rule > Cache Rules**. I created a custom rule with these exact settings:

| Setting | Value |
|---|---|
| Rule name | `Gitea - Bypass Cache` |
| Incoming request match | Custom filter expression |
| Field | Hostname |
| Operator | equals |
| Value | `git.zaman-labs.dev` |
| Cache eligibility | Bypass cache |
| Rule order at deployment | `1` |
| Status at deployment | Active |

The expression is:

```text
(http.host eq "git.zaman-labs.dev")
```

I deployed the rule and confirmed in the dashboard that it was active. It matches only Gitea's hostname, leaving the caching configuration for other services unchanged. This avoids caching Gitea's dynamic and authenticated responses at the Cloudflare edge.

## 11. Verify remote HTTPS and secure the account

From my laptop, I verified remote access and the application health endpoint:

```bash
curl -I https://git.zaman-labs.dev
curl -fsS https://git.zaman-labs.dev/api/healthz
```

I opened the HTTPS web UI, signed in with the administrator account, and changed its temporary password. I enabled two-factor authentication under **Settings > Security > Two-Factor Authentication** and stored the recovery codes privately.

In **Site Administration > Configuration**, I checked the application name, SQLite database, disabled registration, required sign-in, disabled SSH, enabled Git LFS, and external URL.

## 12. Configure authenticated Git access

In **Settings > Applications > Generate New Token**, I generated a personal access token for my Git client with repository read/write permissions and no unrelated administrative permissions. I stored the token securely outside Git.

I created a private test repository with an initialized README and the `main` branch to verify remote Git operations.

On my laptop, I cloned the repository over HTTPS, authenticated with the personal access token, and tested a commit, push, and pull. The account name in these commands is a placeholder:

```bash
git clone https://git.zaman-labs.dev/ACCOUNT_NAME/test-repo.git
cd test-repo

echo "Zaman Labs Gitea deployment successful." > test.txt
git add test.txt
git commit -m "Verify remote Gitea deployment"
git push origin main
git pull origin main
```

I verified the test commit in the web interface. The successful round trip confirmed remote repository read/write access through my existing Cloudflare Tunnel.

The service also supports direct LAN Git access through the VM's published HTTP endpoint. Cloudflare's Free plan has a 100 MB maximum HTTP request upload size; large Git pushes or LFS uploads can encounter HTTP 413. The limit is per HTTP request, not the total repository size. Direct LAN requests do not pass through Cloudflare, but they lack TLS protection.

## 13. Back up the application

I created a protected backup directory and stopped Gitea temporarily to capture a consistent SQLite database and repository state:

```bash
sudo install -d -m 700 /var/backups/gitea
cd /opt/gitea
docker compose stop

backup="/var/backups/gitea/gitea-$(date +%F-%H%M%S).tar.gz"
sudo tar -czpf "$backup" -C /opt/gitea .

docker compose start
sudo ls -lh /var/backups/gitea/
sudo tar -tzf "$backup" > /dev/null && echo "Backup archive verified"
```

This captures the Compose configuration and persistent data. I verified the archive contents and checked the Proxmox backup schedule for VM `229`. Backups contain private repositories and application secrets and must not be committed to Git.

## 14. Integrate Uptime Kuma

I configured two HTTP(s) monitors in my existing Uptime Kuma instance to distinguish local application availability from remote Cloudflare connectivity.

| Setting | Gitea - Local | Gitea - Cloudflare |
|---|---|---|
| Monitor type | HTTP(s) | HTTP(s) |
| URL | `http://192.168.1.229:3000/api/healthz` | `https://git.zaman-labs.dev/api/healthz` |
| Interval | 60 seconds | 60 seconds |
| Retries | 3 | 3 |
| Accepted HTTP status | 200 | 200 |

I used the health endpoint instead of only monitoring the login page. When the local monitor is up but the remote monitor is down, I investigate Cloudflare, DNS, or the tunnel path first. When both are down, I check Gitea, Docker, the VM, and shared networking.

## 15. Integrate Homepage

I added Gitea under the infrastructure category in my existing Homepage `services.yaml`:

```yaml
- Gitea:
    icon: gitea.png
    href: https://git.zaman-labs.dev
    description: Self-hosted Git Infrastructure
    siteMonitor: http://192.168.1.229:3000/api/healthz
```

The dashboard links to the external HTTPS URL and checks the local application endpoint directly. Following my December 5, 2026 Homepage migration, I maintain this entry in `/opt/homepage-docker/app/config/services.yaml`.

## 16. Install Node Exporter on Rocky Linux

I extended my existing Prometheus and Grafana monitoring stack to collect both operating system and Gitea application metrics. I reused my Debian Monitoring LXC (`224`, `192.168.1.224`) rather than deploying another monitoring server.

On `rocky-gitea`, I enabled EPEL, installed Node Exporter, and enabled its systemd service:

```bash
sudo dnf install epel-release -y
sudo dnf install node-exporter -y
sudo systemctl enable --now prometheus-node-exporter
sudo systemctl status prometheus-node-exporter
curl -fsS http://localhost:9100/metrics | head -n 20
```

I checked the active firewalld zone and restricted the new Node Exporter access rule to my Monitoring LXC. My configuration example uses the `public` zone; I use the active zone reported by firewalld when applying this rule.

```bash
sudo firewall-cmd --get-active-zones
sudo firewall-cmd --permanent --zone=public \
  --add-rich-rule='rule family="ipv4" source address="192.168.1.224/32" port port="9100" protocol="tcp" accept'
sudo firewall-cmd --reload
```

## 17. Enable authenticated Gitea application metrics

I enabled Gitea's built-in Prometheus endpoint directly in its persistent application configuration. I generated a dedicated metrics token, separate from my Git personal access token, and kept it out of this repository.

```bash
openssl rand -hex 32
cd /opt/gitea
sudo cp -a data/gitea/conf/app.ini data/gitea/conf/app.ini.bak
sudo vim /opt/gitea/data/gitea/conf/app.ini
```

I configured the `[metrics]` section as follows. `YOUR_GENERATED_TOKEN` represents my private metrics token.

```ini
[metrics]
ENABLED = true
TOKEN = YOUR_GENERATED_TOKEN
ENABLED_ISSUE_BY_LABEL = true
ENABLED_ISSUE_BY_REPOSITORY = true
```

I restarted Gitea through Docker Compose and checked the container and metrics endpoint:

```bash
cd /opt/gitea
sudo docker compose restart gitea
sudo docker compose ps
curl -I http://192.168.1.229:3000/metrics
```

I configured token authentication so that metrics are not accessible anonymously. My monitoring traffic uses the direct LAN endpoint rather than the public Cloudflare hostname. The LAN scrape uses HTTP, so its bearer token is not encrypted in transit.

## 18. Add Gitea to Prometheus

On my Monitoring LXC, I checked connectivity to Node Exporter and created a restricted file containing the same metrics token from Gitea's `app.ini`:

```bash
curl -fsS http://192.168.1.229:9100/metrics | head -n 20
sudo install -o root -g prometheus -m 0640 \
  /dev/null /etc/prometheus/gitea.token
sudo vim /etc/prometheus/gitea.token
```

I stored only the token in that file. I then backed up the existing Prometheus configuration and edited it:

```bash
sudo cp -a /etc/prometheus/prometheus.yml /etc/prometheus/prometheus.yml.bak
sudo vim /etc/prometheus/prometheus.yml
```

Under `static_configs` in my existing `linux-nodes` scrape job, I added the Rocky Linux host:

```yaml
      - targets: ['192.168.1.229:9100']
        labels:
          instance: 'rocky-gitea'
```

Under `scrape_configs`, I added a separate application scrape job while preserving my existing jobs:

```yaml
  - job_name: 'gitea'
    scrape_interval: 30s
    metrics_path: /metrics
    scheme: http
    bearer_token_file: /etc/prometheus/gitea.token
    static_configs:
      - targets: ['192.168.1.229:3000']
        labels:
          instance: 'rocky-gitea'
```

I validated the configuration and restarted Prometheus:

```bash
sudo promtool check config /etc/prometheus/prometheus.yml
sudo systemctl restart prometheus
sudo systemctl status prometheus
```

I checked `http://192.168.1.224:9090/targets` and confirmed both scrape targets were up. I used the shared instance label to identify both jobs in Prometheus:

```promql
up{instance="rocky-gitea"}
```

Both targets returned `1` when healthy.

## 19. Integrate Grafana

I reused my existing Prometheus data source and the Node Exporter Full dashboard (`1860`) for host-level monitoring. I selected `rocky-gitea` as the instance to access system metrics.

For Gitea, I imported my dedicated **Gitea | Zaman Labs** dashboard, which uses native application metrics and Node Exporter metrics from my Docker Compose VM. I included the exact working [Grafana dashboard JSON](../../monitoring/dashboards/gitea-rocky-grafana.json) in this repository.

In Grafana, I opened **Dashboards > New > Import**, uploaded `gitea-rocky-grafana.json`, selected my existing `prometheus` data source, and imported the dashboard.

The dashboard contains 24 metric panels across three sections:

| Section | Metrics |
|---|---|
| Gitea overview | Scrape status, repositories, users, organizations, teams, stars, issues, releases, watches, milestones, and comments |
| Repository activity | Repository and open-issue trends, issues by repository, and issues by label |
| Rocky Linux VM | Host scrape status, uptime, CPU and RAM utilization, root filesystem utilization, and received network traffic |

I verified that the imported dashboard was working with my existing metrics. I use the following PromQL queries in Grafana Explore to inspect application availability and discover available metrics:

```promql
up{job="gitea"}
```

```promql
gitea_repositories{job="gitea"}
```

```promql
count by (__name__) ({job="gitea"})
```

My Gitea deployment now has availability checks through Uptime Kuma, a Homepage entry, host and application metrics in Prometheus, and a dedicated Grafana dashboard. I retained the existing Cloudflare Tunnel and DNS configuration.

## 20. Proxmox NIC firewall enforcement (December 2026)

On **December 7, 2026**, I enabled Proxmox firewall enforcement on VM 229's `net0` interface (`firewall=1`) to remediate HSH-P2-008. I verified that `tap229i0` was attached to both effective firewall maps (`vm-map-in` and `vm-map-out`), with enforcement active for IPv4 and IPv6.

I preserved the existing `+dc/lan` rule and validated a fresh Alma-MGMT SSH connection as `izaman` and an HTTP `200` response from `http://192.168.1.229:3000/`. No reboot, service restart, guest firewall modification, or other configuration change was required.

My [Proxmox firewall remediation record](../../proxmox/proxmox-and-vm-firewall-configuration.md#december-2026-gitea-nic-firewall-enforcement-hsh-p2-008) contains the complete validation results and scope. External IPv6 reachability and LAN microsegmentation are separate from this NIC-level enforcement change.

## 21. Final deployment state

| Component | Result |
|---|---|
| Docker and Compose | Installed and operational |
| Docker group | Administrative user can run Docker without `sudo` |
| Gitea container | Running with persistent storage |
| Proxmox NIC firewall | Enabled on `net0`; IPv4 and IPv6 enforcement verified |
| Local web UI | Available at `http://192.168.1.229:3000` |
| Remote web UI | Available at `https://git.zaman-labs.dev` |
| Cloudflare published application | Existing Ubuntu Gateway tunnel |
| Cloudflare cache rule | Active for `git.zaman-labs.dev` |
| Authentication | Native Gitea authentication and 2FA |
| Repository access | Private repositories and scoped personal access token |
| Remote Git operations | Clone, push, and pull tested |
| Application backup | Created and archive verified |
| Availability monitoring | Local and remote Uptime Kuma monitors |
| Homepage | Service entry configured |
| Node Exporter | Rocky Linux host metrics on port `9100` |
| Prometheus | Host and authenticated application scrape jobs operational |
| Grafana | Dedicated 24-panel Gitea dashboard operational |

I now have a dedicated Git hosting service in Zaman Labs with persistent storage, direct LAN access, remote HTTPS access, and integration with my existing monitoring stack.

Related documentation: [Gateway](../../gateway/cloudflare-gateway-vm.md), [Uptime Kuma](../../monitoring/uptime-kuma.md), [Homepage](../../monitoring/homepage-dashboard.md), [Prometheus and Grafana](../../monitoring/prometheus-grafana-monitoring-stack.md), and [Proxmox backups](../../proxmox/proxmox-backups-to-truenas-nfs.md).
