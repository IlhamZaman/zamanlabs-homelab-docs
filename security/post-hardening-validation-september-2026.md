> [!NOTE]
> **Historical VMID:** This September 2026 evidence correctly refers to Minecraft VMID `108` at the time. After the [November 2026 migration](../proxmox/vmid-renumbering-and-resource-pools.md), that guest is **`207`**, now named **Minecraft-Server-1**. The original security findings are unchanged.

# September 2026 Post-Hardening Security Validation

**Status:** No successful compromise confirmed in the evidence reviewed  
**Scope:** Public HTTPS services, Ubuntu Gateway/Nginx evidence, SSH exposure, application hosts, Minecraft validation, and supporting homelab systems

> [!IMPORTANT]
> This is an evidence record, not a claim that the environment is invulnerable. Conclusions are limited to the systems, logs, and tests available in each review window.

## Purpose

After the September hardening work, I performed follow-up investigations to verify that the exposed services were behaving as intended and to determine whether observed Internet scanning had resulted in a successful compromise.

The reviews combined read-only host checks, service validation, targeted log searches, and controlled external reconnaissance/exploitation attempts against the intended public surfaces.

## System-Wide Validation: September 19-21

The primary system-wide evidence window was:

```text
2026-09-19 19:27:39 EDT
through
2026-09-21 10:00:26 EDT
```

Eleven of twelve requested systems were verified. Minecraft Server 2 could not be validated because Proxmox VM `108` was stopped during the review. Its authentication and world-entry evidence was therefore unavailable, so it is recorded as **unverified**, not passed.

Within that window, Nginx contained:

- `6,322` parseable requests
- `1,231` high-confidence discovery/admin/RCE probes
- `784` secret/configuration-discovery requests
- `3` RCE-oriented requests in the final classified set

The investigation found no evidence of:

- successful command execution
- successful secret disclosure
- malicious files or webshells
- unauthorized backend authentication
- unexpected listeners attributable to compromise
- a compromised Nginx process
- successful external SSH authentication

Minecraft Server 2 remained the material unresolved coverage gap because the VM was stopped.

## Later Public-Web / Nginx Review

A later public-web investigation, which included hostile traffic observed on September 26, expanded the Nginx-focused classification totals. That review recorded:

| Category | Observed requests | Evidence-based interpretation |
|---|---:|---|
| Secret/configuration discovery | 1,864 | Included `.env`, `.git`, and credential-path probes. HTTP `200` responses were compared with application fallback behavior and were not treated as proof of file disclosure by status code alone. |
| CGI/debug/RCE-style probes | 58 | Included traversal, CGI, actuator, debug, and related requests. No command-execution or persistence evidence was established. |
| `php://` LFI probes | 10 | Nine were rejected with HTTP `444`; one PHP-CGI-oriented request returned `404`. No targeted `pearcmd`, `phpunit`, or `index1` match was found in the reviewed evidence. |

Some scanner requests received HTTP `200` because an application or SPA fallback route returned a normal page. Those responses were evaluated against response behavior and host evidence rather than being labeled successful exploitation solely from the HTTP status.

## Architecture and Hardening Controls Re-Validated

The follow-up work remained consistent with the September hardening baseline:

- File Browser stayed on the public Nginx path with narrow sensitive-path protection.
- Jellyfin stayed on the public Nginx path rather than Cloudflare Tunnel.
- Immich remained healthy after its `.env` permission reduction.
- Authentication limits remained scoped to the verified login endpoints instead of being applied globally.
- Gateway SSH remained restricted to Alma-MGMT.
- Gateway Node Exporter remained restricted to the Monitoring LXC.
- Cloudflare Tunnel remained healthy after stale-route cleanup.
- Structured incident logging provided the evidence used for the Nginx investigations.

## Important Limitations

- Minecraft Server 2 was stopped during the system-wide validation and could not be verified.
- Log evidence can show what was recorded, not activity that left no available artifact.
- An HTTP status code is not sufficient by itself to prove or disprove exploitation. Response content and host evidence must be considered together.
- Source-country attribution was not part of the evidence set, so no country-of-origin conclusion should be drawn from these reviews.
- These investigations do not replace future patching, monitoring, backup validation, or restoration testing.

## Result

The September reviews confirmed sustained automated reconnaissance and exploit attempts against the public edge. Within the systems and evidence actually reviewed, no successful compromise, secret disclosure, command execution, unauthorized SSH access, webshell, or backend takeover was established.

Future investigations should keep the same evidence-first standard: distinguish scanner noise from exploit success, verify suspicious `200` responses against actual content, and record untested systems separately from passed systems.
