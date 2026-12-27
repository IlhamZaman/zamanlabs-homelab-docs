# Ansible Configuration Revamp

## Phase 1 of 8 | Backup Remediation and Encryption

**December 24, 2026** · **Completed** · Alma-MGMT (VM 252) and 14 inventory targets including Alma-MGMT

I divided the work into eight phases so I could test each change to my Ansible setup separately. I started by making sure I could recover the configurations I was about to change. My next phase covers secrets management and credential isolation.

I opened my management VM backup and found another copy of the same archive inside it. I kept going and found nine older copies. Each of those ten levels also contained a Proxmox configuration archive and my Homepage `services.yaml`. I had been backing up my backups.

I fixed the collection process, encrypted the results with Restic and made a restore part of each full run. I promoted v5 to `playbooks/backup-configs.yml` after all 14 hosts passed and the restored files matched.

> I kept my [September playbook reference](playbooks.md) as a record of the original layout. For a backup today I use my [backup and restore procedure](backup-and-restore.md). The versioned playbook names below only existed during the rollout.

## 1. Why I stopped using the original backup folder

My management task archived the whole Ansible project. I fetched the archive right back into `~/homelab/ansible/backups/management/`, so the next run picked it up again. My `exclude_path` rule filtered the source list, which consisted of the project root. It missed the nested backup directory. A Git ignore rule would have had no effect on the archive.

The Proxmox copy included sensitive authentication material and private keys. The Homepage configuration included a widget credential. Even the Minecraft properties had values I wanted to keep private. I also found 11 uses of `failed_when: false` in the old playbook. I couldn't tell from a green recap whether I'd actually collected every required file.

I replaced the blanket failure overrides with checks for required files and stopped the entire run on a failed target. I worked as `izaman` on [Alma-MGMT](../../management/almalinux-management-vm.md). I kept the original playbook under `~/homelab/ansible-originals/` and tested the backup on its own. Running `maintenance.sh` would have taken me into updates and reboot handling.

## 2. I moved the output and tested management first (v1)

I gave every run a separate UTC timestamp and random suffix under `~/homelab/ansible-backups/`, one level above the project. I used `0700` for private directories and `0600` for the collected files. Each inventory host got its own directory.

I changed the management archive to use `community.general.archive` with eight explicit inputs. I included `ansible.cfg`, `inventory.ini`, `playbooks/`, `files/`, `scripts/`, `docs/`, `host_vars/` and `group_vars/`. I added `exclusion_patterns` for nested `backups/` and `.git/` directories, `.env*`, `.vault_pass*`, `*.tar.gz` and `*.zip`. I still treat the archive as sensitive because an ordinary YAML file can contain a secret.

I created the management and Proxmox archives in separate temporary directories on their source hosts. I checked for missing inputs and empty archives, fetched them with checksum validation and used an `always` block to clean up the source directories. I also checked the downloaded tar member lists before accepting them.

For the first revision I used the original filename. I limited this early test to management so I could inspect exactly what went into the new archive.

```bash
cd ~/homelab/ansible
ansible-playbook -i inventory.ini playbooks/backup-configs.yml --syntax-check
ansible-playbook -i inventory.ini playbooks/backup-configs.yml --limit management
BACKUP="$HOME/homelab/ansible-backups/20261224T092647Z-4nix5jy_"
tar -tzf "$BACKUP/management/ansible-project-backup.tar.gz"
cat "$BACKUP/COMPLETE"
```

I checked for `inventory.ini` and `playbooks/backup-configs.yml` and looked for any nested archives or backup directories. I had a 96 KiB run and a `COMPLETE` file listing just `management`. I only used this limited test on the early revision. My final playbook requires the full group.

## 3. My first full run failed on 12 hosts

I removed the limit and ran the playbook against `linux_maintenance_targets`. Twelve hosts failed, but none were unreachable. Ten failures showed exit code `127` for `/usr/bin/python3.14`. SSH was working well enough to report that the executable was missing.

I used `raw` to check each target without relying on a working Python module there.

```bash
cd ~/homelab/ansible
ansible --version
ansible linux_maintenance_targets -i inventory.ini \
  -m ansible.builtin.raw -a 'command -v python3; python3 --version'
```

For v2 I scoped `ansible_python_interpreter` to the tasks that actually run on the targets. I left the delegated controller tasks alone.

| Inventory host | Interpreter I used |
|---|---|
| `management`, `rocky-gitea` | `/bin/python3` |
| `kuma-homepage` | `/usr/sbin/python3` |
| Remaining 11 targets | `/usr/bin/python3` |

I moved the checks ahead of directory creation in the backup process. I ran `ansible.builtin.ping` to prove a real module worked, then used `stat` to check readability and file type. For SSH I checked `/etc/ssh/sshd_config` first, with `/usr/etc/ssh/sshd_config` as the vendor fallback on Technitium.

```bash
ansible-playbook -i inventory.ini playbooks/backup-configs-v2.yml --tags preflight
```

All 14 targets passed the Python test. I still had to fix which application files I was collecting.

## 4. I checked what Homepage and Nginx were actually using

I had [moved Homepage to Docker](../../monitoring/homepage-dashboard.md) earlier in December. My old backup still pointed at `/opt/homepage/app/config`. In v2 I identified the running Homepage image, required exactly one matching container and filtered `docker inspect` down to the source mounted at `/app/config`. That gave me `/opt/homepage-docker/app/config`. I could now check the four live YAML files without dumping the container environment.

On `kuma-homepage` I can repeat that check with the same two Docker queries. I stop if I see more than one matching ID or mount.

```bash
docker ps --format '{{.ID}} {{.Image}}' |
  awk '$2 ~ /(^|\/)homepage(:|@|$)/ {print $1}'
```

I substitute the single ID from the first command in the second one.

```bash
docker inspect --format '{{range .Mounts}}{{if eq .Destination "/app/config"}}{{println .Source}}{{end}}{{end}}' \
  '<homepage-container-id>'
```

The gateway was different. I had expected separate files named `proxmox` and `truenas` under `sites-available/`. The v2 preflight stopped when it couldn't identify those sites. I checked the configuration paths Nginx actually loaded on my [gateway](../../gateway/cloudflare-gateway-vm.md). I filtered the output down to filenames.

```bash
set -o pipefail
sudo nginx -T 2>/dev/null | awk '/^# configuration file \/etc\/nginx\/[^[:space:]]+:$/ {
  sub(/^# configuration file /,""); sub(/:$/,""); print
}' | sort -u
```

I reviewed these seven files and used that exact list in v3.

```text
/etc/nginx/conf.d/auth-rate-limit-zones.conf
/etc/nginx/mime.types
/etc/nginx/nginx.conf
/etc/nginx/sites-enabled/default
/etc/nginx/sites-enabled/files
/etc/nginx/sites-enabled/immich
/etc/nginx/sites-enabled/jellyfin
```

I made preflight stop whenever the include list changes. I also checked for duplicate basenames because I use `fetch` with `flat: true`. Two different source paths named `default` would otherwise land in the same place on the controller.

## 5. I verified the first complete collection with v3

Back on Alma-MGMT, I ran the checks first and then the full collection.

```bash
cd ~/homelab/ansible
ansible-playbook -i inventory.ini playbooks/backup-configs-v3.yml --tags preflight
ansible-playbook -i inventory.ini playbooks/backup-configs-v3.yml
BACKUP="$HOME/homelab/ansible-backups/20261224T094905Z-mzbarpbp"
du -sh "$BACKUP"
cat "$BACKUP/COMPLETE"
find "$BACKUP" -type f ! -perm 600 -print
find "$BACKUP" -type d ! -perm 700 -print
```

I got 412 KiB of disk usage, all 14 names in `COMPLETE` and no output from either permission check. I counted 56 individual configuration files, two archives and the host list. That gave me 59 files to compare during my first restore.

### What I collected from each host

I collected `/etc/hostname`, `/etc/fstab` and the SSH daemon configuration on all 13 non-Proxmox hosts. I handled Proxmox separately.

| Inventory host | What I collected beyond those three files |
|---|---|
| `cloudflare-gateway` | The seven Nginx files above |
| `kuma-homepage` | `settings.yaml`, `services.yaml`, `widgets.yaml` and `bookmarks.yaml` from the live Homepage mount |
| `minecraft` | `server.properties` and `whitelist.json` from `/home/izaman/MCServer/` |
| `minecraft2` | The same two files from `/home/izaman/MinecraftServer/` |
| `management` | `/etc/hosts`, `/etc/dnf/dnf.conf` and `ansible-project-backup.tar.gz` |
| `hermes-agent`, `immich`, `jellyfin`, `jellyfin-k3s`, `jellyfin-k3s-ctrl-plane`, `monitoring-lxc`, `rocky-gitea`, `technitium` | I collected only the three common files on these eight hosts. |
| `proxmox` | I collected one archive, `proxmox-config-proxmox.tar.gz`, in place of the three common files. |

For Proxmox I included `/etc/pve`, `/etc/network/interfaces`, `/etc/hosts`, `/etc/hostname`, `/etc/apt` and `/etc/default/grub`. I checked the archive for `pve/storage.cfg` and `network/interfaces`.

I kept TrueNAS outside this group. I still need my separate [Proxmox VM backups](../../proxmox/proxmox-backups-to-truenas-nfs.md) and application recovery procedures for workloads, databases, media and Minecraft worlds.

## 6. I proved I could restore the files before I automated it

I had about 35 GiB available on Alma-MGMT and no dedicated NFS share mounted there. I initialized a local Restic repository, backed up the v3 directory, ran `check --read-data` and restored the snapshot into a temporary directory. All 59 files matched. I then used `systemd-creds` to let Restic open the same repository unattended.

I recorded the [Restic installation, first restore and credential setup](../../management/restic-on-alma-mgmt.md) separately so I can repeat the controller setup without repeating the Ansible migration.

In v4 I checked the repository ID prefix before collecting anything. I wrote `HOSTS` into the run directory before the backup. I required a successful repository check and exactly one snapshot for that run's absolute path. I only wrote `COMPLETE` locally afterward.

```bash
cd ~/homelab/ansible
ansible-playbook -i inventory.ini playbooks/backup-configs-v4.yml --tags preflight
ansible-playbook -i inventory.ini playbooks/backup-configs-v4.yml
```

I restored `7b33bade` and compared it to the v4 directory. I excluded only the local `COMPLETE` marker. Everything else matched. I still had a complete plaintext copy sitting next to my encrypted repository, so I changed the order of the final steps in v5.

## 7. I made every successful v5 run prove its own restore

```bash
cd ~/homelab/ansible
ansible-playbook -i inventory.ini playbooks/backup-configs-v5.yml --syntax-check
ansible-playbook -i inventory.ini playbooks/backup-configs-v5.yml --tags preflight
ansible-playbook -i inventory.ini playbooks/backup-configs-v5.yml
```

I added a lock around the full backup. After saving the snapshot and reading back the repository data, I restored that run's exact snapshot ID into a fresh private directory. I compared the entire tree with `diff -qr`, including `HOSTS`. This time I needed no exclusions.

| Run | Snapshot | Restic size | What I verified |
|---|---|---:|---|
| v3, manual | `ebf08fcd` | 244.614 KiB | I restored all 59 files and checked their permissions. |
| v4, automated backup | `7b33bade` | 245.395 KiB | I restored it myself and compared everything except `COMPLETE`. |
| v5, automated backup and restore | `5d20beaa` | 246.816 KiB | I verified the comparison, receipt, staging cleanup and lock release in the play output. |

All 14 hosts finished with `failed=0` and `unreachable=0`. I found `20261224T124821Z-vi28ba5g.receipt` with mode `0600` and no matching plaintext run directory. The retention preview kept all three configuration snapshots. I left deletion disabled.

## 8. I promoted v5 and cleaned up the older copies

I had already emptied the old in-project `backups/` folder. I still had four earlier staging directories, two manual restore tests and my original `ansible.zip` in `~/homelab/` or its backup folder. I stopped other backup and maintenance jobs and ran [my one-time promotion script](scripts/phase-1/finish-phase1.py) as `izaman` from my home directory.

```bash
cd ~
python3 finish-phase1.py
```

1. I checked the controller, account, directory owners and backup lock. I verified the 14-host receipt and restored its exact snapshot again.
2. I compared all five playbook copies in the restored project archive with the files on disk. I checked the v5 SHA-256 digest and ran the Ansible syntax check.
3. I reviewed the seven cleanup candidates and typed `PROMOTE`. I backed them up under the separate `phase1-legacy` tag, restored that snapshot and compared the paths and file hashes.
4. I saved all five playbooks and `legacy-snapshot.txt` in a private `~/homelab/ansible-originals/phase1-…/` directory. I replaced `playbooks/backup-configs.yml` atomically with v5 and verified its digest again.
5. I retired the v2 through v4 filenames. I removed the seven verified plaintext items individually after checking that their contents had stayed the same. I kept every Restic snapshot.

I left the usual entry point in place, so my existing scripts still call `playbooks/backup-configs.yml`. I didn't run maintenance, update hosts or reboot anything during promotion.

**One recovery detail matters.** I took `5d20beaa` before the rename. Inside that snapshot the tested playbook is still `playbooks/backup-configs-v5.yml`. If I need to recover it, I follow my [restore and rollback notes](backup-and-restore.md). An unfiltered `latest` can select the later legacy cleanup snapshot.
