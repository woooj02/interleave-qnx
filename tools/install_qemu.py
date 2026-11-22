#!/usr/bin/env python3
"""Install Ubuntu QEMU packages in the project cache without sudo or global edits."""
import argparse
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ("qemu-system-x86", "qemu-utils", "qemu-system-common", "qemu-system-data",
            "seabios", "ipxe-qemu", "libcacard0", "libdaxctl1", "libfdt1", "libndctl6",
            "libpmem1", "libslirp0", "libusbredirparser1t64", "ovmf")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cached-only", action="store_true")
    args = parser.parse_args()
    cache = ROOT / ".cache/tools"
    packages = cache / "debs"
    installed = cache / "root"
    packages.mkdir(parents=True, exist_ok=True)
    installed.mkdir(parents=True, exist_ok=True)
    if not args.cached_only:
        subprocess.run(["apt-get", "download", *PACKAGES], cwd=packages, check=True)
    archives = sorted(packages.glob("*.deb"))
    if not archives:
        raise SystemExit("No cached packages; run without --cached-only on Ubuntu")
    for archive in archives:
        subprocess.run(["dpkg-deb", "--extract", str(archive), str(installed)], check=True, capture_output=True)
    firmware = installed / "usr/share/qemu"
    firmware.mkdir(parents=True, exist_ok=True)
    for directory in (installed / "usr/share/seabios", installed / "usr/lib/ipxe", installed / "usr/share/ipxe"):
        if not directory.is_dir():
            continue
        for source in directory.iterdir():
            target = firmware / source.name
            if source.is_file() and not target.exists():
                target.symlink_to(os.path.relpath(source, firmware))
    commands = cache / "bin"
    commands.mkdir(exist_ok=True)
    for name in ("qemu-system-x86_64", "qemu-img"):
        wrapper = commands / name
        wrapper.write_text('''#!/usr/bin/env python3
import os
from pathlib import Path
import sys
root = Path(__file__).resolve().parent.parent / "root"
name = Path(__file__).name
environment = dict(os.environ)
paths = [str(root / part) for part in ("usr/lib/x86_64-linux-gnu", "lib/x86_64-linux-gnu")]
if environment.get("LD_LIBRARY_PATH"):
    paths.append(environment["LD_LIBRARY_PATH"])
environment["LD_LIBRARY_PATH"] = ":".join(paths)
environment["QEMU_MODULE_DIR"] = str(root / "usr/lib/x86_64-linux-gnu/qemu")
options = ["-L", str(root / "usr/share/qemu")] if name == "qemu-system-x86_64" else []
os.execve(str(root / "usr/bin" / name), [name, *options, *sys.argv[1:]], environment)
''')
        wrapper.chmod(0o755)
        completed = subprocess.run([str(wrapper), "--version"], check=True, capture_output=True, text=True)
        print(completed.stdout.splitlines()[0])
    print(json.dumps({"status": "installed", "location": "project-cache", "packages": len(archives),
                      "activation": "source tools/activate_tools.sh"}))


if __name__ == "__main__":
    main()
