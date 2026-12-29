"""Narrow, named NoSQL reads using optional vendor providers.

Redis: a prefix-scoped bounded byte read (GETRANGE of max+1 bytes, no raw
commands). MongoDB: scalar equality, fixed collection and fixed projection,
one document only. No arbitrary URI, command, query document, filter operator,
pipeline, writes or user-chosen destination. Optional integrations are not
verified against live vendor servers in this release.

Cassandra, DynamoDB, Elasticsearch and other non-SQL systems require their
own trusted host typed-capability adapters (not DB-API emulation). A service
must register only its authorized profiles/operations; backend RBAC, DNS and
egress controls, vendor buffering, certificate trust and deployment testing
remain operator responsibilities.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
import importlib
import importlib.util
import re
from typing import Any

from .database import (DatabaseError, DriverStatus, _name, _host, _valid_text,
                       _bounded_int, _value_size, _call, _quiet, _SQL_TYPES, MAX_CELL)

_KEY = re.compile(r"[A-Za-z0-9_.-]{1,128}\Z")
_PREFIX = re.compile(r"[A-Za-z0-9_.:-]{1,128}:\Z")


@dataclass(frozen=True, slots=True)
class NoSQLProfile:
    name: str
    driver: str
    host: str
    port: int
    credential: str = field(repr=False)
    database: int | str
    connect_timeout: int = 5
    statement_timeout: int = 5
    ca_file: str | None = None


@dataclass(frozen=True, slots=True)
class _RedisGet:
    prefix: str
    maximum: int


@dataclass(frozen=True, slots=True)
class _MongoFind:
    collection: str
    key_field: str
    param_type: type
    columns: tuple[tuple[str, type], ...]
    maximum: int


def _redis(p: NoSQLProfile, secret: Mapping[str,str]) -> Any:
    m = importlib.import_module("redis")
    return m.Redis(host=p.host, port=p.port or 6379, db=p.database,
                   username=secret["user"], password=secret["password"],
                   ssl=True, ssl_cert_reqs="required", ssl_check_hostname=True,
                   ssl_ca_certs=p.ca_file, decode_responses=False,
                   socket_connect_timeout=p.connect_timeout,
                   socket_timeout=p.statement_timeout, max_connections=1)


def _mongo(p: NoSQLProfile, secret: Mapping[str,str]) -> Any:
    m = importlib.import_module("pymongo")
    options: dict[str, Any] = dict(host=p.host, port=p.port or 27017,
                    username=secret["user"], password=secret["password"],
                    authSource=p.database, tls=True, tlsAllowInvalidCertificates=False,
                    tlsAllowInvalidHostnames=False, directConnection=True,
                    serverSelectionTimeoutMS=p.connect_timeout * 1000,
                    connectTimeoutMS=p.connect_timeout * 1000,
                    socketTimeoutMS=p.statement_timeout * 1000, maxPoolSize=1)
    if p.ca_file:
        options["tlsCAFile"] = p.ca_file
    return m.MongoClient(**options)


class NoSQLRegistry:
    """Trusted named read capabilities; no vendor operations for a general VM.

    Optional trusted factories make it possible to test adapter contracts or
    integrate an operator-owned compatible client. Factory authors are
    responsible for equivalent TLS, endpoint and authorization controls.
    """
    def __init__(self, credential_resolver: Callable[[str], Mapping[str,str]], *,
                 redis_factory: Callable[[NoSQLProfile, Mapping[str,str]], Any] | None = None,
                 mongo_factory: Callable[[NoSQLProfile, Mapping[str,str]], Any] | None = None):
        if not callable(credential_resolver) or (redis_factory is not None and not callable(redis_factory)) or (
                mongo_factory is not None and not callable(mongo_factory)):
            raise DatabaseError("invalid NoSQL provider configuration")
        self._resolver = credential_resolver
        self._factories = {"redis": redis_factory or _redis, "mongodb": mongo_factory or _mongo}
        self._modules = {"redis": None if redis_factory else "redis", 
                         "mongodb": None if mongo_factory else "pymongo"}
        self._profiles: dict[str, NoSQLProfile] = {}
        self._gets: dict[tuple[str,str], _RedisGet] = {}
        self._finds: dict[tuple[str,str], _MongoFind] = {}

    def driver_status(self) -> tuple[DriverStatus, ...]:
        output = []
        for name, module in sorted(self._modules.items()):
            if module is None:
                installed, integration = True, "trusted external adapter; host must verify"
            else:
                try:
                    installed = importlib.util.find_spec(module) is not None
                except (ImportError, ModuleNotFoundError, ValueError):
                    installed = False
                integration = "live TLS integration tested (tests/test_live_databases.py)"
            output.append(DriverStatus(name,module or "(host)",installed,"typed capability",False,integration))
        return tuple(output)

    def add_profile(self, p: NoSQLProfile) -> None:
        if type(p) is not NoSQLProfile or not _name(p.name) or p.name in self._profiles:
            raise DatabaseError("invalid or duplicate NoSQL profile")
        if type(p.driver) is not str or p.driver not in self._factories or not _host(p.host):
            raise DatabaseError("unknown or invalid trusted NoSQL provider")
        _bounded_int(p.port,0,65535,"NoSQL port")
        _bounded_int(p.connect_timeout,1,60,"connection timeout")
        _bounded_int(p.statement_timeout,1,300,"statement timeout")
        if not _name(p.credential) or (p.ca_file is not None and not _valid_text(p.ca_file,4096)):
            raise DatabaseError("invalid NoSQL credential reference or CA")
        if p.driver == "redis":
            _bounded_int(p.database,0,15,"Redis database")
        elif not _name(p.database):
            raise DatabaseError("invalid MongoDB database")
        self._profiles[p.name] = p

    def _profile(self, name: str, driver: str) -> NoSQLProfile:
        if type(name) is not str or name not in self._profiles or self._profiles[name].driver != driver:
            raise DatabaseError("unknown or unauthorized NoSQL profile")
        return self._profiles[name]

    def _connect(self, p: NoSQLProfile) -> Any:
        module = self._modules[p.driver]
        if module is not None:
            try:
                if importlib.util.find_spec(module) is None:
                    raise ImportError()
            except (ImportError, ModuleNotFoundError, ValueError):
                raise DatabaseError("optional NoSQL driver unavailable") from None
        raw = _call(self._resolver,p.credential,failure="NoSQL credentials unavailable")
        if not isinstance(raw,Mapping) or set(raw) != {"user","password"} or any(
                not _valid_text(raw[k],4096) or not raw[k] for k in ("user","password")):
            raise DatabaseError("invalid resolved NoSQL credentials")
        secret = dict(raw)
        try:
            return _call(self._factories[p.driver],p,secret,failure="NoSQL connection failed")
        finally:
            secret.clear()

    def register_redis_get(self, profile: str, operation: str, prefix: str, *,
                           max_bytes: int = 64 * 1024) -> None:
        self._profile(profile,"redis")
        if (not _name(operation) or (profile,operation) in self._gets or
                type(prefix) is not str or _PREFIX.fullmatch(prefix) is None):
            raise DatabaseError("invalid Redis operation or prefix")
        _bounded_int(max_bytes,1,MAX_CELL,"Redis byte limit")
        self._gets[(profile,operation)] = _RedisGet(prefix,max_bytes)

    def redis_get(self, profile: str, operation: str, key: str) -> bytes:
        """Bounded prefix-scoped read. Missing and empty keys both return b''.

        GETRANGE end is inclusive. Ask for limit + one byte to reject oversized
        values without requesting their entire body. Never issue an arbitrary
        Redis command, and never interpolate user data into a command string.
        """
        p = self._profile(profile,"redis")
        if type(operation) is not str or (profile,operation) not in self._gets:
            raise DatabaseError("unknown or unauthorized Redis operation")
        if type(key) is not str or _KEY.fullmatch(key) is None:
            raise DatabaseError("invalid Redis key suffix")
        spec = self._gets[(profile,operation)]
        client = self._connect(p)
        try:
            value = _call(client.getrange,spec.prefix+key,0,spec.maximum,
                          failure="Redis read failed")
            if type(value) is not bytes or len(value) > spec.maximum:
                raise DatabaseError("Redis response type or byte limit")
            return value
        finally:
            _quiet(client.close)

    def register_mongo_find_one(self, profile: str, operation: str, collection: str,
                                key_field: str, param_type: type,
                                columns: tuple[tuple[str,type], ...], *,
                                max_bytes: int = MAX_CELL) -> None:
        self._profile(profile,"mongodb")
        if not all(_name(x) for x in (operation,collection,key_field)) or (profile,operation) in self._finds:
            raise DatabaseError("invalid MongoDB operation, collection or field")
        # None matches both null and absent in MongoDB; reject ambiguous case.
        if param_type not in (int,str,bool):
            raise DatabaseError("MongoDB equality requires scalar parameter")
        _bounded_int(max_bytes,1,4 * MAX_CELL,"MongoDB payload limit")
        if type(columns) is not tuple or not 1 <= len(columns) <= 128:
            raise DatabaseError("invalid MongoDB projection schema")
        names = []
        for col in columns:
            if type(col) is not tuple or len(col)!=2 or not _name(col[0]) or col[1] not in _SQL_TYPES:
                raise DatabaseError("invalid MongoDB projection field")
            names.append(col[0])
        if len(set(names)) != len(names) or "_id" in names:
            raise DatabaseError("duplicate or unsupported MongoDB projection field")
        self._finds[(profile,operation)] = _MongoFind(collection,key_field,param_type,columns,max_bytes)

    def mongo_find_one(self, profile: str, operation: str, value: Any) -> tuple[Any,...] | None:
        """One projected document, strict result scalar schema, no raw filter."""
        p = self._profile(profile,"mongodb")
        if type(operation) is not str or (profile,operation) not in self._finds:
            raise DatabaseError("unknown or unauthorized MongoDB operation")
        spec = self._finds[(profile,operation)]
        if type(value) is not spec.param_type or _value_size(value) > 8192:
            raise DatabaseError("invalid MongoDB equality parameter")
        client = self._connect(p)
        try:
            collection = _call(lambda: client[p.database][spec.collection],
                               failure="MongoDB collection failed")
            fields = {name:1 for name,_ in spec.columns}
            fields["_id"] = 0
            # Explicit equality and exact permitted scalar types prevent query
            # operator injection. Key and projected fields are registered.
            document = _call(lambda: collection.find_one({spec.key_field:{"$eq":value}},
                             projection=fields,max_time_ms=p.statement_timeout*1000),
                             failure="MongoDB read failed")
            if document is None:
                return None
            if type(document) is not dict or set(document) != {name for name,_ in spec.columns}:
                raise DatabaseError("MongoDB projection mismatch")
            # PyMongo decodes BSON int64 as bson.int64.Int64, an int subclass.
            def normalize(v):
                # Admit only the actual optional driver class, never an
                # arbitrary int subclass or object with a spoofed module name.
                if type(v).__module__ != "bson.int64" or not isinstance(v, int):
                    return v
                try:
                    from bson.int64 import Int64
                except ImportError:
                    return v
                return int(v) if type(v) is Int64 else v
            output = tuple(normalize(document[name]) for name,_ in spec.columns)
            if any(type(v) is not t for v,(_,t) in zip(output,spec.columns)):
                raise DatabaseError("MongoDB result scalar type mismatch")
            if sum(_value_size(v) for v in output) > spec.maximum:
                raise DatabaseError("MongoDB payload limit exceeded")
            return output
        finally:
            _quiet(client.close)
