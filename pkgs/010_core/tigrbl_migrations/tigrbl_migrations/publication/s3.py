"""Fenced publication of a SQLite migration image in one S3 object."""

import json
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from email.utils import parsedate_to_datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from botocore.exceptions import ClientError
from tigrbl_core._spec.migration_capabilities import MigrationCapabilities

from tigrbl_migrations import SQLiteMigrationProvider
from tigrbl_migrations.errors import LockError
from tigrbl_migrations.publication.capabilities import versioned_capabilities

_MAX_IMAGE = 16 * 1024 * 1024
_MAX_HEADER = 4096
_TABLE = "objects"


def _status(error):
    while error is not None:
        if isinstance(error, ClientError):
            return error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        error = error.__cause__
    return None


def _clock(response):
    date = response["ResponseMetadata"]["HTTPHeaders"]["date"]
    return int(parsedate_to_datetime(date).timestamp())


def options(mapping, clean):
    config = mapping or {}
    key = config.get("publication_key")
    if key is not None:
        clean(key, name="publication_key")
        if config.get("cas") or config.get("put_options"):
            raise ValueError(
                "publication_key requires catalog mode without direct CAS or put_options"
            )
    return key


def require_conditional_model(model):
    members = model.operation_model("PutObject").input_shape.members
    if not {"IfMatch", "IfNoneMatch"}.issubset(members):
        raise ValueError("publication requires an SDK supporting conditional PutObject")


def boto_capabilities(spec, clean):
    from botocore.session import get_session

    def service_model():
        client = (spec.mapping or {}).get("client")
        if client is not None:
            return client.meta.service_model
        return get_session().get_service_model("s3")

    return migration_capabilities(spec, service_model, clean)


def migration_capabilities(spec, service_model, clean):
    try:
        if options(spec.mapping, clean) is None:
            return MigrationCapabilities()
        require_conditional_model(service_model())
    except (AttributeError, TypeError, ValueError):
        return MigrationCapabilities()
    return versioned_capabilities()


@dataclass(frozen=True)
class _State:
    fence: int = 0
    owner: str | None = None
    expires: int = 0
    image: bytes = b""


class S3MigrationProvider:
    """A single conditional record carries both the renewable authority and image."""

    lease_seconds = 120

    def __init__(self, bucket, key, get, put, head_bucket, clean):
        self.clean = clean
        self.bucket = bucket
        self.key = key
        self._get = get
        self._put = put
        self._head_bucket = head_bucket

    def _read(self):
        try:
            response, body = self._get(Bucket=self.bucket, Key=self.key)
        except (ClientError, FileNotFoundError) as error:
            if _status(error) != 404:
                raise
            return None, _State(), _clock(self._head_bucket(Bucket=self.bucket))
        header, separator, image = body.partition(b"\n")
        if not separator or len(header) > _MAX_HEADER or len(image) > _MAX_IMAGE:
            raise ValueError("invalid S3 migration publication")
        fields = json.loads(header)
        if fields.pop("format", None) != 1 or not fields.pop("nonce", None):
            raise ValueError("invalid S3 migration publication format")
        state = _State(image=image, **fields)
        tag = response["ETag"]
        if (
            not tag
            or type(state.fence) is not int
            or state.fence < 0
            or type(state.expires) is not int
        ):
            raise ValueError("invalid S3 publication generation")
        return tag, state, _clock(response)

    def _write(self, tag, state):
        envelope = json.dumps(
            {
                "format": 1,
                "nonce": uuid4().hex,
                "fence": state.fence,
                "owner": state.owner,
                "expires": state.expires,
            }
        ).encode()
        try:
            self._put(
                Bucket=self.bucket,
                Key=self.key,
                Body=envelope + b"\n" + state.image,
                **({"IfNoneMatch": "*"} if tag is None else {"IfMatch": tag}),
            )
        except (ClientError, OSError) as error:
            if _status(error) in {409, 412}:
                raise LockError("S3 publication generation changed") from error
            raise

    @staticmethod
    @contextmanager
    def _catalog(image):
        with TemporaryDirectory(prefix="tigrbl-s3-migration-") as directory:
            path = Path(directory) / "catalog.sqlite"
            if image:
                path.write_bytes(image)
            yield SQLiteMigrationProvider(path)

    def _acquire(self):
        tag, current, now = self._read()
        if current.owner is not None and now < current.expires:
            raise LockError("S3 publication is already leased")
        owned = replace(
            current,
            fence=current.fence + 1,
            owner=uuid4().hex,
            expires=now + self.lease_seconds,
        )
        self._write(tag, owned)
        return owned

    def _commit(self, owned, image):
        tag, current, now = self._read()
        if (
            current.owner != owned.owner
            or current.fence != owned.fence
            or now >= current.expires
        ):
            raise LockError("S3 publication lost its lease or writer fence")
        self._write(tag, replace(current, owner=None, expires=0, image=image))

    def _release(self, owned):
        tag, current, _ = self._read()
        if current.owner == owned.owner and current.fence == owned.fence:
            self._write(tag, replace(current, owner=None, expires=0))

    @contextmanager
    def transaction(self):
        owned = self._acquire()
        committed = False
        try:
            with self._catalog(owned.image) as local:
                with local.transaction() as db:
                    yield db
                    pages = db.execute("PRAGMA page_count").fetchone()[0]
                    size = db.execute("PRAGMA page_size").fetchone()[0]
                    if pages * size > _MAX_IMAGE:
                        raise ValueError("S3 catalog exceeds the 16 MiB limit")
                    _objects(db, self.clean)
                self._commit(owned, Path(local.path).read_bytes())
                committed = True
        finally:
            if not committed:
                # A failed cleanup leaves an expiring lease, never an unconditional write.
                with suppress(ClientError, OSError, LockError):
                    self._release(owned)

    @contextmanager
    def inspect(self):
        _, state, _ = self._read()
        with self._catalog(state.image) as local, local.inspect() as inspected:
            yield inspected

    def snapshot(self):
        with self.inspect() as (db, _):
            return {} if db is None else _objects(db, self.clean)


def _objects(db, clean):

    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? COLLATE NOCASE",
        (_TABLE,),
    ).fetchone():
        return {}
    columns = {row[1] for row in db.execute("PRAGMA table_info(objects)")}
    if not {"key", "value"}.issubset(columns):
        raise ValueError("objects table requires key and value columns")
    result = {}
    for key, value in db.execute("SELECT key, value FROM objects"):
        if (
            clean(key, name="object key") != key
            or key in result
            or not isinstance(value, bytes)
        ):
            raise ValueError(
                "objects table requires unique canonical keys and binary values"
            )
        result[key] = value
    return result


def check_content_length(response):
    if response["ContentLength"] > _MAX_IMAGE + _MAX_HEADER + 1:
        raise ValueError("S3 migration publication exceeds the size limit")


def boto_provider(engine, key, clean):
    client = engine.client
    require_conditional_model(client.meta.service_model)

    def read(**kwargs):
        response = client.get_object(**kwargs)
        with response["Body"] as body:
            check_content_length(response)
            data = body.read()
        return response, data

    return S3MigrationProvider(
        engine.bucket,
        engine.object_key(key),
        read,
        client.put_object,
        client.head_bucket,
        clean,
    )


def migration_provider(spec, connect, provider_factory, clean):
    key = options(spec.mapping, clean)
    if key is None:
        raise ValueError(
            f"engine {spec.kind!r} has no migration provider without publication_key"
        )
    return provider_factory(connect(spec.mapping, spec), key, clean)
