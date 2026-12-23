"""Compiler-private primitives shared by the checker and interpreter.

No source-level raw record access: identifiers prefixed __v8_ and the
RecordValue internal type name are inaccessible to ordinary source. Immutable
record containers preserve types and bounded nesting at runtime; C++ analog in
runtime/record_value.hpp.
"""
from __future__ import annotations
from dataclasses import dataclass
import math

TYPE="RecordValue"
PREFIX="__v8_"
MAX_FIELDS=32
MAX_DEPTH=16
MAX_STRING_BYTES=1_000_000
FIELD_TYPES={"Int":int,"Bool":bool,"Float":float,"String":str}
COLLECTION_ERRORS={1:"map requires key/value pairs",2:"map contains duplicate key",3:"map entry count limit",
                   4:"set contains duplicate value",5:"set entry count limit",
                   6:"sorted collection keys must be strictly increasing",7:"sorted map key/value length mismatch",8:"sorted collection entry count limit"}

class CoreDomainError(Exception):
    """Static diagnostic generated exclusively by checked internal primitives."""

@dataclass(frozen=True,slots=True)
class Record:
    fields:tuple=()
    depth:int=1
    def push(self,value,typ):
        if type(value) is not FIELD_TYPES.get(typ,Record):
            raise CoreDomainError("record field type mismatch")
        if type(value) is float and not math.isfinite(value):
            raise CoreDomainError("non-finite record field")
        if type(value) is str and len(value.encode("utf-8"))>MAX_STRING_BYTES:
            raise CoreDomainError("record string bounds exceeded")
        depth=max(self.depth,1+value.depth if type(value) is Record else 1)
        if len(self.fields)>=MAX_FIELDS or depth>MAX_DEPTH:
            raise CoreDomainError("record bounds exceeded")
        return Record(self.fields+(value,),depth)
    def get(self,index,typ):
        if not 0<=index<len(self.fields):
            raise CoreDomainError("record field index out of bounds")
        value=self.fields[index]
        if type(value) is not FIELD_TYPES.get(typ,Record):
            raise CoreDomainError("record field type mismatch")
        return value

def collection_fail(code):
    raise CoreDomainError(COLLECTION_ERRORS.get(code,"invalid collection"))

def signatures():
    """Internal native signatures; ordinary program names may not access them."""
    out={PREFIX+"recEmpty":((),TYPE),PREFIX+"collectionFail":(("Int",),"List[Int]")}
    for t in (*FIELD_TYPES,"Record"):
        actual=TYPE if t=="Record" else t
        out[PREFIX+"recPush"+t]=((TYPE,actual),TYPE)
        out[PREFIX+"recGet"+t]=((TYPE,"Int"),actual)
    return out

def natives():
    from .lang import Native
    calls={PREFIX+"recEmpty":Record,PREFIX+"collectionFail":collection_fail}
    for t in (*FIELD_TYPES,"Record"):
        calls[PREFIX+"recPush"+t]=lambda r,v,t=t:r.push(v,t)
        calls[PREFIX+"recGet"+t]=lambda r,i,t=t:r.get(i,t)
    return {n:Native(p,r,calls[n]) for n,(p,r) in signatures().items()}
