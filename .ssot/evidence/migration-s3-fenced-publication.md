# S3 and S3FS fenced migration provider evidence

The versioned adapter is opt-in via publication_key. The authoritative record
holds the committed SQLite image, owner, store-clock expiry, monotonic writer
fence, and a unique write nonce. Acquisition, commit, takeover, and release
use conditional PUT on that record. A different owner cannot commit or clear
the successor's lease. Sessions built through EngineSpec read the configured
catalog's objects table while direct modes retain unsupported migration DDL.

On disposable MinIO, 47 targeted tests passed, including both registered
provider lifecycles and real expiry, takeover, stale publication rejection,
failed-upgrade recovery, downgrade, reapply, and pinned reads. Five cases
passed with boto3 1.35.0 and botocore 1.35.99. Five passed with s3fs 2024.6.0.
Botocore 1.35.0 lacks the required conditional PUT parameters, so publication
mode is disabled there. This does not establish behavior on other services.

The candidate inventory independently covers nine of 29 packages. It is a
provider candidate against the master baseline. Releases and hosted workflow
definitions are outside scope.
