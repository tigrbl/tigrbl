from google.protobuf import descriptor_pb2, descriptor_pool, message_factory


def link(spec):
    """Build an isolated pool from a complete FileDescriptorSet in dependency order."""
    pool = descriptor_pool.DescriptorPool()
    pending = list(
        descriptor_pb2.FileDescriptorSet.FromString(spec.descriptor_set).file
    )
    loaded = set()
    while pending:
        ready = [f for f in pending if set(f.dependency) <= loaded]
        if not ready:
            raise ValueError("unresolved protobuf descriptor dependencies")
        for f in ready:
            pool.Add(f)
            loaded.add(f.name)
            pending.remove(f)
    descriptor = pool.FindMessageTypeByName(spec.message)
    cls = message_factory.GetMessageClass(descriptor)

    def encode(value):
        if isinstance(value, dict):
            value = cls(**value)
        if not isinstance(value, cls):
            raise ValueError("wrong protobuf descriptor")
        return value.SerializeToString(deterministic=True)

    def decode(data):
        value = cls.FromString(data)
        if not value.IsInitialized():
            raise ValueError("missing required protobuf fields")
        return value

    return encode, decode
