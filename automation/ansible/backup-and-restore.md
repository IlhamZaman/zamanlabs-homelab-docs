# How I back up and restore my Ansible configurations

**In use since December 24, 2026** · Alma-MGMT · `playbooks/backup-configs.yml` (v5)

I use this procedure for a standalone backup or a recovery test. I run the commands as `izaman` on `alma-mgmt` from my live automation project. I built this procedure for [Ansible Configuration Revamp, Phase 1](phase-1-configuration-backups.md). I documented the [one-time Restic setup](../../management/restic-on-alma-mgmt.md) separately.

## 1. I check what will run

```bash
cd ~/homelab/ansible
hostname -s
pwd -P
ansible-playbook -i inventory.ini playbooks/backup-configs.yml --syntax-check
ansible-playbook -i inventory.ini playbooks/backup-configs.yml --list-hosts
ansible-playbook -i inventory.ini playbooks/backup-configs.yml --tags preflight
```

I expect the project at `/home/izaman/homelab/ansible` and all 14 members of `linux_maintenance_targets`. I compare the names with [my collection list](phase-1-configuration-backups.md#what-i-collected-from-each-host). The playbook checks the group and count. A one-for-one inventory replacement could still leave me with 14 names.

I use `--tags preflight` to test the controller paths, repository identity, password command, target Python, application paths and required files before allocating staging. I avoid `--check` and partial runs with `--limit`. The playbook rejects check mode and a reduced target set.

## 2. I run the backup by itself

Once preflight passes, I run the same playbook without tags. I leave `maintenance.sh` alone when all I want is a backup.

```bash
ansible-playbook -i inventory.ini playbooks/backup-configs.yml
```

I note the `Backup directory` path and `Verified Restic snapshot` ID. I wait for the restore comparison, receipt, cleanup and lock release before I consider the run finished.

| Checkpoint | What I expect |
|---|---|
| Collection | I see one private run under `~/homelab/ansible-backups/`, a directory per host and a `HOSTS` file. |
| Encryption | Restic saves the run with both `ansible` and `homelab` tags. I check the stored data with `check --read-data` and require a single snapshot for the exact run path. |
| Restore test | I restore that full ID under a fresh `.verify-` directory and compare the whole tree with `diff -qr`. |
| Completion | I keep a `0600` receipt with the full snapshot ID, `Restore comparison passed` and the 14 hostnames. The playbook removes that run's verified plaintext and releases the empty `.backup-active` lock. |
| Recap | I check all 14 rows for `failed=0` and `unreachable=0`. |

A receipt can exist even if a later cleanup task failed. I check the recap and the directory together.

```bash
ls -lah "$HOME/homelab/ansible-backups"
```

## 3. I select the snapshot I actually want

For my first verified v5 run, I use the receipt for `20261224T124821Z-vi28ba5g`. For another run I change `run` to the basename of its receipt without the `.receipt` extension. I keep these variables in the same shell through the restore.

```bash
umask 077
repo="$HOME/homelab/restic-repo"
root="$HOME/homelab/ansible-backups"
run=20261224T124821Z-vi28ba5g
receipt="$root/$run.receipt"
PASS_CMD='/usr/bin/sudo -k -n /usr/bin/systemd-creds decrypt /etc/credstore.encrypted/restic-ansible -'
restic -r "$repo" --password-command "$PASS_CMD" snapshots --host alma-mgmt --tag ansible,homelab
cat "$receipt"
```

I expect the first v5 ID to start with `5d20beaa`. I check that the snapshot path ends in the same run name. I never select an unfiltered `latest` here. I saved older staging folders, test restores and the original ZIP under `phase1-legacy` after the v5 run.

If I lose a receipt, I can still list the tagged snapshots and inspect the path and `HOSTS` for the one I need. I use `snapshots --json` with the same filters to get the full ID. Older v3 snapshots used `COMPLETE` for the host list.

### How I locate a Jellyfin backup after the rename

I use the alias in the selected snapshot’s `HOSTS` file and matching receipt to find the source directory. For example, the old `jellyfin-k3s` directory belongs to **VM 243**, now `jellyfin-k3s-failover`. I confirm VMID 243 and `192.168.1.243` against [my alias table](phase-4-rolling-k3s-updates.md#how-i-match-a-vm-to-an-inventory-entry) and current inventory before I choose a destination. I leave historical snapshots and receipts unchanged.

## 4. I restore outside the live project

For a v5 receipt I use this check to extract the full ID. I handle both line breaks and literal `\n` separators in the host list. I stop if the receipt is incomplete.

```bash
sid=$(python3 - "$receipt" <<'PY'
from pathlib import Path
import re
import sys

lines = Path(sys.argv[1]).read_text().replace("\\n", "\n").rstrip("\r\n").splitlines()
if len(lines) != 16 or lines[1] != "Restore comparison passed":
    raise SystemExit("I need a complete v5 receipt.")
match = re.fullmatch(r"Snapshot ([0-9a-f]{64})", lines[0])
if not match or len(set(lines[2:])) != 14 or not all(lines[2:]):
    raise SystemExit("I need a full snapshot ID and 14 unique hostnames.")
print(match.group(1))
PY
) && restic -r "$repo" --password-command "$PASS_CMD" snapshots "$sid"
```

After matching the displayed host, tags and path to the receipt, I restore into a new private directory. I use the absolute source path under the restore target to find the files.

```bash
test -n "$sid" &&
  restore_dir=$(mktemp -d "$HOME/homelab/restore-test-XXXXXXXX") &&
  restic -r "$repo" --password-command "$PASS_CMD" restore "$sid" --target "$restore_dir" &&
  restored="$restore_dir$root/$run" &&
  test -f "$restored/HOSTS" &&
  printf 'Restored to %s\n' "$restored"
```

I verify the host list against both the receipt and the restored host directories. I also inspect the two archive listings without extracting the files into my working tree.

```bash
python3 - "$receipt" "$restored" <<'PY'
from pathlib import Path
import sys

def names(path):
    return path.read_text().replace("\\n", "\n").rstrip("\r\n").splitlines()

folder = Path(sys.argv[2])
expected = sorted(names(Path(sys.argv[1]))[2:])
actual = sorted(names(folder / "HOSTS"))
dirs = sorted(p.name for p in folder.iterdir() if p.is_dir())
if expected != actual or actual != dirs or len(set(actual)) != 14:
    raise SystemExit("Host list mismatch. I need to review this restore.")
print("All 14 host directories match the receipt and HOSTS.")
PY
tar -tzf "$restored/management/ansible-project-backup.tar.gz" | grep -E '^playbooks/backup-configs.*\.yml$'
tar -tzf "$restored/proxmox/proxmox-config-proxmox.tar.gz" | grep -E '^(pve/storage.cfg|network/interfaces)$'
```

For `5d20beaa` I can recover the tested v5 playbook for inspection without extracting the entire project. That snapshot predates promotion. Its unversioned file was the earlier revision.

```bash
tar -xOzf "$restored/management/ansible-project-backup.tar.gz" \
  playbooks/backup-configs-v5.yml > "$restore_dir/recovered-v5.yml" &&
  diff -q -- "$restore_dir/recovered-v5.yml" "$HOME/homelab/ansible/playbooks/backup-configs.yml"
```

I expect a match against the copy installed on December 24. Later edits can explain a difference. For snapshots taken after promotion I look for `playbooks/backup-configs.yml` in the archive.

I treat a manual restore as sensitive plaintext. I review it in place, preserve the current live file before any replacement and check the service's expected path, owner, mode and SELinux context. My flat copies contain basenames, so I check the [original source paths](phase-1-configuration-backups.md#what-i-collected-from-each-host) first. I never unpack the whole Proxmox archive over a running cluster. I remove my specific test directory once I'm finished with it.

## 5. I review retention without deleting snapshots

Every run has a different source path. I group by host and tags so the full backups share one history. I keep the separate legacy snapshot outside this selection.

```bash
restic -r "$repo" --password-command "$PASS_CMD" forget --dry-run \
  --host alma-mgmt --tag ansible,homelab --group-by host,tags \
  --keep-last 2 --keep-daily 7 --keep-weekly 4 --keep-monthly 6 --keep-yearly 1
```

I left `--dry-run` in the playbook. I haven't enabled automatic expiration or pruning. I monitor disk space on Alma-MGMT because the repository can continue growing.

## If a check fails

| What I see | What I check before retrying |
|---|---|
| Wrong controller, path or host count | I check `hostname -s`, `pwd -P` and the inventory. I review any change to the expected 14 hosts before changing the guard. |
| Python, Homepage or Nginx preflight failure | I repeat the [source checks](phase-1-configuration-backups.md) and review the actual interpreter, Docker mount or Nginx include list. I keep required inputs mandatory. |
| Password prompt or unexpected repository | I check the [credential and repository](../../management/restic-on-alma-mgmt.md) before retrying. I leave the repository intact. |
| `.backup-active` already exists | I check for an active backup, maintenance or promotion process. Only after confirming a stale, empty directory do I use `rmdir "$HOME/homelab/ansible-backups/.backup-active"`. I handle Restic's own locks separately. |
| Snapshot exists but comparison failed | I keep the private staging directory, inspect the exact snapshot path and restore again into a fresh directory. I compare the two trees before considering cleanup. |
| A job stopped unexpectedly | I check for leftover private staging, temporary restores and source-side archives. I account for each path before removing anything. |

## How I would roll back the playbook

I kept a private `phase1-` directory under `~/homelab/ansible-originals/` with all five playbooks and the legacy snapshot ID. I haven't needed to roll back. If a regression prevents backups, I stop other jobs, save a copy of the current playbook and review the saved v4 file against it.

I syntax-check the candidate with the live inventory, install the reviewed copy under the canonical filename and run preflight again. I then test the standalone backup and manually restore its exact snapshot. **v4 leaves plaintext staging behind.** I use the v4 comparison from my [Restic setup notes](../../management/restic-on-alma-mgmt.md) before considering any cleanup. I keep the existing encrypted snapshots throughout.
