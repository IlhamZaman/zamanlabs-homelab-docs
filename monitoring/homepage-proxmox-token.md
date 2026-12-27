# How I moved and rotated my Homepage Proxmox token

**December 24, 2026** · [Ansible Configuration Revamp, Phase 2](../automation/ansible/phase-2-secrets.md)

I kept my [original Homepage deployment notes](homepage-dashboard.md) intact. This is the change I made later on `kuma-homepage` when I found the Proxmox widget secret in a collected copy of `config/services.yaml`.

## 1. I checked who actually reads the file

I ran this from Alma-MGMT. I wanted ownership and permissions without dumping the environment or printing either widget credential.

```bash
cd ~/homelab/ansible
ansible kuma-homepage -i inventory.ini -b -m ansible.builtin.raw -a '
cd /opt/homepage-docker/app &&
stat -c "%n %a %u:%g" compose.yaml config/services.yaml homepage.env &&
getenforce &&
docker compose version &&
docker top homepage -eo pid,uid,gid,comm'
```

My first attempt left `pid` out of the column list. Docker couldn't find the PID field, so I added it back. The running process used UID `983` and GID `982`, which matched `services.yaml`. All three files were `0600`. Root owned `compose.yaml` and `homepage.env`. SELinux was enforcing.

## 2. I moved the working secret into its own file

I ran [phase2-homepage.py](../automation/ansible/scripts/phase-2/phase2-homepage.py) in plan mode first. It checked the running Compose project, image, application identity, configuration mount and baseline HTTP response. I confirmed that it found one matching widget before applying the change.

```bash
cd ~
python3 phase2-homepage.py
python3 phase2-homepage.py apply
```

I kept the secret under `/opt/homepage-docker/phase2-pve/`, a root-owned `0700` directory outside the app tree. I gave `pve_token` mode `0400` and ownership `983:982`. I mounted just that file into Homepage.

These are the entries I added under the existing Homepage service. I kept my other environment settings and volumes.

```yaml
environment:
  HOMEPAGE_FILE_PVE_TOKEN: "/run/secrets/pve_token"
volumes:
  - /opt/homepage-docker/phase2-pve/pve_token:/run/secrets/pve_token:ro,Z
```

I used `ro` for read-only access and `Z` for private SELinux labeling. The environment variable holds the path. In the existing Proxmox widget I changed the password field to this reference.

```yaml
password: "{{HOMEPAGE_FILE_PVE_TOKEN}}"
```

I recreated only Homepage with the local image. I left Uptime Kuma running. I checked that Docker reported a read-only mount, that the application could read the file and that `/api/healthcheck` returned HTTP 200. I opened the dashboard and checked the Proxmox metrics separately. A healthy web server alone wouldn't tell me whether the widget could authenticate.

## 3. I regenerated the dedicated token

I started [phase2-rotate.py](../automation/ansible/scripts/phase-2/phase2-rotate.py) on Alma-MGMT and checked the token ID it reported against the Homepage token in Proxmox.

```bash
cd ~
python3 -I phase2-rotate.py
```

I regenerated the secret for that same token in Proxmox before entering the new value at the hidden prompt. I kept the value out of my command line. My helper was designed to write changed bytes to the existing mounted file and restart only Homepage. Keeping the same file matters because the container has a bind mount on that individual file.

My run reported `That value is already installed. No change.` I didn't count that as proof of a restart or a successful rotation. I compared the file against the original digest saved in my private migration record. I printed only the comparison result.

```bash
cd ~/homelab/ansible
ansible kuma-homepage -i inventory.ini -b -m ansible.builtin.raw -a '
cd /opt/homepage-docker/phase2-pve && python3 -I -B - <<PY
import hashlib, json
from pathlib import Path
original = json.loads(Path("migration.json").read_bytes())["secret"]
current = hashlib.sha256(Path("pve_token").read_bytes()).hexdigest()
print("SAME AS PHASE 2.2" if current == original else "CHANGED SINCE PHASE 2.2")
PY'
```

I got `CHANGED SINCE PHASE 2.2`. That told me the file had changed since migration. I refreshed Homepage and saw 13 of 13 VMs, 1 of 1 LXC containers and current CPU and memory readings. The TrueNAS widget still displayed its metrics too.

## 4. How I handle recovery

Before rotation, I could undo the mount change while the original credential still worked. My migration helper refuses that rollback once the file differs from its original digest.

After rotation I keep the file reference in place. If I restore the VM or its configuration, I check the private file, ownership, mode, SELinux label and mount before starting Homepage. If I lose the current secret, I regenerate it in Proxmox and install the replacement privately. An older copy of `services.yaml` could put the old value back in plaintext and still leave the widget broken.

I verify the health endpoint and the widget again after recovery. I keep the token, migration record and raw configurations out of this repository.
