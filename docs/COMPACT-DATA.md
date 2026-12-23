# Vanta 0.4: raw bytes, compact data and adaptive in-memory compression

Historical v0.4 design and benchmark record. See V05-PERFORMANCE.md for v0.5 native compressed pages and incremental gzip.

## Text versus bytes

String remains UTF-8 text; ASCII text already takes one byte per character in
its UTF-8 representation. Bytes is an opaque immutable sequence of octets
0..255: it can contain invalid UTF-8, NUL, binary protocols or explicitly
encoded legacy text. The source interpreter and native AOT subset expose
strict ASCII, Latin-1 and UTF-8 encode/decode operations; invalid conversions
are rejected rather than silently replacing characters. The host Python API
also permits explicit Windows-1252. No implicit conversion or assumptions
about arbitrary binary content are made. Raw Bytes and PackedInts cannot be
printed directly; explicit bytesToHex or selected decoding is an operation
that exposes content and must be authorized by the application.

## Native packed storage and wire format

PackedInts is an immutable packed vector of signed integer values.
It selects the tightest width that fits the complete range: 1, 2, 4 or 8
bytes per element. Indexing does not require materializing a list. The
native path constructs the wire representation directly into one shared
immutable vector; view copies share backing storage by reference count.
Python uses an immutable bytes owner and memoryview, preserving wire identity
when validating an existing frame. The validated wire can be returned without
another serialization copy.

The interoperable VPK1 format is little endian, 16-byte header:
magic VPK1 (4), width (1), flags (1 zero), reserved (2 zero), element count
(4), CRC32 (4), then count * width bytes. CRC covers first 12 header bytes
and payload; it detects accidental corruption, not cryptographic adversaries.
Exactly sized frames, count, width, flags and checksum are validated before
read access. Decode into a 64-bit vector dispatches on element width once,
with explicit sign extension and no alignment-dependent pointer type punning.
A packed frame can hold up to 1M values; Vanta language List[Int] limits
packing/materialization to 100K values in the source/AOT API. Host-side
benchmark tests can use larger packed frames.

## Gzip in-memory

Gzip is standard zlib-based compression with no temporary files. The
caller supplies a mandatory maximum expanded size for decompression;
input and output have hard data-operation caps, gzip members must have
valid header/footer and CRC, and truncation, concatenated members and trailing
bytes are rejected. Compression level is selected explicitly. Gzip is
not encryption; use authenticated encryption for confidential payloads.
Do not compress secrets alongside attacker-controlled text in an exposed
length-observable response. Consider process-wide quotas and timeouts beyond
these per-operation limits.

The Python host also provides PagedPacked. At construction, split the compact
payload into independent pages (default 64 KiB), attempt gzip, and retain raw
bytes for pages that don't shrink. Read a random element by inflating only
its page; a locked byte-budgeted LRU retains hot decompressed pages. Sequential
iteration inflates each page once; logical immutable contents remain intact.
The caller may release the original PackedInts reference after creation.
The cache budget counts cached payloads only; it is not process RSS,
Python object overhead, in-flight readers or allocator fragmentation.

This is an opt-in compact collection and cold-data store, not a replacement
for global VM garbage collection. Full native VM object layout optimization,
arena/region allocation, dictionary encoding, vector kernels over compact
pages, general serialization, memory mapping and incremental streaming
compression remain future work. Gzip is most useful for cold or repetitive
data; its CPU cost and potential growth on random data must be measured.

## Program examples

    python3 -m vanta run examples/compact_data.vanta
    python3 -m vanta aot examples/compact_data.vanta -o build/compact-data
    build/compact-data

The AOT path requires installed zlib headers and -lz (automatically linked);
source interpreter uses Python standard library zlib. The standalone VVM 0.2
bytecode format has not been extended with Bytes/PackedInts and does not run
these programs. Both AOT and AST examples give identical output on Linux.

## Reproducible benchmarks

    python3 benchmarks/compact_data.py
    g++ -std=c++17 -O3 -march=native -flto -DNDEBUG benchmarks/native_compact.cpp -lz -o build/native-compact
    build/native-compact

Python benchmark uses 250K deterministic random integers and compares retained
object estimates (sys.getsizeof) and wire sizes, not RSS or peak allocation.
Native compares a specialized numeric-only JSON encoder/parser (no general
JSON object parsing) against VPK1 on 250K equivalent values with verified
outputs. Both paths report a full materialization into native int64 vector;
a validated zero-copy view is explicitly separate. The native benchmark
includes buffer allocation/checksum, measured in-process over nine trials
with warm data, not client/server latency or a broad claim against all JSON
codecs / formats. Raw benchmark results included in archive. Gzip ratio
varies with payload entropy; random int16 payload is essentially incompressible.
