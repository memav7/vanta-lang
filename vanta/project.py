"""Local, operator-selected source modules. No guest file I/O or network imports."""
from pathlib import Path
import hashlib
import json
import re
from .lang import VantaError
from .supply import _read_bounded, _strict_json, atomic_json
_IMPORT=re.compile(r'^\s*import\s+"([A-Za-z0-9_/-]+\.vanta)"\s*;\s*(?:(?://|#)[^\n]*)?$')
MAX_MODULES=32
MAX_BYTES=262144

def snapshot_project(entry:Path)->tuple[str,dict]:
    """Hash and combine the same bounded module snapshots, from a trusted tree."""
    entry=Path(entry)
    root=entry.absolute().parent.resolve()
    active=set();seen=set();total=0;modules=[]
    def load(path):
        nonlocal total
        path=path.resolve()
        if not path.is_relative_to(root):raise VantaError("module outside project directory")
        if path in active:raise VantaError("cyclic module import")
        if path in seen:return ""
        if len(seen)>=MAX_MODULES:raise VantaError("module count limit")
        active.add(path);seen.add(path)
        try:raw=_read_bounded(path,MAX_BYTES-total,"project source")
        except (ValueError,OSError):raise VantaError("invalid or oversized source module") from None
        total+=len(raw)
        if total>MAX_BYTES:raise VantaError("project source size limit")
        try:src=raw.decode("utf-8")
        except UnicodeError:raise VantaError("invalid UTF-8 source module") from None
        modules.append({"path":path.relative_to(root).as_posix(),"bytes":len(raw),"sha256":hashlib.sha256(raw).hexdigest()})
        deps=[];body=[];prefix=True
        for line in src.splitlines(keepends=True):
            m=_IMPORT.fullmatch(line.rstrip("\r\n"))
            if m:
                if not prefix:raise VantaError("imports must precede declarations")
                deps.append(load(path.parent/m.group(1)));body.append("\n")
            else:
                if line.strip() and not line.lstrip().startswith(("//","#")):prefix=False
                body.append(line)
        active.remove(path)
        return "\n".join(deps+["".join(body)])
    source=load(entry)
    return source,{"schema":"vanta-project-lock-1","entry":entry.resolve().relative_to(root).as_posix(),
                   "modules":sorted(modules,key=lambda m:m["path"]),
                   "combined_sha256":hashlib.sha256(source.encode("utf-8")).hexdigest()}

def load_project(entry:Path,*,lock:Path|None=None)->str:
    source,actual=snapshot_project(entry)
    if lock is not None:
        try:
            expected=_strict_json(_read_bounded(Path(lock),65536,"project lock"))
            def canonical(value):return json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False)
            if canonical(expected)!=canonical(actual):raise ValueError("mismatch")
        except (ValueError,OSError,UnicodeError,RecursionError,TypeError):
            raise VantaError("project lock invalid or source changed") from None
    return source

def write_project_lock(entry:Path,output:Path)->dict:
    output=Path(output)
    if output.suffix.lower()!=".json" or output.resolve().suffix.lower()==".vanta":
        raise VantaError("lock output must be a JSON file, not source")
    _,manifest=snapshot_project(entry)
    root=Path(entry).absolute().parent.resolve()
    if any(output.resolve()==(root/m["path"]).resolve() for m in manifest["modules"]):
        raise VantaError("lock output cannot overwrite source")
    atomic_json(output,manifest)
    return manifest
