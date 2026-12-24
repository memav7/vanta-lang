"""Compact immutable binary data, bounded wire format and in-memory gzip.

The Python host API uses bytes (not text) for arbitrary octets. Packed integers
use the minimum signed width and little-endian VPK1 framing. CRC32 detects
accidental corruption, NOT adversarial tampering; authenticate sensitive frames
with an approved AEAD/transport before trusting contents.
"""
from __future__ import annotations
from array import array
from dataclasses import dataclass
import struct
import sys
import zlib
from typing import Iterable, Iterator

MAX_BYTES=16*1024*1024
MAX_COUNT=1_000_000
HEADER=struct.Struct("<4sBBHII")
PREFIX=struct.Struct("<4sBBHI")
WIDTHS={1:"b",2:"h",4:"i",8:"q"}
ENCODINGS={"ascii":"ascii","latin1":"latin-1","windows1252":"cp1252","utf8":"utf-8"}

class DataError(ValueError):pass

def _encoding(name):
    if name not in ENCODINGS:raise DataError("unsupported explicit encoding")
    return ENCODINGS[name]

def encode_text(text: str, encoding: str="utf8") -> bytes:
    if type(text) is not str or len(text)>MAX_BYTES:raise DataError("text size/type limit")
    try:result=text.encode(_encoding(encoding),errors="strict")
    except UnicodeError:raise DataError("text is not representable in selected encoding") from None
    if len(result)>MAX_BYTES:raise DataError("encoded byte size limit")
    return result

def decode_text(data: bytes, encoding: str="utf8") -> str:
    if type(data) is not bytes or len(data)>MAX_BYTES:raise DataError("immutable byte input required")
    try:return data.decode(_encoding(encoding),errors="strict")
    except UnicodeError:raise DataError("invalid byte sequence for selected encoding") from None

def _signed_width(lo,hi):
    for width in WIDTHS:
        upper=(1<<(8*width-1))-1
        if -upper-1<=lo and hi<=upper:return width
    raise DataError("integer outside signed 64-bit range")

def _native_array(values, width):
    a=array(WIDTHS[width],values)
    if a.itemsize!=width:raise DataError("unsupported host array representation")
    if sys.byteorder!="little" and width>1:a.byteswap()
    return a

@dataclass(frozen=True,slots=True,init=False)
class PackedInts:
    """Immutable compact buffer; decode can share the caller's immutable frame."""
    _owner:bytes
    _offset:int
    width:int
    count:int

    @classmethod
    def _make(cls,owner,offset,width,count):
        obj=object.__new__(cls)
        object.__setattr__(obj,"_owner",owner)
        object.__setattr__(obj,"_offset",offset)
        object.__setattr__(obj,"width",width)
        object.__setattr__(obj,"count",count)
        return obj

    @classmethod
    def from_values(cls, values: Iterable[int]):
        # Avoid building Python integer copies; reusable exact list/tuple inputs
        # are inspected and encoded directly; iterators use a bounded int64 array.
        staged=type(values) not in (list,tuple)
        if not staged:
            if len(values)>MAX_COUNT:raise DataError("count limit")
            vals=values
            if not all(type(x) is int for x in vals):raise DataError("expected signed integers")
            lo=min(vals,default=0);hi=max(vals,default=0)
        else:
            vals=array("q");lo=0;hi=0
            for x in values:
                if len(vals)>=MAX_COUNT:raise DataError("count limit")
                if type(x) is not int or not -(1<<63)<=x<(1<<63):raise DataError("expected signed 64-bit integer")
                vals.append(x)
                if x<lo:lo=x
                if x>hi:hi=x
        width=_signed_width(lo,hi)
        count=len(vals)
        if count>MAX_COUNT or count*width>MAX_BYTES:raise DataError("payload limit")
        # A staged int64 array is exclusively owned by this call. Reuse it
        # when it already has the required width (including endian conversion).
        # Narrowing still needs a typed array, but the int64 staging buffer can
        # be dropped before allocating the final immutable frame.
        if staged and width==8:
            packed=vals
            if packed.itemsize!=width:raise DataError("unsupported host array representation")
            if sys.byteorder!="little":packed.byteswap()
        else:
            packed=_native_array(vals,width)
        if len(packed)!=count:raise DataError("input count changed during packing")
        del vals
        # CRC may read the contiguous buffer directly; join copies once into
        # the immutable wire frame. No intermediate full-size payload bytes.
        payload=memoryview(packed).cast("B")
        prefix=PREFIX.pack(b"VPK1",width,0,0,count)
        checksum=zlib.crc32(payload,zlib.crc32(prefix))
        frame=b"".join((prefix,struct.pack("<I",checksum),payload))
        return cls._make(frame,HEADER.size,width,count)

    def __len__(self):return self.count

    @property
    def payload(self) -> memoryview:
        return memoryview(self._owner)[self._offset:self._offset+self.count*self.width]

    def __getitem__(self,index):
        if type(index) is not int:raise TypeError("integer index required")
        if index<0:index+=self.count
        if not 0<=index<self.count:raise IndexError(index)
        return struct.unpack_from("<"+WIDTHS[self.width],self._owner,self._offset+index*self.width)[0]

    def __iter__(self)-> Iterator[int]:
        return (x[0] for x in struct.iter_unpack("<"+WIDTHS[self.width],self.payload))

    def materialize(self)->list[int]:return list(self)

    def to_array(self)->array:
        a=array(WIDTHS[self.width])
        a.frombytes(self.payload)
        if sys.byteorder!="little" and self.width>1:a.byteswap()
        return a

    def to_wire(self)->bytes:
        # An existing, validated full frame can be reused without copying.
        if self._offset==HEADER.size and len(self._owner)==HEADER.size+self.count*self.width:
            return self._owner
        prefix=PREFIX.pack(b"VPK1",self.width,0,0,self.count)
        checksum=zlib.crc32(self.payload,zlib.crc32(prefix))
        return b"".join((prefix,struct.pack("<I",checksum),self.payload))

    @classmethod
    def from_wire(cls, data:bytes, *, max_count=MAX_COUNT):
        if type(data) is not bytes or len(data)<HEADER.size or len(data)>HEADER.size+MAX_BYTES:
            raise DataError("invalid immutable frame size")
        if type(max_count) is not int or not 0<=max_count<=MAX_COUNT:raise DataError("invalid count policy")
        magic,width,flags,reserved,count,checksum=HEADER.unpack_from(data)
        if magic!=b"VPK1" or width not in WIDTHS or flags or reserved or count>max_count:
            raise DataError("unsupported frame or count limit")
        if len(data)!=HEADER.size+count*width:raise DataError("frame length mismatch")
        view=memoryview(data)
        if zlib.crc32(view[HEADER.size:],zlib.crc32(view[:PREFIX.size]))!=checksum:
            raise DataError("frame checksum mismatch")
        return cls._make(data,HEADER.size,width,count)

def gzip_compress(data:bytes, *, level=3)->bytes:
    if type(data) is not bytes or len(data)>MAX_BYTES:raise DataError("immutable byte input required or input too large")
    if type(level) is not int or not 0<=level<=9:raise DataError("invalid gzip level")
    stream=zlib.compressobj(level,zlib.DEFLATED,31)
    out=stream.compress(data)+stream.flush()
    if len(out)>MAX_BYTES:raise DataError("compressed output exceeds limit")
    return out

def gzip_decompress(data:bytes, *, max_output:int)->bytes:
    """One gzip member only; bounded expansion, no trailing bytes or truncation."""
    if type(data) is not bytes or len(data)>MAX_BYTES:raise DataError("invalid compressed input")
    if type(max_output) is not int or not 0<=max_output<=MAX_BYTES:raise DataError("invalid decompression output limit")
    try:
        stream=zlib.decompressobj(31)
        out=stream.decompress(data,max_output+1)
        if len(out)>max_output or stream.unconsumed_tail:raise DataError("gzip output limit exceeded")
        if not stream.eof or stream.unused_data:raise DataError("truncated gzip or unexpected trailing data")
    except zlib.error:raise DataError("invalid gzip member") from None
    return out


@dataclass(frozen=True,slots=True)
class _Page:
    payload: bytes
    raw_size: int
    compressed: bool


class PagedPacked:
    """Adaptive compressed immutable integer storage with a bounded hot-page cache.

    Pages are encoded at construction. Compression is used only if it saves
    space. Index reads decompress one bounded page at most; a lock protects
    the LRU accounting and prevents duplicate concurrent inflations. Cache
    capacity is a payload budget, not exact process RSS. Logical contents remain
    immutable, while cache residency may change. This host prototype is not
    the standard VVM allocator.
    """
    __slots__=("_count","_width","_page_bytes","_pages","_cache_budget","_cache","_cached","_lock","_inflight","_epoch","_available")

    def __init__(self, packed: PackedInts, *, page_bytes=64*1024, cache_bytes=256*1024, level=3):
        from collections import OrderedDict
        from threading import RLock,Condition
        if type(packed) is not PackedInts:raise DataError("packed input required")
        if type(page_bytes) is not int or not 4096<=page_bytes<=1024*1024 or page_bytes%packed.width:
            raise DataError("invalid packed page size")
        if type(cache_bytes) is not int or not 0<=cache_bytes<=MAX_BYTES:raise DataError("invalid cache budget")
        if type(level) is not int or not 0<=level<=9:raise DataError("invalid gzip level")
        self._count=packed.count;self._width=packed.width;self._page_bytes=page_bytes
        self._cache_budget=cache_bytes;self._cache=OrderedDict();self._cached=0;self._lock=RLock()
        self._available=Condition(self._lock);self._inflight=set();self._epoch=0
        pages=[];view=packed.payload
        for start in range(0,len(view),page_bytes):
            raw=bytes(view[start:start+page_bytes]);candidate=gzip_compress(raw,level=level)
            if len(candidate)<len(raw):
                pages.append(_Page(candidate,len(raw),True))
            else:pages.append(_Page(raw,len(raw),False))
        self._pages=tuple(pages)

    @property
    def count(self):return self._count
    @property
    def width(self):return self._width
    @property
    def raw_payload_bytes(self):return self.count*self.width
    @property
    def stored_payload_bytes(self):return sum(len(p.payload) for p in self._pages)
    @property
    def compressed_pages(self):return sum(p.compressed for p in self._pages)
    @property
    def cached_payload_bytes(self):
        with self._lock:return self._cached

    def __len__(self):return self.count

    def _page(self,i):
        page=self._pages[i]
        if not page.compressed:return page.payload
        with self._available:
            while True:
                existing=self._cache.get(i)
                if existing is not None:
                    self._cache.move_to_end(i);return existing
                if i not in self._inflight and len(self._inflight)<4:
                    self._inflight.add(i);epoch=self._epoch;break
                self._available.wait()
        try:
            raw=gzip_decompress(page.payload,max_output=page.raw_size)
            if len(raw)!=page.raw_size:raise DataError("packed page length mismatch")
            with self._available:
                if epoch==self._epoch and len(raw)<=self._cache_budget:
                    while self._cached+len(raw)>self._cache_budget:
                        _,old=self._cache.popitem(last=False);self._cached-=len(old)
                    self._cache[i]=raw;self._cached+=len(raw)
            return raw
        finally:
            with self._available:
                self._inflight.remove(i);self._available.notify_all()

    def __getitem__(self,index):
        if type(index) is not int:raise TypeError("integer index required")
        if index<0:index+=self.count
        if not 0<=index<self.count:raise IndexError(index)
        page,offset=divmod(index*self.width,self._page_bytes)
        return struct.unpack_from("<"+WIDTHS[self.width],self._page(page),offset)[0]

    def __iter__(self):
        # Stream each page once instead of repeated random-access inflation.
        for i in range(len(self._pages)):
            for x in struct.iter_unpack("<"+WIDTHS[self.width],self._page(i)):
                yield x[0]

    def clear_cache(self):
        with self._lock:self._cache.clear();self._cached=0;self._epoch+=1


def packed_sum(p: PackedInts) -> int:
    total=0
    for x in p:
        total+=x
        if not -(1<<63)<=total<(1<<63):raise DataError("integer overflow")
    return total

def packed_sum_squares(p: PackedInts) -> int:
    total=0
    for x in p:
        total+=x*x
        if total>=(1<<63):raise DataError("integer overflow")
    return total


def packed_dot(a:PackedInts,b:PackedInts)->int:
    # Portable reference: each product and each ordered prefix must fit int64.
    if a.count!=b.count:raise DataError("packed vector length mismatch")
    total=0
    for x,y in zip(a,b):
        product=x*y
        if not -(1<<63)<=product<(1<<63):raise DataError("integer overflow")
        total+=product
        if not -(1<<63)<=total<(1<<63):raise DataError("integer overflow")
    return total


def packed_vector_add(a:PackedInts,b:PackedInts)->PackedInts:
    if a.count!=b.count:raise DataError("packed vector length mismatch")
    def checked():
        for x,y in zip(a,b):
            value=x+y
            if not -(1<<63)<=value<(1<<63):raise DataError("integer overflow")
            yield value
    return PackedInts.from_values(checked())


def packed_sum_where(keys: PackedInts, values: PackedInts, lo: int, hi: int) -> int:
    if keys.count != values.count or lo>hi:raise DataError("invalid column shape or filter bounds")
    total=0
    for k,v in zip(keys,values):
        if lo<=k<=hi:
            total+=v
            if not -(1<<63)<=total<(1<<63):raise DataError("integer overflow")
    return total

# Optional vetted Python package. A known-size standard frame is required;
# the empty frame is canonical because zstandard's one-shot decoder skips
# validation when the declared output size is zero.
def _zstd():
    try:import zstandard
    except ImportError:raise DataError("optional zstandard provider unavailable") from None
    return zstandard

_ZSTD_EMPTY=bytes.fromhex("28b52ffd240001000099e9d851")
def zstd_compress(data:bytes, *, level=3)->bytes:
    if type(data) is not bytes or len(data)>MAX_BYTES:raise DataError("zstd input limit")
    if type(level) is not int or not 1<=level<=9:raise DataError("zstd level")
    z=_zstd()
    try:output=z.ZstdCompressor(level=level,write_content_size=True,write_checksum=True).compress(data)
    except z.ZstdError:raise DataError("zstd compression failed") from None
    if len(output)>MAX_BYTES:raise DataError("zstd compressed output limit")
    return output

def zstd_decompress(data:bytes, *, max_output:int)->bytes:
    if type(data) is not bytes or len(data)>MAX_BYTES or data[:4]!=b"\x28\xb5\x2f\xfd":
        raise DataError("invalid zstd input")
    if type(max_output) is not int or not 0<=max_output<=MAX_BYTES:raise DataError("zstd output policy")
    z=_zstd()
    try:
        params=z.get_frame_parameters(data)
        if not 0<=params.content_size<=max_output or params.window_size>MAX_BYTES or params.dict_id:
            raise DataError("zstd content size, dictionary or window limit")
        if params.content_size==0:
            if data!=_ZSTD_EMPTY:raise DataError("invalid canonical empty zstd frame")
            return b""
        output=z.ZstdDecompressor().decompress(data,max_output_size=max_output,allow_extra_data=False)
        if len(output)!=params.content_size:raise DataError("zstd output size mismatch")
        return output
    except z.ZstdError:raise DataError("invalid or truncated zstd frame") from None


@dataclass(frozen=True,slots=True)
class SortedInts:
    values: tuple[int,...]
    def __post_init__(self):
        if type(self.values) is not tuple or len(self.values)>100_000 or any(type(x) is not int or not -(1<<63)<=x<(1<<63) for x in self.values):
            raise DataError("invalid sorted integer collection")
        if any(self.values[i-1]>self.values[i] for i in range(1,len(self.values))):
            raise DataError("binary search requires sorted input")
    def find(self,target:int)->int:
        from bisect import bisect_left
        i=bisect_left(self.values,target)
        return i if i<len(self.values) and self.values[i]==target else -1

def language_natives():
    """Matching trusted host adapters for source interpreter and AOT data APIs.
    The VVM compact subset exposes its own allowlisted native registry.
    """
    import re
    from .lang import Native
    def text_limit(s):
        if len(s.encode("utf8"))>1_000_000:raise DataError("language text byte limit")
        return s
    def from_hex(s):
        if len(s)>1_000_000 or len(s)%2 or re.fullmatch(r"[0-9a-fA-F]*",s) is None:raise DataError("invalid hexadecimal bytes")
        return bytes.fromhex(s)
    def to_hex(b):
        if len(b)>500_000:raise DataError("hex text limit")
        return b.hex()
    def encode(s,enc):return encode_text(text_limit(s),enc)
    def decode(b,enc):
        if len(b)>1_000_000:raise DataError("language text byte limit")
        return text_limit(decode_text(b,enc))
    def byte_at(b,i):
        if not 0<=i<len(b):raise DataError("byte offset out of bounds")
        return b[i]
    def packed_at(p,i):
        if not 0<=i<p.count:raise DataError("packed index out of bounds")
        return p[i]
    def to_list(p):
        if p.count>100000:raise DataError("language list limit")
        return p.materialize()
    def paged_at(p,i):
        if not 0<=i<p.count:raise DataError("packed page index out of bounds")
        return p[i]
    return {
      "sortedInts":Native(("List[Int]",),"SortedInts",lambda xs:SortedInts(tuple(xs))),
      "sortedSearch":Native(("SortedInts","Int"),"Int",lambda xs,x:xs.find(x)),
      "packPages":Native(("PackedInts","Int","Int","Int"),"PagedPacked",lambda p,pg,cache,level:PagedPacked(p,page_bytes=pg,cache_bytes=cache,level=level)),
      "pagedCount":Native(("PagedPacked",),"Int",len),
      "pagedAt":Native(("PagedPacked","Int"),"Int",paged_at),
      "bytesFromHex":Native(("String",),"Bytes",from_hex),
      "bytesToHex":Native(("Bytes",),"String",to_hex),
      "asciiEncode":Native(("String",),"Bytes",lambda s:encode(s,"ascii")),
      "asciiDecode":Native(("Bytes",),"String",lambda b:decode(b,"ascii")),
      "latin1Encode":Native(("String",),"Bytes",lambda s:encode(s,"latin1")),
      "latin1Decode":Native(("Bytes",),"String",lambda b:decode(b,"latin1")),
      "utf8Encode":Native(("String",),"Bytes",lambda s:encode(s,"utf8")),
      "utf8Decode":Native(("Bytes",),"String",lambda b:decode(b,"utf8")),
      "byteLength":Native(("Bytes",),"Int",len),
      "byteAt":Native(("Bytes","Int"),"Int",byte_at),
      "packInts":Native(("List[Int]",),"PackedInts",PackedInts.from_values),
      "packedVectorAdd":Native(("PackedInts","PackedInts"),"PackedInts",packed_vector_add),
      "packedDot":Native(("PackedInts","PackedInts"),"Int",packed_dot),
      "packedParallelDot":Native(("PackedInts","PackedInts"),"Int",packed_dot),
      "packedVectorSum":Native(("PackedInts",),"Int",packed_sum),
      "packedVectorSumSquares":Native(("PackedInts",),"Int",packed_sum_squares),
      "simdBackend":Native((),"String",lambda:"scalar"),
      "packedSumWhere":Native(("PackedInts","PackedInts","Int","Int"),"Int",packed_sum_where),
      "zstdCompress":Native(("Bytes","Int"),"Bytes",lambda b,l:zstd_compress(b,level=l)),
      "zstdDecompress":Native(("Bytes","Int"),"Bytes",lambda b,cap:zstd_decompress(b,max_output=cap)),
      "packedSum":Native(("PackedInts",),"Int",packed_sum),
      "packedSumSquares":Native(("PackedInts",),"Int",packed_sum_squares),
      "packedCount":Native(("PackedInts",),"Int",len),
      "packedWidth":Native(("PackedInts",),"Int",lambda p:p.width),
      "packedAt":Native(("PackedInts","Int"),"Int",packed_at),
      "packedToList":Native(("PackedInts",),"List[Int]",to_list),
      "packedSerialize":Native(("PackedInts",),"Bytes",PackedInts.to_wire),
      "packedDeserialize":Native(("Bytes",),"PackedInts",PackedInts.from_wire),
      "gzipCompress":Native(("Bytes","Int"),"Bytes",lambda b,l:gzip_compress(b,level=l)),
      "gzipDecompress":Native(("Bytes","Int"),"Bytes",lambda b,cap:gzip_decompress(b,max_output=cap)),
    }
