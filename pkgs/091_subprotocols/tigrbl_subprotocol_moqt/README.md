# tigrbl-subprotocol-moqt

Experimental declaration for `moqt-23`. Call `registration()` to obtain the explicit mapping. This wheel does not install a server, register a route, or advertise peer conformance.

The control module implements [draft 23](https://datatracker.ietf.org/doc/html/draft-ietf-moq-transport-23) vi64 integers, incremental control boundaries and first-SETUP ordering. Message bodies remain opaque. Session linking fails until the draft-specific stream parsers and lifecycle handlers exist.
