"""Conservative formatter and expression REPL for the operator, not guest I/O."""
import re
from . import lang

# Indentation-only formatter: ignores braces in comments and strings, retains
# token and comment text. Does not attempt line breaking or grammar rewriting.
_TOKEN=re.compile(r'"(?:[^"\\]|\\.)*"|//[^\n]*|#[^\n]*|[{}]')
def format_source(source):
    lines=[];depth=0
    for line in source.splitlines():
        stripped=line.strip()
        tokens=[m.group() for m in _TOKEN.finditer(stripped)]
        leading=re.match(r"(?:\}\s*)*",stripped).group().count("}")
        lines.append("    "*max(0,depth-leading)+stripped if stripped else "")
        for token in tokens:
            if token=="{":depth+=1
            elif token=="}":depth=max(0,depth-1)
    return "\n".join(lines)+"\n"

def repl(natives,input_fn=input,output=None):
    import sys
    output=output or sys.stdout
    while True:
        try:line=input_fn("vanta> ")
        except (EOFError,KeyboardInterrupt):return
        if line.strip() in (":quit",":q"):return
        if not line.strip():continue
        # Parse a whole program after wrapping. Only checked computation and
        # explicitly supplied native capabilities available; no ambient I/O.
        try:lang.run("fn main(){print("+line+");}",natives=natives,output=output)
        except lang.VantaError as e:print("Vanta error:",str(e),file=output)

def run_tests(source,natives,output):
    from .bytecode import compile_source,native_signatures
    from .embed import Program
    funcs=lang.check(source,native_signatures(compact=True))
    names=sorted(n for n,f in funcs.items() if n.startswith("test_") and not n.startswith("test___"))
    if not names:raise lang.VantaError("no test_* functions defined")
    if any(funcs[n].params or funcs[n].result!="Bool" for n in names):
        raise lang.VantaError("test functions must take no arguments and return Bool")
    failures=0
    with Program.compile(source) as program:
        for n in names:
            try:passed=program.invoke(n).value is True
            except Exception:passed=False
            print(("PASS " if passed else "FAIL ")+n,file=output)
            failures+=not passed
    print(f"{len(names)-failures}/{len(names)} passed",file=output)
    return 1 if failures else 0
