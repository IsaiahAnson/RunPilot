"""Run a disposable System.IO test on Unity's Mono. No game, Steam, profile or save path is opened for writing."""
import argparse
import ctypes
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def embedded():
    # Only this child hosts Mono. Both the runtime and its managed dependencies are private copies.
    mono = ctypes.CDLL(str(Path("mono-2.0-bdwgc.dll").resolve()))
    ptr, string = ctypes.c_void_p, ctypes.c_char_p

    def call(name, result, types, *args):
        fn = getattr(mono, name)
        fn.restype, fn.argtypes = result, types
        return fn(*args)

    folder = str(Path.cwd()).encode("utf-8")
    call("mono_set_assemblies_path", None, [string], folder)
    domain = call("mono_jit_init_version", ptr, [string, string], b"RunPilotFileTest", b"v4.0.30319")
    if not domain:
        raise RuntimeError("Unity Mono failed to initialize")
    assembly = call("mono_domain_assembly_open", ptr, [ptr, string], domain, b"Probe.exe")
    if not assembly:
        raise RuntimeError("Mono could not load the test")
    return call("mono_jit_exec", ctypes.c_int, [ptr, ptr, ctypes.c_int, ctypes.POINTER(string)],
                domain, assembly, 1, (string * 1)(b"Probe.exe"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game", type=Path, help="installed R.E.P.O. directory, read only")
    parser.add_argument("core", type=Path, help="BepInEx core directory, read only")
    args = parser.parse_args()
    managed = args.game / "REPO_Data" / "Managed"
    runtime = args.game / "MonoBleedingEdge" / "EmbedRuntime"
    sdk = subprocess.check_output(["dotnet", "--list-sdks"], text=True).splitlines()[-1]
    version, base = sdk.split(" [")
    csc = Path(base.rstrip("]")) / version / "Roslyn" / "bincore" / "csc.dll"
    guard = ROOT / "plugin" / "RunPilot.Guard"
    subprocess.run(["dotnet", "build", guard, "-c", "Release", "-nologo", "-v", "quiet"], cwd=ROOT, check=True)
    with tempfile.TemporaryDirectory(prefix="rp-managed-") as name:
        folder = Path(name)
        shutil.copyfile(guard / "bin" / "Release" / "netstandard2.1" / "RunPilot.Guard.dll", folder / "RunPilot.Guard.dll")
        for dll in ("mono-2.0-bdwgc.dll", "MonoPosixHelper.dll"):
            shutil.copyfile(runtime / dll, folder / dll)
        for dll in [managed / "mscorlib.dll", managed / "netstandard.dll", *managed.glob("System*.dll"),
                    args.core / "0Harmony.dll", *args.core.glob("MonoMod.*.dll"), *args.core.glob("Mono.Cecil*.dll")]:
            shutil.copyfile(dll, folder / dll.name)
        subprocess.run(["dotnet", csc, "-nologo", "-nostdlib", "-r:mscorlib.dll", "-r:System.dll", "-r:System.Core.dll",
                        "-out:Probe.exe", ROOT / "tools" / "ManagedFileProbe.cs"], cwd=folder, check=True)
        runner = "import runpy, sys; sys.exit(runpy.run_path(sys.argv[1])['embedded']())"
        child = subprocess.run([sys.executable, "-B", "-I", "-c", runner, str(Path(__file__).resolve())],
                               cwd=folder, timeout=60, capture_output=True)
        for line in child.stdout.splitlines():
            if line.startswith(b"probe: "):
                print(line.decode("utf-8", "replace"))
        if child.returncode or b"probe: verified" not in child.stdout.splitlines():
            raise SystemExit("Unity managed file test failed (child exit %d)" % child.returncode)


if __name__ == "__main__":
    main()
