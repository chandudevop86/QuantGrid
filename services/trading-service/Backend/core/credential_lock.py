"""Process-local synchronization for credential publication and settings snapshots."""
from threading import RLock

DHAN_CREDENTIAL_LOCK = RLock()
