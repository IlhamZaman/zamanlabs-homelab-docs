# TrueNAS 25.10.8 Security Update

**Date:** December 5, 2026  
**Security remediation:** HSH-P2-002 (Zaman Labs Security Hardening Audit: Phase II)  
**Status:** Remediated

## 1. Objective and environment

I updated my TrueNAS installation from `25.10.7` to `25.10.8` to address the outdated storage operating system identified during my Phase II security audit. I chose an incremental update within the existing Goldeye release family rather than migrating my storage infrastructure.

| Component | Configuration |
|---|---|
| Proxmox guest | TrueNAS, VMID 253 |
| LAN address | `192.168.1.253` |
| Previous version | `25.10.7` |
| Current version | `25.10.8` |
| Storage architecture | LSI HBA passthrough, eight physical drives, RAIDZ3 |
| Dependent services | SMB, NFS, Immich, Jellyfin, File Browser, Proxmox backups |
| Remote administration | Existing Cloudflare Access and Proxmox management interfaces |

My existing storage architecture is documented in [TrueNAS HBA passthrough, RAIDZ3, and SMB](truenas-hba-raidz3-smb.md).

## 2. Security update

I completed the upgrade to TrueNAS `25.10.8` and retained my existing storage and application configuration. The update addressed HSH-P2-002, which identified the security fixes missing from my previous `25.10.7` installation.

My maintenance workflow for this release was based on the supported TrueNAS web interface rather than manually upgrading operating-system packages:

1. Check the TrueNAS pool health, Proxmox VM console access, and recovery prerequisites before installation.
2. Use **System → Update** and select the `25.10.8` maintenance release.
3. Install the update and allow TrueNAS to complete its normal reboot.
4. Verify the installed release and confirm that storage and dependent services work again.

For future maintenance, I keep TrueNAS configuration exports (including the password secret seed), boot environments, and recovery material separate from this public repository. I treat a boot environment as operating-system recovery, not as a backup of my data disks. I also keep storage-pool feature upgrades separate from routine security updates.

## 3. Post-update validation

After the update, I confirmed that everything was working properly. I use the following read-only checks as a reference for validating this maintenance operation and future updates.

On TrueNAS:

```bash
sudo midclt call system.version
uname -r
sudo zpool status
sudo zpool list
sudo zfs list
```

The expected software version is `TrueNAS-25.10.8`. I check that the storage pool is online and the expected datasets remain accessible.

On Proxmox:

```bash
qm status 253
pvesm status
```

My service validation covers SMB and NFS availability, Proxmox backup storage, Immich media access, Jellyfin playback, File Browser, the read-only TrueNAS widget in Homepage, and my existing monitoring stack. I did not record separate command outputs or per-service test results in this maintenance record; my recorded completion is the successful version update and overall service health.

## 4. Remediation result

| Control | Before | After |
|---|---|---|
| TrueNAS software | `25.10.7` | `25.10.8` |
| HSH-P2-002 | Open | Remediated |
| Storage and dependent service availability | Operational | Operational following the update |

I consider HSH-P2-002 remediated as of December 5, 2026. This brings my Phase II remediation progress to two of eighteen findings, including the earlier [Homepage hardening](../monitoring/homepage-dashboard.md).

The software update does not resolve the separate ransomware resilience and backup isolation finding (HSH-P2-003), nor does it establish that backups can be restored successfully.

## References

- [TrueNAS 25.10 documentation](https://www.truenas.com/docs/scale/25.10/)
- [Proxmox backups to TrueNAS NFS](../proxmox/proxmox-backups-to-truenas-nfs.md)
