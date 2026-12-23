"""From project root: make embed; python3 -m examples.embed_python"""
from pathlib import Path
from vanta.embed import Program, Limits

with Program.compile(Path("examples/embedding.vanta").read_text(encoding="utf8")) as program:
    print(program.invoke("qualifies", 725, 8000, limits=Limits(steps=1000)).value)
    print(program.invoke("add", 20, 22).value)
