# How I check maintenance health

I use these checks as `izaman` on Alma-MGMT when I want to investigate a warning without starting maintenance. Harry runs the [weekly collector](../../ai/hogwarts/weekly-maintenance.md) on Hermes. **Running `maintenance` on Alma-MGMT starts the real job immediately.**

[Phase 5 implementation and test results](phase-5-health-checks-and-failure-reporting.md) · [Weekly sequence](scripts.md#weekly-maintenance) · [Archived helper versions](scripts/README.md#phase-5)

## How I choose a check

I run the installed helpers from my Ansible project. I start with the local plans. They check the reviewed files and run offline tests. The service and combined plans also check Ansible syntax and host selection.

```bash
cd ~/homelab/ansible
python3 -I scripts/check-service-policy.py plan &&
python3 -I scripts/check-client-endpoints.py plan &&
python3 -I scripts/check-maintenance-health.py plan
```

If a plan stops, I review the named input and its dependent checksums. I keep the old and new revisions together until I can account for the difference. I don’t change a digest just to make a plan pass.

I choose **one** of these read-only checks based on what I need to know. I run them from the same directory while maintenance is idle.

| Question | Command | What I look for |
|---|---|---|
| Which service needs attention? | `python3 -I scripts/check-service-policy.py preview` | One result per host, the warning and blocker counts and the Ansible exit code |
| Can a client reach the service? | `python3 -I scripts/check-client-endpoints.py preview` | Direct DNS answers, local resolver results and the expected response for each route |
| Is storage ready? | `python3 -I scripts/check-maintenance-health.py nas` | Middleware, SMB, healthy online pools and validated alert counts on TrueNAS only |
| Are the checks stable across two samples? | `python3 -I scripts/check-maintenance-health.py preview` | Two complete service, Docker, cluster and storage samples with no maintenance between them |
| Did the alert playbook itself pass? | `ansible-playbook -i inventory.ini playbooks/truenas-health-check.yml --check` | A valid alert count and successful recap for `truenas` |

I reserve `before` and `after` for the weekly launcher. They depend on the lock and private directory for that run. The client preview makes DNS and HTTP requests from Alma-MGMT. It doesn’t sign in to protected pages or test from outside my network.

## My service policy

I require evidence from all 15 hosts. The table has **15 required checks and 17 advisory checks**. A valid advisory result lets the workflow continue with a warning. Missing host evidence or a failed Ansible run can still stop the job, even on a host that has only advisory services.

| Inventory alias | Required | Advisory |
|---|---|---|
| `proxmox` | `ssh`, `pvedaemon`, `pve-cluster` | `pveproxy`, `pvestatd`, `prometheus-node-exporter` |
| `cloudflare-gateway` | None | `nginx`, `cloudflared` |
| `management` | `sshd`, `firewalld` | `crond`, `chronyd`, `qemu-guest-agent` |
| `monitoring-lxc` | None | `prometheus`, `grafana-server`, `prometheus-node-exporter`, `prometheus-pve-exporter`, `graphite_exporter` |
| `technitium` | `dns` | None |
| `kuma-homepage` | `docker` | None |
| `immich` | `docker` | None |
| `rocky-gitea` | `docker` | None |
| `hermes-agent` | `docker` | `user:hermes-gateway` |
| `minecraft` | None | `minecraft` |
| `minecraft2` | None | `minecraft` |
| `jellyfin-k3s-main` | `k3s` | None |
| `jellyfin-k3s-failover` | `k3s` | None |
| `jellyfin-k3s-control-plane` | `k3s` | None |
| `truenas` | `middleware`, `SMB` | `FileBrowser` |

I expect the middleware to be ready and the other services to be running. A stopped Minecraft server alone won’t hold up updates. A stopped DNS service blocks **all six update steps** if detected before updates. The Linux, NAS and backup checks run earlier, so a verified backup may already exist.

An advisory service can still affect a separate required check. If the gateway is down, for example, the gateway warning alone lets me continue, but a failed public Jellyfin health check stops the application check.

## How I investigate a difference

- **Docker.** I compare the member count for each of the five applications. I check the affected application’s containers, configured health and endpoint before I retry. A running Docker daemon alone tells me very little about an application.
- **Jellyfin.** I check all three servers, the etcd view, scheduling, the active pod, the volume and its replicas. A change in leader or membership evidence stops the comparison. A move between healthy supported placements produces a notice. I use the [dedicated K3s procedure](jellyfin-k3s-maintenance.md) for package work.
- **TrueNAS.** I check middleware, SMB and the identity and count of healthy pools. A pool mismatch or an unverifiable alert result stops the check. A change in nonblocking alert count produces a notice. I review File Browser app state and the listener from the gateway separately.
- **Client access.** If the LAN response passes but HTTPS fails, I check resolution, routing and access policy. A `ROUTE` confirms only the observed HTTP route. An `EDGE` confirms only the login redirect. I check the underlying application separately.
- **Interrupted job.** I check for active work on Alma-MGMT and the affected host before considering a rerun. I preserve the date claim and any backup marker until I understand what happened. A lost SSH session leaves the remote outcome uncertain.

## How I would roll back

I keep maintenance idle and compare the current files with the reviewed digests first. My private originals are under `~/homelab/ansible-originals/` on Alma-MGMT. I reverse only the affected changes, starting with the newest dependent revision. I stop if a file no longer matches either reviewed version.

| Revision | Private originals | What I need to keep together |
|---|---|---|
| Final service policy | `phase5-policy-fix/` | `check-services.yml` and all four Python helpers. The matching rollback mode is in `phase5-policy-fix.py`. Reverting it removes the weekly policy integration. |
| Weekly integration | `phase5-integration/` | Both launchers and three helpers. I review `phase5-deploy.py` and the [matching collector pins](../../ai/hogwarts/weekly-maintenance.md#how-i-would-roll-back-the-collector) before restoring the earlier launcher. |
| Alert validation | `phase5-alerts/` | The TrueNAS health playbook and the service checker checksum. I review the later helpers that depend on those files before using `phase5-alerts.py` rollback. |

I verify the installed and project launchers against each other, check the collector’s expected size and digest, and repeat the appropriate plans and previews for the restored revision. Restoring these files cannot undo a completed package transaction or a reboot.
