# Ansible Configuration Revamp

## Phase 5 of 8 | Health Checks and Failure Reporting

**December 29, 2026** · **Completed** · Alma-MGMT, 15 inventory hosts and Harry on Hermes

If one Minecraft server is stopped, I want Harry to tell me and keep going. If Technitium DNS is down, I want him to stop before the first update. I also want to know which checks actually ran if the SSH connection drops halfway through maintenance.

I put those decisions into the weekly workflow. I tested the checks against my hosts, rehearsed the sequence without applying updates and tested failure reports offline. **I still need a real maintenance window to verify recovery and report delivery together.**

[How I run the checks](maintenance-health.md) · [How I read Harry’s report](../../ai/hogwarts/weekly-maintenance.md#how-i-read-the-phase-5-report) · [Phase 5 Python files](scripts/README.md#phase-5)

## 5.1 How I chose which services matter

I checked the exact 15 inventory aliases before querying any services. My first sample found that Proxmox had a running SSH service and an inactive socket. On Hermes, the gateway ran under my user account, so checking the system unit alone gave me the wrong answer. Both Minecraft servers were running when I checked. I still classified them as advisory because I sometimes stop them intentionally.

My first TrueNAS sample returned an unknown middleware state. I stopped there and repeated just the NAS query with `phase5-services-fix.py nas`. The middleware was ready, SMB was running and File Browser was running.

I settled on [15 required and 17 advisory checks](maintenance-health.md#my-service-policy). I count each service once per host. A host with only advisory services still has to return valid evidence.

## 5.2 How I enforced the policy

I first installed `scripts/check-service-policy.py` on Alma-MGMT at mode `0700`. Its preview returned **15 of 15 hosts, zero warnings and zero blockers**. I tested 160 exceptions offline. At that point I could check the policy by hand, but installing a standalone script did nothing to change Harry’s Sunday run.

I closed that gap after integrating the application checks in 5.5. I had Harry test his parser against the new messages on Hermes before I installed the matching changes on Alma-MGMT.

| File in my Ansible project | What I changed |
|---|---|
| `playbooks/check-services.yml` | I now require loaded, active and running states for three Proxmox services, Technitium DNS and two management services. I made the File Browser app and listener checks independent advisories. |
| `scripts/check-maintenance-health.py` | I run the policy before both application samples. I reject missing hosts, duplicate results, malformed states and incomplete recaps. After updates, I still try the application checks if the policy fails. |
| `scripts/check-service-policy.py`, `scripts/check-client-endpoints.py` and `scripts/maintenance-k3s.py` | I refreshed the expected file checksums so the helpers accept the reviewed revisions. The K3s package approval rules stayed the same. |

I tested all 32 checks on both sides of the update sequence, including 128 state changes and 20 failures involving missing or invalid evidence. I checked the host lists for all eight plays in `check-services.yml`. My rehearsal returned `PASS` for both service samples and `VERIFIED` for both application and storage samples.

I finished with `phase5-policy-fix.py apply` and `verify`. I verified all five files and their private originals. Both launchers still matched the Phase 5.5 pin.

## 5.3 How I handled an empty TrueNAS alert list

I needed to distinguish a successful query with no alerts from a failed query that returned no usable data. I changed `playbooks/truenas-health-check.yml` and updated its checksum in the service checker. I validate the response before counting alerts and keep the descriptions out of the report.

| Result | What I do |
|---|---|
| Valid empty list | I report zero alerts and let the check pass. |
| `INFO`, `NOTICE` or `WARNING` | I count the alerts. These levels alone allow the check to pass. |
| `CRITICAL`, `ALERT` or `EMERGENCY` | I count the blocking alerts and stop updates. |
| Command failure, timeout, malformed response or unrecognized level | I stop with incomplete evidence. I never turn that result into zero alerts. |

I tested 20 offline cases, then ran the installed health playbook in check mode. TrueNAS 25.10.10 reported ready middleware, zero active alerts and zero blocking alerts. The recap showed ten successful tasks, one skipped failure branch and no changes or failures. The follow-up service preview passed on all 15 hosts.

## 5.4 What I verified from Alma-MGMT

I queried Technitium at `192.168.1.239` over both UDP and TCP, then checked the Alma-MGMT resolver separately. I verified that `pve.home.arpa` resolved to `192.168.1.242` and that `jf.zaman-labs.dev` returned public IPv4 evidence in the direct queries.

My first client check stopped on Uptime Kuma’s HTTP 302. I confirmed its expected destination and allowed one hop to the dashboard on that same LAN service. I kept other destinations out of scope. After 38 offline cases I repeated the preview and installed `scripts/check-client-endpoints.py`.

| Result | What I observed |
|---|---|
| 11 PASS | Six DNS results and five HTTP 200 responses with the expected bodies. Jellyfin returned `Healthy`, Gitea returned `status=pass` and Immich returned `res=pong`. I tested Gitea and Immich over both LAN and HTTPS. |
| 3 ROUTE | Homepage’s LAN health URL and File Browser over HTTPS returned 200. Kuma redirected to its local dashboard, which returned 200. |
| 2 EDGE | The public Homepage and Kuma URLs redirected to Cloudflare Access login. |
| 0 REVIEW | Every result matched its expected category. |

I keep this client check separate from the weekly launcher. An Access redirect can work while the application behind it is unavailable.

## 5.5 How I compare health before and after updates

I reused the existing Docker, K3s and TrueNAS checks. The first storage probe stopped with incomplete evidence. I isolated the NAS query, verified it on its own, then ran two complete read-only samples with the corrected helper.

| Sample | What I verified in both readings |
|---|---|
| Docker | Runtime, configured health and endpoints for Homepage (2 members), Uptime Kuma (2), Immich (4), Gitea (1) and Honcho (4) across four hosts |
| Jellyfin | Three Ready K3s servers, healthy etcd voters with a consistent leader, expected mounts, one ready Jellyfin pod on `jellyfin-main`, bound storage, two running Longhorn replicas and a healthy public endpoint |
| TrueNAS | Ready middleware, running SMB, one healthy online pool and zero alerts |

I installed `scripts/check-maintenance-health.py`, then rehearsed the launcher with two consecutive samples. I tested 46 offline stop cases, 12 simulated launcher paths, lock contention, a missing baseline and changes between samples. I also checked that the first failed updater stops every later updater.

I replaced the project launcher, its installed copy and three helpers. I verified five private originals. I used sudo only for the system launcher. Harry independently checked the new **3,589-byte** launcher and updated the two expected values on Hermes. I kept the schedule and reboot rules unchanged.

## 5.6 How I verified failure reporting

I had Harry separate update failures, application health, service checks and reboot reporting. A reboot report can finish even if a service check fails. A failed update can also leave an unhealthy application behind. I need both results to investigate either case.

The first collector revision passed 19 new tests and 30 earlier checks. When I added the weekly service policy, I found that the report could drop a warning or treat the word `failed` in a Minecraft advisory as a failed run. Harry revised the reporting code and tested it again.

One extra comparison stopped the installation. The synthetic log path included a memory address that changed between runs. Harry isolated the difference to `RAW_LOG`, used a fixed test path and verified that deliberately altered reports still failed comparison. The candidate stayed unchanged.

| Final offline suite | Passed before and after installation |
|---|---:|
| Service policy scenarios | 46 |
| Host, severity, service and state combinations | 751 |
| Phase 5.6 regressions | 19 |
| Phase 3.6 regressions | 30 |
| Assembled reports | 21 |
| **Total per run** | **867** |

I verified the reporting change separately from the controller installation. Harry’s collector runs on Hermes and connects to Alma-MGMT over SSH. I kept the account, command, schedule, locks and date claims unchanged. I recorded the [collector versions and rollback choices](../../ai/hogwarts/weekly-maintenance.md#how-i-would-roll-back-the-collector) on the Hermes side.

## What I still need to verify

At the next real maintenance window I’ll compare both health samples with the update result and the report Harry delivers. I’ll check any skipped or missing host evidence before accepting an all-clear. Technitium’s reboot requirement remains `UNKNOWN` because the current zypper output doesn’t establish it. Its DNS check passed.

I’ve completed **5 of 8 phases**. Next I’ll review which tasks need elevated privileges in Phase 6, Least Privilege.
