# tigrbl-subprotocol-mqtt

Experimental declaration for `mqtt`. Call `registration()` to obtain the explicit mapping. This wheel does not install a server, register a route, or advertise peer conformance.

PacketReader handles Remaining Length across binary messages. The session module accepts a narrow MQTT 5 subset with clean start, nonempty client IDs, no incoming properties, authorized exact QoS 0 subscriptions and publications, ping and disconnect. Applications supply authorization, keep-alive scheduling and broker delivery.
