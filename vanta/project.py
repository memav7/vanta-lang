"""Local, operator-selected source modules. No guest file I/O or network imports."""
from pathlib import Path
import re
from .lang import VantaError
_IMPORT=re.compile(r'^\s*import\s+"([A-Za-z0-9_/-]+\.vanta)"\s*;\s*(?:(?://|#)[^\n]*)?$')
MAX_MODULES=32
MAX_BYTES=262144

def load_project(entry:Path)->str:
    root=entry.absolute().parent.resolve()
    active=set();seen=set();total=0
    def load(path):
        nonlocal total
        path=path.resolve()
        if not path.is_relative_to(root):raise VantaError("module outside project directory")
        if path in active:raise VantaError("cyclic module import")
        if path in seen:return ""
        if len(seen)>=MAX_MODULES:raise VantaError("module count limit")
        active.add(path);seen.add(path)
        with path.open("rb") as f:raw=f.read(MAX_BYTES-total+1)
        total+=len(raw)
        if total>MAX_BYTES:raise VantaError("project source size limit")
        src=raw.decode("utf-8")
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
    return load(entry)
