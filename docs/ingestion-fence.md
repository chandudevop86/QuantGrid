# Production candle-ingestion readiness fence

Production-like environments require a private shared ingestion-fence directory
(default: `/var/lib/quantgrid/ingestion-fence`). The EC2 deployment's root-run
backend and worker share `/var/lib/quantgrid`; Compose uses the existing shared
data volume at `/app/data/ingestion-fence`. Both processes must use the same
directory and UID, and filesystem locking must operate across them. The worker
creates the private directory when ingestion runs. Missing, inaccessible or
unsafe records fail closed for market-live and opening/closing pending readiness.
Multi-host installations must provide a suitable shared filesystem and validate
locking before release; a separate local directory on each host is not valid.

Before a provider request, the worker writes and fsyncs a closed marker with
a new attempt ID, then invalidates Redis. Success requires persistence, matching
attempt ID, successful Redis publication and atomic durable marker publication.
Readers require matching unexpired positive records from both stores and refuse
readiness while publication is in progress. A writer that cannot update Redis
leaves the independent marker closed. A superseded attempt cannot restore
readiness. A filesystem write failure attempts Redis invalidation too; simultaneous
failure to write both independent stores can preserve a previous verified record
only until its original 120-second expiry. There is no guarantee of instantaneous
revocation under simultaneous writer-side failure of both stores.

Local/dev/test environments without the optional shared directory retain the
legacy test/development Redis path. Set `QUANTGRID_INGESTION_FENCE_DIR` to test
the independent fence in those environments. Production does not fall back to
legacy Redis success. This does not authorize a deployment or live trading.
