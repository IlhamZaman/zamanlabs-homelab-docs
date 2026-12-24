# How I set up Restic on Alma-MGMT

**December 24, 2026** · AlmaLinux 10, VM 252 · Restic 0.19.1 · systemd 257

I wanted to prove that I could get my Ansible configuration files back before I let the playbook remove a single plaintext copy. I used the completed v3 collection for the first test and a fresh v4 collection for the unattended one.

I did this setup once as `izaman` on [Alma-MGMT](almalinux-management-vm.md). I documented how I integrated Restic into the playbook in [Ansible Configuration Revamp, Phase 1](../automation/ansible/phase-1-configuration-backups.md). I keep my [current backup and restore commands](../automation/ansible/backup-and-restore.md) separate from these installation notes.

## 1. I checked the controller and picked a location

Restic wasn't installed when I first checked. I installed it with DNF and checked which filesystem held my home directory.

```bash
sudo dnf install -y restic
restic version
df -h "$HOME"
```

I had roughly 35 GiB available on the root filesystem. I had no dedicated NFS share mounted on Alma-MGMT, so I kept the repository locally. The [Proxmox backup share on TrueNAS](../proxmox/proxmox-backups-to-truenas-nfs.md) serves a different purpose.

| Location on Alma-MGMT | What I keep there |
|---|---|
| `~/homelab/ansible/` | My working Ansible project |
| `~/homelab/ansible-backups/` | Private staging for the current run and receipts for completed v5 runs |
| `~/homelab/restic-repo/` | My encrypted Restic repository |
| `~/homelab/ansible-originals/` | My private playbook rollback copies |
| `/etc/credstore.encrypted/restic-ansible` | The encrypted credential I use for unattended access |

All of these paths are on the same VM. If I lose its disk, I need an independent copy of the repository and a way to unlock it. I left off-host replication for a separate change.

## 2. I initialized the repository once

I used a separate password for Restic. I keep the recovery password out of my playbooks, shell history and Git. I need to be able to retrieve it independently of Alma-MGMT.

```bash
umask 077
repo="$HOME/homelab/restic-repo"
mkdir -p "$repo"
chmod 700 "$repo"
restic -r "$repo" init
```

I recorded the repository ID prefix `fcd8a278`. My playbook checks this prefix before it creates a run directory. If Restic can't find my existing repository, I check the path and underlying storage first. Initializing a new repository would give me an empty backup history and a different ID.

## 3. I saved the first 14-host collection by hand

These commands use the v3 staging directory that existed during setup. I retired it after the final recovery check.

```bash
BACKUP="$HOME/homelab/ansible-backups/20261224T094905Z-mzbarpbp"
restic -r "$repo" backup "$BACKUP" --tag ansible --tag homelab
restic -r "$repo" snapshots
restic -r "$repo" check --read-data
```

I saw snapshot `ebf08fcd` with 59 files and 19 directories. Restic read both data packs and reported no errors. I wanted a second check against the source files on disk.

## 4. I restored into an empty directory and compared both trees

My repository had only one snapshot at this point, so I used `latest`. I use the equivalent explicit ID below because my repository now also contains the legacy cleanup snapshot.

```bash
RESTORE_DIR=$(mktemp -d "$HOME/homelab/restore-test-XXXXXXXX") &&
  restic -r "$repo" restore ebf08fcd --target "$RESTORE_DIR" &&
  diff -qr -- "$BACKUP" "$RESTORE_DIR$BACKUP" &&
  echo "RESTORE VERIFIED SUCCESSFULLY"
```

Restic recreated the absolute source path beneath my temporary directory. That's why I joined `$RESTORE_DIR` and `$BACKUP`. Comparing only the two top-level directories would have put me several levels above the restored files.

```bash
find "$RESTORE_DIR$BACKUP" -type f | wc -l
find "$RESTORE_DIR$BACKUP" -type f ! -perm 600 -print
find "$RESTORE_DIR$BACKUP" -type d ! -perm 700 -print
```

The comparison passed. I counted 59 regular files and neither permission check printed a path. These modes describe the protected backup copies. I still have to check the intended owner, permissions and destination when recovering a live service.

## 5. I set up an encrypted credential for unattended backups

I checked which tools were available. Typing `systemd --version` in my shell gave me `command not found`. I got the version from `systemd-creds` and confirmed the executables I actually needed were present.

```bash
systemd-creds --version
command -v systemd-creds systemd-ask-password restic
sudo -n true
```

I created a root-only directory. I entered my **existing** Restic password at the hidden prompt and passed it directly to `systemd-creds`. I only used this provisioning step when creating the credential.

```bash
sudo mkdir -p /etc/credstore.encrypted
sudo chmod 700 /etc/credstore.encrypted
cred=/etc/credstore.encrypted/restic-ansible
set -o pipefail
sudo -v &&
  systemd-ask-password "Enter existing Restic repository password:" |
  sudo -n systemd-creds encrypt --with-key=host - "$cred" &&
  sudo chown root:root "$cred" &&
  sudo chmod 600 "$cred" &&
  sudo ls -l "$cred"
```

I saw a warning that `/var/lib/systemd/credential.secret` was on unencrypted storage. The credential file was encrypted with the host key, and I confirmed `root:root` and `0600` on the file. Anyone with sufficient access to both the host key and credential could recover the password. I didn't enable TPM binding or full-disk encryption as part of this change.

I tested the complete password command through Restic so the decrypted password stayed out of my terminal.

```bash
repo="$HOME/homelab/restic-repo"
PASS_CMD='/usr/bin/sudo -k -n /usr/bin/systemd-creds decrypt /etc/credstore.encrypted/restic-ansible -'
restic -r "$repo" --password-command "$PASS_CMD" snapshots
```

I saw the same repository and the first snapshot without a password prompt. I used `-k -n` so this test couldn't rely on cached sudo authentication or stop for interactive input. I didn't need a plaintext `.env` file. I treat permission to run this decrypt command as access to my backup password.

## 6. I checked the first backup Ansible sent to Restic

After running v4, I saw a second snapshot, `7b33bade`. I used the password command for the restore too.

```bash
ORIGINAL="$HOME/homelab/ansible-backups/20261224T122159Z-7jqbe62l"
RESTORE_DIR=$(mktemp -d "$HOME/homelab/restore-test-XXXXXXXX") &&
  restic -r "$repo" --password-command "$PASS_CMD" restore 7b33bade --target "$RESTORE_DIR" &&
  diff -qr --exclude=COMPLETE -- "$ORIGINAL" "$RESTORE_DIR$ORIGINAL" &&
  echo "AUTOMATED RESTORE VERIFIED SUCCESSFULLY"
```

The comparison passed. I excluded `COMPLETE` because v4 wrote it after Restic saved the snapshot. The `HOSTS` file was already inside the snapshot. In v5 I moved the receipt outside the run directory and compared everything.

## If I lose access to the credential

I stop automatic backups and check the repository path, ownership, host key and sudo access. If I still have the repository and its original password, I can test a manual unlock without the host-bound credential.

```bash
restic -r "$HOME/homelab/restic-repo" snapshots --tag ansible,homelab
```

I enter the password at the prompt, verify the repository and restore a known snapshot into a private test directory. I only replace the automation credential after manual recovery works. If I recover onto another host, I need its own credential setup. Copying the encrypted credential alone leaves me without the original host key.
