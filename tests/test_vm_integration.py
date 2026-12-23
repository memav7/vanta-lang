"""Differential interpreter/standalone VM tests. Build with make runtime first."""
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from vanta.__main__ import native_library
from vanta.bytecode import compile_source
from vanta.lang import run

ROOT=Path(__file__).resolve().parents[1]
VM=ROOT/"runtime"/"build"/"vvm"

def native_execution(source, *args):
    bytecode=compile_source(source)
    with tempfile.TemporaryDirectory() as temp:
        path=Path(temp)/"p.vbc"
        path.write_text(bytecode,encoding="utf-8")
        return subprocess.run([str(VM),"run",str(path),*args],text=True,capture_output=True,timeout=5)

def execute_artifact(text, mode="run", *args):
    with tempfile.TemporaryDirectory() as temp:
        path=Path(temp)/"p.vbc"
        path.write_text(text,encoding="utf-8")
        return subprocess.run([str(VM),mode,str(path),*args],text=True,capture_output=True,timeout=5)

@unittest.skipUnless(VM.is_file() and os.access(VM,os.X_OK), "build native runtime with make runtime")
class VMIntegration(unittest.TestCase):
    def agree(self, source):
        out=io.StringIO()
        run(source,natives=native_library(),output=out)
        result=native_execution(source)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stdout, out.getvalue())

    def test_original_program(self):
        self.agree((ROOT/"examples"/"hello.vanta").read_text())

    def test_loops_recursion_and_scope(self):
        self.agree("""
fn fib(n: Int) -> Int {
  if n < 2 { return n; }
  return fib(n-1) + fib(n-2);
}
fn main() {
  let numbers: List[Int] = [3,1,4,1,5];
  var sum = 0;
  for n in numbers {
    let y = n * 2;
    sum = sum + y;
  }
  var step=0;
  while step < 3 { step=step+1; }
  if step == 3 { let sum = 20; print(sum); }
  print(sum);
  print(fib(10));
}
""")

    def test_booleans_short_circuit_lists_and_sort(self):
        self.agree("""
fn fail() -> Bool { return (1 / 0) == 0.0; }
fn main() {
  print(false && fail());
  print(true || fail());
  let empty: List[Int] = [];
  let nested: List[List[Int]] = [[1,2],empty,[3]];
  print(nested);
  print(nested[0][1]);
  print(topInts([2,9,4,1],2));
  print(parallelSquares([2,9,4,1]));
  print(binarySearch([1,2,2,4],2));
  print(binarySearch([1,2,2,4],7));
}
""")

    def test_chunked_list_literal_over_stack_limit(self):
        values = ",".join(str(i) for i in range(5000))
        source = "fn main(){let xs=[" + values + "];print(len(xs));print(xs[127]);print(xs[128]);print(xs[4096]);print(xs[4999]);}"
        self.agree(source)
        artifact = compile_source(source)
        self.assertIn("LISTFLAT 40", artifact)
        self.assertEqual(execute_artifact(artifact, "verify").returncode, 0)

    def test_unicode_and_modulo(self):
        self.agree('fn main() { print(len("हिन्दी😀")); print("Hello 😀"); print(-7 % 3); print(7 % -3); }')

    def test_verifier_rejects_hostile_artifact(self):
        artifact = "VANTA-BC 2\nFUNC main 0 0 Unit\nJMP 1000\nPUSHU\nRET\nEND\nDONE\n"
        result=execute_artifact(artifact,"verify")
        self.assertNotEqual(result.returncode,0)
        self.assertNotIn("Traceback",result.stderr)

    def test_runtime_rejects_opaque_print_and_bad_types(self):
        for code in ("PUSHS 68696464656e\nUNTRUST\nPRINT\nRET", "PUSHI 4\nPUSHB 0\nADD\nPOP\nPUSHU\nRET",
                     "LOAD 0\nPOP\nPUSHU\nRET"):
            artifact=f"VANTA-BC 2\nFUNC main 0 1 Unit\n{code}\nEND\nDONE\n"
            result=execute_artifact(artifact)
            self.assertNotEqual(result.returncode,0,result.stdout)
            self.assertNotIn("hidden",result.stderr)
            self.assertNotIn("hidden",result.stdout)

    def test_step_budget(self):
        result=native_execution("fn main() { while true { let x=1; } }","--max-steps","50")
        self.assertNotEqual(result.returncode,0)

    def test_compiled_artifact_reproducible(self):
        source=(ROOT/"examples"/"hello.vanta").read_text()
        self.assertEqual(compile_source(source),compile_source(source))
        self.assertEqual(execute_artifact(compile_source(source),"verify").returncode,0)
