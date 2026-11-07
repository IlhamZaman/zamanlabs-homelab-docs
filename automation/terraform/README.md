# Terraform

Terraform provisions VM infrastructure. The implementation and troubleshooting record is maintained in [Terraform and Ansible Ubuntu VM workflow](../../management/terraform-ansible-ubuntu-vm-workflow.md).

## Post-VMID Reorganization Note (November 2026)

All 11 Proxmox guests were renumbered to match their IP address's final octet. Terraform is reported operational after the migration, but configuration and state references should be checked with a reviewed `terraform plan` before future applies. See the [VMID migration record](../../proxmox/vmid-renumbering-and-resource-pools.md) for the full old-to-new mapping and automation considerations. Do not assume historical numeric guest IDs in earlier setup notes still identify the same VM.
