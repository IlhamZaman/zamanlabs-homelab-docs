# Ansible Configuration Revamp

## Phase 2 of 8 | Secrets Management and Credential Isolation

**December 24, 2026** · **Completed** · Alma-MGMT and kuma-homepage

When I opened an old backup during [Phase 1](phase-1-configuration-backups.md), I could read the Proxmox widget secret in Homepage’s `services.yaml`. Encrypting my backups protected the archive, but every new copy of that file would still contain the secret. I wanted to fix that at the source. I also wanted to know what someone could learn just by reading my Ansible output.

I ran the commands below as `izaman` on Alma-MGMT. I later archived [the four Python helpers I used](scripts/README.md#phase-2). The two health checks at the end are the commands I still use.

## 1. I traced the credential back to Homepage

I used [phase2-audit.py](scripts/phase-2/phase2-audit.py) to check the project and the live Homepage configuration without printing credential values.

```bash
cd ~
python3 phase2-audit.py
```

I scanned 36 files in `~/homelab/ansible`. The scan skipped one item, reported no unreadable files and found no assignments requiring review. It found no Vault, Vault password or environment files in the scanned project. I confirmed that my live backup playbook still matched v5 and that my management key had mode `0600`.

The remote check explained why my project scan came back clean. My playbook collected a file that already contained a secret on another VM.

| What I checked | What I found | What I did |
|---|---|---|
| Proxmox widget on kuma-homepage | A literal value in the mounted service configuration | I moved it to a private file, then regenerated the token. |
| TrueNAS widget | A variable reference backed by the root-owned `homepage.env` file | I kept the existing reference and checked the widget after the change. |
| Restic on Alma-MGMT | My backup playbook already used a [systemd credential](../../management/restic-on-alma-mgmt.md). | I left the recovery path alone. |
| Older configuration copies | I had already collected sensitive files before this change. | I continued to treat old snapshots and any restored copies as sensitive. |

I limited that finding to the files I scanned. I didn't audit every past Git revision or every historical log.

## 2. I moved the token before rotating it

I checked the running container’s identity, file permissions and SELinux mode. I used [phase2-homepage.py](scripts/phase-2/phase2-homepage.py) to move the Proxmox widget token into a file I mounted read-only. I verified the dashboard before regenerating the secret in Proxmox and entering it into [phase2-rotate.py](scripts/phase-2/phase2-rotate.py). That gave me a working baseline if authentication failed after rotation.

I recorded the [Compose changes, rotation and recovery checks](../../monitoring/homepage-proxmox-token.md) separately. The detail I care about during a restore is that `services.yaml` now points to a file outside the configuration directory. Restoring the YAML alone won't recreate that credential.

## 3. I changed what my playbooks print

I checked the effective settings on Alma-MGMT. Debug output, task argument display and automatic diffs were off. I had no configured Ansible log path and my cache plugin was `memory`. I could still print a complete response with a debug task, so I reviewed what I was registering, parsing and displaying.

I used `no_log: true` and `diff: false` on the sensitive tasks. I kept the summaries I actually use when something breaks.

| File under `playbooks/` | What I changed |
|---|---|
| `check-services.yml` | I protected the Jellyfin deployment, PVC, Longhorn and HTTP results, plus the TrueNAS services and File Browser queries. I kept readiness, volume health and service counts visible. |
| `tasks/check-docker-application.yml` | I hid the HTTP probe result while keeping the application check. |
| `truenas-health-check.yml` | I counted the alerts without printing their contents. I kept the version and middleware readiness in the summary. |
| `update-truenas.yml` | I protected the update response and parsing tasks. If the status query fails, I check the update screen privately. |

For example, I only count alerts when I get a list. If the parsed response has an unexpected shape, I want to see `UNKNOWN`. A zero would tell me something very different.

I ran [phase2-logging.py](scripts/phase-2/phase2-logging.py) from the project directory, checked the proposed changes and applied them. I then moved the helper back to my home directory.

```bash
cd ~/homelab/ansible
python3 phase2-logging.py plan
python3 phase2-logging.py apply
mv phase2-logging.py ~/phase2-logging.py
```

All four syntax checks passed. I saved the originals in `~/homelab/ansible-originals/phase2-logging/`. Neither step contacted a managed host. I left the Phase 1 backup playbook, update commands and reboot conditions unchanged.

## 4. I tested the output against my live systems

```bash
cd ~/homelab/ansible
ansible-playbook -i inventory.ini playbooks/truenas-health-check.yml
ansible-playbook -i inventory.ini playbooks/check-services.yml
```

| Check | What I saw |
|---|---|
| TrueNAS health | 7 tasks passed. Middleware was ready on TrueNAS 25.10.9. I saw one active alert without its contents. |
| Service recap | I counted 136 successful task results across 11 hosts. Both runs had zero changes, failures and unreachable hosts. |
| TrueNAS services | I saw 8 listed, 3 running and File Browser running. |
| Jellyfin K3s | All 3 nodes were ready, 1 of 1 replicas was available and the Longhorn volume was attached and healthy. |

The TrueNAS alert still needed a private review in the UI. I could also still see Docker container names and image details in the service output. I saw no credential values in the output I reviewed. I only syntax-checked the TrueNAS update playbook. I didn't run an update to test logging.

If I need to undo just the logging changes, I can run `python3 ~/phase2-logging.py rollback` from the project directory. The helper checks for intervening edits before restoring the four originals. I review any differences if it refuses to proceed.

## 5. What I left in place

I kept Harry on my existing `izaman` account on Alma-MGMT. I didn't create a separate account or change SSH or sudo permissions. I still treat access through that account as access to my own privileges.

I deferred Ansible Vault. I didn't find an Ansible-owned plaintext variable to migrate in this review. I'll revisit it when I need Ansible to distribute a credential.

That brought me to **2 of 8 phases complete**. My next step is Phase 3, maintenance and reboot safeguards.
