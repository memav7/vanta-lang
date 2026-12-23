import io
import tempfile
import time
import unittest
from pathlib import Path
from vanta.project import load_project
from vanta.tooling import format_source
from vanta.tasks import TaskScope,TaskCancelled
from vanta.lang import VantaError,run
from vanta.__main__ import native_library

class IntegrationsV8(unittest.TestCase):
    def test_imports(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            (p/'math.vanta').write_text('fn twice(x:Int)->Int{return x*2;}')
            (p/'main.vanta').write_text('import "math.vanta";\nfn main(){print(twice(21));}')
            out=io.StringIO();run(load_project(p/'main.vanta'),natives=native_library(),output=out)
            self.assertEqual(out.getvalue(),'42\n')
            (p/'math.vanta').write_text('import "main.vanta";\n')
            with self.assertRaises(VantaError):load_project(p/'main.vanta')
    def test_formatter(self):
        src='fn main() {\nprint("}"); // {\n}\n'
        self.assertEqual(format_source(src),'fn main() {\n    print("}"); // {\n}\n')
        self.assertEqual(format_source(format_source(src)),format_source(src))
    def test_task_scope_order(self):
        with TaskScope('synthetic',timeout=1,workers=2) as scope:
            f=[scope.submit(lambda c,x:(c.checkpoint(),x*x)[1],i) for i in range(10)]
        self.assertEqual([x.result() for x in f],[i*i for i in range(10)])
        with self.assertRaises(RuntimeError):scope.submit(lambda c:None)
    def test_task_scope_deadline(self):
        def spin(c):
            while True:
                c.checkpoint()
                time.sleep(.001)
        with self.assertRaises(TaskCancelled):
            with TaskScope('synthetic',timeout=.02) as scope:scope.submit(spin)
