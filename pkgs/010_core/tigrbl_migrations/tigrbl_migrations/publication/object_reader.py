"""Read-only object sessions backed by a committed migration catalog."""

from dataclasses import replace

from tigrbl_core._spec.engine_session_spec import EngineSessionSpec

from .s3 import options


class _PublicationSession:
    def __init__(self, engine, provider, spec=None):
        self._provider = provider
        self._snapshot = None
        super().__init__(engine, replace(spec or EngineSessionSpec(), read_only=True))

    def apply_spec(self, spec):
        super().apply_spec(replace(spec or EngineSessionSpec(), read_only=True))

    def _objects(self):
        self._require_open_session()
        if self._snapshot is None:
            self._snapshot = self._provider.snapshot()
        return self._snapshot

    def get_object(self, key):
        key = self._provider.clean(key, name="key")
        try:
            return self._objects()[key]
        except KeyError:
            raise FileNotFoundError(key) from None

    def object_exists(self, key):
        return self._provider.clean(key, name="key") in self._objects()

    def head_object(self, key):
        return {"ContentLength": len(self.get_object(key))}

    def list_objects(self, prefix=""):
        prefix = self._provider.clean(prefix, name="prefix", allow_empty=True)
        return sorted(key for key in self._objects() if key.startswith(prefix))

    def get_cas(self, address):
        raise RuntimeError(
            "catalog mode does not expose direct content-addressed objects"
        )

    cas_exists = get_cas


def build_reader(engine, mapping, session_type, provider_factory, clean):
    provider = provider_factory(engine, options(mapping, clean), clean)

    class SnapshotSession(_PublicationSession, session_type):
        pass

    def factory(session_spec=None):
        return SnapshotSession(engine, provider, session_spec)

    return engine, factory
