"""Restore SDK aliases flattened by archival tools and verify the armv7 linker."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from libvlc import check_armv7_link


def restore_links(sdk):
    restored = 0
    for root in (sdk / "usr/include", sdk / "usr/lib", sdk / "System/Library/Frameworks",
                 sdk / "System/Library/PrivateFrameworks"):
        # Framework aliases such as Headers can depend on Versions/Current.
        for path in sorted(root.rglob("*"), key=lambda item: item.name != "Current"):
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 512:
                continue
            if (path.suffix not in (".dylib", ".tbd", ".a", ".h") and
                    path.parent.suffix != ".framework" and path.name != "Current"):
                continue
            # A flattened symlink contains just its relative destination.
            data = path.read_bytes()
            if not re.fullmatch(rb"[A-Za-z0-9_+./-]+", data):
                continue
            target = data.decode("ascii")
            destination = path.parent / target
            if (Path(target).is_absolute() or not destination.resolve().is_relative_to(sdk)
                    or not destination.exists() or destination.samefile(path)):
                continue
            with tempfile.TemporaryDirectory(dir=path.parent) as directory:
                link = Path(directory) / "link"
                link.symlink_to(target, target_is_directory=destination.is_dir())
                link.replace(path)
            restored += 1
    print(f"Restored {restored} SDK symlinks in {sdk.name}", flush=True)


def main():
    sdk = Path(sys.argv[1]).resolve(strict=True)
    restore_links(sdk)
    for name in ("libSystem.dylib", "libSystem.tbd"):
        system = sdk / "usr/lib" / name
        if system.is_file():
            print(f"{name} resolves to {system.resolve().name} ({system.stat().st_size} bytes)", flush=True)
    try:
        check_armv7_link(sdk, dict(os.environ, SDKROOT=str(sdk), IPHONEOS_DEPLOYMENT_TARGET="6.1"))
    except subprocess.CalledProcessError as error:
        raise SystemExit(f"armv7 SDK validation failed for {sdk.name} (exit {error.returncode})")


if __name__ == "__main__":
    main()
