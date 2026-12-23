"""Trusted operator manifest and source-interpreter database capabilities.

The language cannot choose a host, path, password, SQL text or new operation.
This module is a convenience bridge, not a network policy or database role
manager. Only an operator-chosen manifest may register profiles and SQL.
"""
from __future__ import annotations
from contextlib import closing
from pathlib import Path
import json
import os
import re

from .lang import Native
from .data import PackedInts
from .database import DatabaseRegistry, ConnectionProfile

MAX_MANIFEST=128*1024
MAX_READ_ROWS=100_000
MAX_READ_BYTES=16*1024*1024
_ENV=re.compile(r"^VANTA_[A-Z0-9_]{1,120}$")
_NAME=re.compile(r"^[a-zA-Z0-9_.-]{1,80}$")

def _unique(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError("duplicate database manifest field")
        result[key]=value
    return result

def load_database_manifest(path:Path, *, getenv=os.environ.get):
    """Load bounded, read-only operator configuration; no connect until query."""
    with Path(path).open("rb") as f:raw=f.read(MAX_MANIFEST+1)
    if len(raw)>MAX_MANIFEST:raise ValueError("database manifest limit")
    config=json.loads(raw,object_pairs_hook=_unique)
    if type(config) is not dict or set(config)!={"profiles","credentials","reads"}:
        raise ValueError("invalid database manifest")
    profiles,creds,reads=config["profiles"],config["credentials"],config["reads"]
    if type(profiles) is not list or len(profiles)>32 or type(creds) is not dict or len(creds)>32 or type(reads) is not list or len(reads)>128:
        raise ValueError("database manifest count limit")
    # Only env *names*, not literal credentials, are ever accepted here.
    for name,fields in creds.items():
        if not _NAME.fullmatch(name) or type(fields) is not dict or set(fields) not in ({"user","password"},{"token"}):
            raise ValueError("invalid credential reference")
        if not all(type(v) is str and _ENV.fullmatch(v) for v in fields.values()):
            raise ValueError("credential references must be VANTA_* environment variable names")
    def resolve(name):
        if name not in creds:raise ValueError("credential reference not registered")
        result={k:getenv(v) for k,v in creds[name].items()}
        if not all(type(v) is str and v for v in result.values()):
            raise ValueError("database credential unavailable")
        return result
    registry=DatabaseRegistry(credential_resolver=resolve)
    allowed={"name","driver","database","host","port","credential","read_only","connect_timeout","statement_timeout","ca_file"}
    for p in profiles:
        if type(p) is not dict or not {"name","driver","database"}<=set(p)<=allowed or p.get("read_only",True) is not True:
            raise ValueError("source database profile must be read only")
        if p.get("credential") is not None and p["credential"] not in creds:raise ValueError("credential reference not registered")
        registry.add_profile(ConnectionProfile(**p))
    types={"Int":int,"String":str,"Float":float,"Bool":bool}
    for r in reads:
        if type(r) is not dict or set(r)!={"profile","operation","sql","params","columns"}:raise ValueError("invalid named database read")
        if type(r["params"]) is not list or type(r["columns"]) is not list or not 1<=len(r["columns"])<=64:
            raise ValueError("invalid named database read schema")
        if not all(type(c) is list and len(c)==2 and type(c[0]) is str for c in r["columns"]):
            raise ValueError("invalid named database column schema")
        try:
            params=tuple(types[t] for t in r["params"])
            columns=tuple((c[0],types[c[1]]) for c in r["columns"])
        except (KeyError,TypeError):raise ValueError("unknown database value type") from None
        registry.register_read(r["profile"],r["operation"],r["sql"],params,columns)
    return registry

def database_natives(registry):
    """Read a named, approved one-column query; only values are arguments."""
    def values(profile,operation,args,want):
        with closing(registry.read_stream(profile,operation,args,batch_size=256,max_rows=MAX_READ_ROWS,max_bytes=MAX_READ_BYTES)) as batches:
            for batch in batches:
                for row in batch:
                    if len(row)!=1 or type(row[0]) is not want:
                        raise ValueError("named operation must return one column of the requested type")
                    yield row[0]
    def read_ints(profile,operation,args):
        with closing(values(profile,operation,args,int)) as source:
            return PackedInts.from_values(source)
    def read_texts(profile,operation,args):
        with closing(values(profile,operation,args,str)) as source:
            return tuple(source)
    return {
        "dbReadInts":Native(("String","String","List[Int]"),"PackedInts",read_ints),
        "dbReadIntsByText":Native(("String","String","List[String]"),"PackedInts",read_ints),
        "dbReadTexts":Native(("String","String","List[String]"),"List[String]",read_texts),
        "dbReadTextsByInts":Native(("String","String","List[Int]"),"List[String]",read_texts),
    }
