# Automatic Dhan credential reads

This feature depends on the shared reader in PR #241. It works with existing credentials or replacements supplied by an authorized operator. An expired token still requires a fresh token from Dhan.

## Configuration

Set `QUANTGRID_DHAN_SHARED_ENV_FILE` on both the API and worker to the same absolute path on a shared filesystem, outside the repository. Use a dedicated private directory and the same service user for both processes. The file must be a regular file owned by that user with mode 0600. Mount the directory so atomic file replacement is visible to both processes. Restart services after changing their environment configuration.

An admin or ops user can save a valid pair through **Dhan Login**. For external provisioning, publish both `QUANTGRID_BROKER_CLIENT_ID` and `QUANTGRID_BROKER_ACCESS_TOKEN` together by atomic replacement, one unquoted KEY=value per line. Never commit the file or share its contents in logs or chat.

## Verification

Open `/dhan-login`. With Dhan selected or no provider selected, shared mode shows a masked ID after successful authentication. The visible page checks status every 30 seconds and on tab return. The next credential read picks up an atomic replacement without restarting. Already open streams may need to reconnect. Missing or unsafe files block authentication even if process credentials exist.

This status check does not select a live execution provider or change trading permissions. To revert, restore the prior environment configuration on both services and restart them. Verify the resulting masked status before use.
