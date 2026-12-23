"""Native VM legacy checked lookup vs validate-once sorted search."""
from pathlib import Path
import tempfile,subprocess,statistics,time,random
from vanta.bytecode import compile_source
vm=Path(__file__).resolve().parents[1]/'runtime/build/vvm'
vals=','.join(map(str,range(1024)))
with tempfile.TemporaryDirectory() as d:
    programs={}
    for mode in ('legacy','sorted'):
        prepare='let xs=['+vals+'];' if mode=='legacy' else 'let xs=sortedInts(['+vals+']);'
        fn='binarySearch' if mode=='legacy' else 'sortedSearch'
        source='fn main(){'+prepare+'var i=0;var total=0;while i<300 {total=total+'+fn+'(xs,i);i=i+1;}print(total);}'
        p=Path(d)/(mode+'.vbc');p.write_text(compile_source(source));programs[mode]=p
    results={k:[] for k in programs};checks=set();rng=random.Random(20)
    for i in range(13):
        modes=list(programs);rng.shuffle(modes)
        for mode in modes:
            start=time.perf_counter_ns()
            r=subprocess.run([str(vm),'run',str(programs[mode]),'--max-steps','1000000'],capture_output=True,text=True,check=True)
            ms=(time.perf_counter_ns()-start)/1e6
            checks.add(r.stdout.strip())
            if i>=2:results[mode].append(ms)
    assert checks=={'44850'},checks
    for name,v in results.items():print(name,'median_ms=',round(statistics.median(v),4),'checksum=',next(iter(checks)))
