# tigrbl-ops-control

Use `operation("ping", hooks=...)` for an internal Tigrbl operation or
`dispatch(dispatch_spec(), {"type": "ping", "id": 0})` for a direct reply.
ACK requires a caller-supplied status. NACK requires a code and correlation ID.
Validate ownership of IDs against session state before accepting any outcome.
Only a ping calls for a reply. The caller decides which records to send.
No handler writes transport frames or maintains timers.
