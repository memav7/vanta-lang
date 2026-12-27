"""Command line tooling for the experimental Vanta language."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from . import __version__
from . import supply


def native_library():
    """Only explicitly exported native functions are available to language code."""
    from .lang import Native
    from . import compute
    from .data import language_natives
    from .record_native import natives as internal_natives
    # A narrowly typed, pure host adapter. Host-level security and database
    # services require an explicit application integration, not arbitrary FFI.
    def find_sorted(values, target):
        if len(values) > 100_000 or any(a > b for a,b in zip(values, values[1:])):
            raise ValueError("binary search requires sorted bounded input")
        return compute.binary_search(values, target)
    return {
        **language_natives(),
        **internal_natives(),
        "sortInts": Native(("List[Int]",), "List[Int]", compute.sort_bounded),
        "parallelSquares": Native(("List[Int]",), "List[Int]", lambda xs: tuple(x*x for x in xs)),
        "binarySearch": Native(("List[Int]", "Int"), "Int", find_sorted),
        "topInts": Native(("List[Int]", "Int"), "List[Int]", compute.top_k),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(prog="vanta", description="Experimental secure programming language and toolchain")
    parser.add_argument("--version", action="version", version=f"Vanta {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "run"):
        p = commands.add_parser(name)
        p.add_argument("file", type=Path)
        p.add_argument("--locked", type=Path, help="require matching local project lock")
        p.add_argument("--db-config", type=Path, help="trusted operator manifest for source-interpreter named reads only")
        if name == "run":
            p.add_argument("--max-steps", type=int, default=100_000)
            p.add_argument("--engine", choices=("interpreter", "vm"), default="interpreter")
            p.add_argument("--vm-binary", type=Path)
            p.add_argument("--allocation-mib", type=int, default=64)
    p = commands.add_parser("compile", help="compile checked source to VANTA-BC 3")
    p.add_argument("file", type=Path)
    p.add_argument("--locked", type=Path)
    p.add_argument("-o", "--output", type=Path, required=True)
    p = commands.add_parser("aot", help="compile checked subset to a standalone native executable")
    p.add_argument("file", type=Path)
    p.add_argument("--locked", type=Path)
    p.add_argument("-o", "--output", type=Path, required=True)
    p.add_argument("--emit-cpp", action="store_true")
    p.add_argument("--native-cpu", action="store_true", help="optimize for this CPU only")
    p.add_argument("--cxx", help="trusted C++ compiler executable")
    p = commands.add_parser("llvm-aot", help="experimental direct LLVM scalar native library")
    p.add_argument("file", type=Path)
    p.add_argument("--function", required=True)
    p.add_argument("--locked", type=Path)
    p.add_argument("-o", "--output", type=Path, required=True)
    p.add_argument("--emit-optimized-ir", type=Path)
    p.add_argument("--llvm-library", type=Path)
    p = commands.add_parser("vm", help="execute or verify a bytecode file on native VVM")
    p.add_argument("file", type=Path)
    p.add_argument("--verify-only", action="store_true")
    p.add_argument("--vm-binary", type=Path)
    p.add_argument("--max-steps", type=int, default=100_000)
    p.add_argument("--allocation-mib", type=int, default=64)
    p = commands.add_parser("fmt", help="conservative source indentation")
    p.add_argument("file",type=Path)
    p.add_argument("--write",action="store_true")
    commands.add_parser("repl",help="interactive checked expressions")
    p=commands.add_parser("test",help="run named zero-arg Bool tests in native VVM")
    p.add_argument("file",type=Path)
    p.add_argument("--locked",type=Path)
    p=commands.add_parser("lock",help="write deterministic local module integrity lock")
    p.add_argument("file",type=Path)
    p.add_argument("-o","--output",type=Path,required=True)
    p = commands.add_parser("sbom", help="write a scoped CycloneDX source inventory")
    p.add_argument("--root", type=Path, default=Path("."))
    p.add_argument("--output", type=Path, default=Path("build/vanta.sbom.cdx.json"))
    for name in ("audit", "patch", "stage-patch"):
        p = commands.add_parser(name, help={"audit":"match a supplied dataset","patch":"produce a remediation plan; no changes made","stage-patch":"verify local signed-feed candidates and emit a staging manifest"}[name])
        p.add_argument("--sbom", type=Path, required=True)
        p.add_argument("--advisories", type=Path, required=True)
        p.add_argument("--signature", type=Path)
        p.add_argument("--public-key", type=Path)
        p.add_argument("--allow-unsigned", action="store_true", help="for explicit offline/testing datasets; not production trust")
        p.add_argument("--max-advisory-age-days", type=int, choices=range(1, 31), metavar="1..30",
                       help="require an authenticated UTC as_of timestamp no older than this many days")
        p.add_argument("--output", type=Path)
        if name == "stage-patch":
            p.add_argument("--wheelhouse", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "llvm-aot":
            from .llvm_scalar import build_shared
            from .project import load_project
            if args.file.resolve() == args.output.resolve() or (args.emit_optimized_ir and args.emit_optimized_ir.resolve() in (args.file.resolve(),args.output.resolve())):
                raise ValueError("LLVM output paths must differ from source and each other")
            build_shared(load_project(args.file,lock=args.locked),args.function,args.output,
                         library=args.llvm_library,optimized_ir=args.emit_optimized_ir)
            print(f"Wrote {args.output} (experimental LLVM scalar kernel)")
            return 0
        if args.command == "lock":
            from .project import write_project_lock
            write_project_lock(args.file,args.output)
            print(f"Wrote {args.output} (unsigned local module lock)")
            return 0
        if args.command == "fmt":
            from .tooling import format_source
            with args.file.open("rb") as f:raw=f.read(262145)
            if len(raw)>262144:raise ValueError("source exceeds 256 KiB")
            formatted=format_source(raw.decode("utf8"))
            if args.write:args.file.write_text(formatted,encoding="utf8")
            else:print(formatted,end="")
            return 0
        if args.command == "test":
            from .project import load_project
            from .tooling import run_tests
            return run_tests(load_project(args.file,lock=args.locked),native_library(),sys.stdout)
        if args.command == "repl":
            from .tooling import repl
            repl(native_library())
            return 0
        if args.command == "vm":
            from .runtime import launch_vm
            return launch_vm(args.file, executable=args.vm_binary, verify_only=args.verify_only, max_steps=args.max_steps, allocation_mib=args.allocation_mib)
        if args.command in ("check", "run", "compile", "aot"):
            from .lang import check, run
            from .project import load_project
            source = load_project(args.file,lock=args.locked)
            if args.command == "aot":
                from .aot import emit_cpp, build_native
                if args.emit_cpp:
                    args.output.parent.mkdir(parents=True, exist_ok=True)
                    args.output.write_text(emit_cpp(source), encoding="utf-8")
                else:
                    build_native(source,args.output,cxx=args.cxx,native_cpu=args.native_cpu)
                print(f"Wrote {args.output}")
                return 0
            if args.command == "compile":
                from .runtime import compile_to_file
                compile_to_file(source, args.output)
                print(f"Wrote {args.output}")
                return 0
            if args.command == "run" and args.engine == "vm":
                if args.db_config is not None:raise ValueError("database capabilities require source interpreter")
                from .runtime import run_source_vm
                return run_source_vm(source, executable=args.vm_binary, max_steps=args.max_steps, allocation_mib=args.allocation_mib)
            natives = native_library()
            if args.db_config is not None:
                from .db_bridge import load_database_manifest, database_natives
                natives.update(database_natives(load_database_manifest(args.db_config)))
            if args.command == "check":
                check(source, natives)
                print(f"OK: {args.file}")
            else:
                if not 1 <= args.max_steps <= 1_000_000:
                    raise ValueError("max-steps must be between 1 and 1000000")
                run(source, natives=natives, output=sys.stdout, max_steps=args.max_steps)
            return 0
        if args.command == "sbom":
            supply.atomic_json(args.output, supply.sbom(args.root))
            print(f"Wrote {args.output} (source/observed dependencies only)")
            return 0
        if args.command == "stage-patch" and args.allow_unsigned:
            raise ValueError("patch staging always requires an authenticated advisory feed")
        if args.allow_unsigned and args.max_advisory_age_days is not None:
            raise ValueError("advisory freshness policy requires an authenticated advisory feed")
        if not args.allow_unsigned:
            if not args.signature or not args.public_key:
                raise ValueError("signed advisory dataset required; explicit --allow-unsigned is for offline testing only")
            feed = supply.verify_signed_json(args.advisories, args.signature, args.public_key)
        else:
            print("WARNING: unsigned advisory dataset, authenticity not established", file=sys.stderr)
            feed = supply.read_json(args.advisories)
        if args.max_advisory_age_days is not None:
            supply.validate_advisory_freshness(feed, max_age_days=args.max_advisory_age_days)
        bom = supply.read_json(args.sbom)
        report = supply.audit(bom, feed)
        result = (report if args.command == "audit" else
                  supply.stage_patch(bom, feed, args.wheelhouse) if args.command == "stage-patch" else
                  supply.patch_plan(report))
        if args.output:
            supply.atomic_json(args.output, result)
            print(f"Wrote {args.output}")
        else:
            print(json.dumps(result, indent=2))
        return 2 if args.command == "audit" and report["match_count"] else 0
    except Exception as exc:
        # CLI uses controlled diagnostics, not raw tracebacks. This is not a
        # general log-redaction layer for arbitrary host adapters.
        print(f"Vanta error: {exc or type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
