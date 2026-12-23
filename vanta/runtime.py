"""Launch the separately built native VVM from trusted CLI code.

The subprocess is not an OS sandbox. Use independent containment, file/network
policy, wall-clock and memory limits when executing untrusted artifacts.
"""
from pathlib import Path
import subprocess
import tempfile
import shutil
import os


def vm_path(explicit=None):
    if explicit is not None:
        path = Path(explicit).expanduser().resolve()
    else:
        path = Path(__file__).resolve().parents[1] / "runtime" / "build" / "vvm"
    if not path.is_file() or not os.access(path, os.X_OK):
        raise RuntimeError("native VVM not found; run 'make runtime' or pass --vm-binary with a trusted executable")
    return path


def launch_vm(bytecode: Path, *, executable=None, verify_only=False, max_steps=100_000,
              allocation_mib=64, timeout=30):
    path = vm_path(executable)
    if not (1 <= int(max_steps) <= 100_000_000 and 1 <= int(allocation_mib) <= 256):
        raise ValueError("invalid VM limits")
    mode = "verify" if verify_only else "run"
    args = [str(path), mode, str(Path(bytecode).resolve())]
    if not verify_only:
        args.extend(["--max-steps", str(max_steps), "--allocation-mib", str(allocation_mib)])
    try:
        return subprocess.run(args, check=False, timeout=timeout).returncode
    except subprocess.TimeoutExpired:
        raise RuntimeError("VM exceeded process wall-clock limit") from None


def run_source_vm(source: str, *, executable=None, max_steps=100_000, allocation_mib=64):
    from .bytecode import compile_source
    text = compile_source(source)
    with tempfile.TemporaryDirectory(prefix="vanta-vm-") as tmp:
        artifact = Path(tmp) / "program.vbc"
        artifact.write_text(text, encoding="utf-8")
        return launch_vm(artifact, executable=executable, max_steps=max_steps,
                         allocation_mib=allocation_mib)


def compile_to_file(source: str, output: Path):
    from .bytecode import compile_source
    import os
    from tempfile import mkstemp
    text = compile_source(source)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = mkstemp(prefix=".vanta-vbc-",dir=output.parent)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp,output)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
