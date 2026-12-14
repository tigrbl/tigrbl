# S3 and S3FS conditional publication boundary

This verification starts from master at 7dc38d9a. A disposable MinIO
RELEASE.2025-07-23T15-54-02Z served the combined Python 3.12 test run.
Forty tests passed, including six real-service probe cases, twelve existing
object-engine package tests, and 22 unsupported-registration cases.

The boto3 and S3FS paths accepted conditional creation and replacement and
rejected stale writes with HTTP 412. Registry-built object sessions read the
winner through their existing get_object interface. A test-only SQLite catalog
ran the shared upgrade, failure recovery, downgrade, and reapply lifecycle
over a single conditional S3 publication object. Readers observed the committed
image during staging. The test deliberately demonstrates that the separate lock
object survives an abandoned writer and prevents recovery.

S3 and S3FS still report migrations unsupported. The probe does not register a
migration provider or change the engine inventory. A qualifying provider needs
recoverable ownership before planning and fencing at commit. A separate lock
object cannot be checked atomically by a conditional PUT of the catalog.
The next design should put lease ownership and the authoritative generation in
one conditional metadata object, use unique generations even for identical
payloads, and prove expiry, takeover, and stale-owner rejection. Confirm the
supported SDK floors expose both conditional PUT parameters before advertising
provider support. Other compatible services and AWS S3 were not exercised.
