# Independent option master approval key

Keep production in paper mode throughout provisioning. Do not store private keys in GitHub, CI, the trading host, or chat.

## Independent approver workstation

Generate an Ed25519 key on a separate trusted workstation:
```sh
umask 077
openssl genpkey -algorithm ED25519 -out approval-private.pem
openssl pkey -in approval-private.pem -pubout -outform DER -out approval-public.der
```

Use Python cryptography to export the raw 32-byte public key:
```python
from pathlib import Path
from cryptography.hazmat.primitives.serialization import load_der_public_key, Encoding, PublicFormat
key = load_der_public_key(Path("approval-public.der").read_bytes())
Path("approval-public.key").write_bytes(key.public_bytes(Encoding.Raw, PublicFormat.Raw))
```

Verify the SHA-256 fingerprint of the public key through an independent authenticated channel before transferring only the public key to the trading host.

## Trading host administrator

After independently verifying the transferred public key, install it:
```sh
sudo install -d -o root -g root -m 0755 /etc/quantgrid/trusted-master
sudo install -o root -g root -m 0644 approval-public.key /etc/quantgrid/trusted-master/approval-public.key
sudo stat /etc/quantgrid/trusted-master/approval-public.key
sudo sha256sum /etc/quantgrid/trusted-master/approval-public.key
```

Confirm the raw key is exactly 32 bytes and the directory is not writable by the trading service. Reject symlinks. Do not enable live trading. Independently review and sign the canonical instrument snapshot using the domain-separated approval_message format. Verify a valid signed bundle and rejection of forged and unsigned bundles in paper mode.

Key rotation requires a separately authorized maintenance procedure; never silently replace a trusted key. Actual provisioning requires access to the independent workstation and trading host.
