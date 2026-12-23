"""Measure actual compact storage and data-path latency, including fair labels.
Use python3 benchmarks/compact_data.py from project root.
"""
from __future__ import annotations
from pathlib import Path
import json,random,statistics,sys,time,platform
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from vanta.data import PackedInts,gzip_compress,gzip_decompress
from array import array

def ms(fn,reps=9):
    fn()
    result=[]
    for _ in range(reps):
        t=time.perf_counter_ns(); value=fn(); result.append((time.perf_counter_ns()-t)/1e6)
    return {"median_ms":round(statistics.median(result),6),"samples_ms":[round(x,6) for x in result]}

def main():
    n=250000; rng=random.Random(15721)
    data=[rng.randrange(-30000,30001) for _ in range(n)]
    p=PackedInts.from_values(data);wire=p.to_wire()
    json_wire=json.dumps(data,separators=(",",":")).encode()
    zipped=gzip_compress(wire,level=3)
    json_zip=gzip_compress(json_wire,level=3)
    structured=[i%50-25 for i in range(n)]
    struct_pack=PackedInts.from_values(structured).to_wire()
    struct_gzip=gzip_compress(struct_pack,level=3)
    assert PackedInts.from_wire(wire).materialize()==data
    assert gzip_decompress(zipped,max_output=len(wire))==wire
    assert p.to_wire() is wire
    a=array("q",data)
    # Retained object size estimate; unique Python int identities counted once.
    boxed=sys.getsizeof(data)+sum(sys.getsizeof(obj) for obj in {id(x):x for x in data}.values())
    compact=sys.getsizeof(p)+sys.getsizeof(wire)
    results={"platform":platform.platform(),"python":platform.python_version(),"count":n,
             "range":"signed random integers -30000..30000","rounds":9,
             "retained_size_bytes":{"Python_list_and_unique_int_objects":boxed,"Int64_typed_array":sys.getsizeof(a),
             "Vanta_packed_object_and_frame":compact},
             "width_bytes":p.width,"wire_size_bytes":{"JSON":len(json_wire),"VPK1":len(wire),"VPK1_gzip_level3":len(zipped),"JSON_gzip_level3":len(json_zip)},
             "structured_wire_size_bytes":{"VPK1":len(struct_pack),"VPK1_gzip_level3":len(struct_gzip)},
             "timings":{"JSON_encode":ms(lambda:json.dumps(data,separators=(",",":")).encode()),
                        "Pack_build_and_serialize":ms(lambda:PackedInts.from_values(data).to_wire()),
                        "Already_packed_frame_reuse":ms(p.to_wire),
                        "JSON_decode_to_list":ms(lambda:json.loads(json_wire)),
                        "VPK1_validate_zero_copy_view":ms(lambda:PackedInts.from_wire(wire)),
                        "VPK1_decode_materialize_list":ms(lambda:PackedInts.from_wire(wire).materialize()),
                        "VPK1_decode_typed_array":ms(lambda:PackedInts.from_wire(wire).to_array()),
                        "Gzip_compress":ms(lambda:gzip_compress(wire,level=3)),
                        "Gzip_bounded_decompress":ms(lambda:gzip_decompress(zipped,max_output=len(wire)))},
              "notes":"Retained size estimates via sys.getsizeof; not RSS or allocation peaks. VPK1 reusable wire view avoids list materialization; times for full materialization reported separately. Random int payload and structured repeated payload are distinct. Gzip ratio depends on entropy."}
    (ROOT/"benchmarks/compact-data-results.json").write_text(json.dumps(results,indent=2)+"\n")
    print(json.dumps({k:v for k,v in results.items() if k!="timings"},indent=2))
    for k,v in results["timings"].items():print(k,v["median_ms"],"ms")
if __name__=="__main__":main()
