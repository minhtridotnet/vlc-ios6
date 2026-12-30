"""Build the VLC revision selected by VLCKit and verify static decoder registration."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


def adapt_script(kit, sdk):
    # The old script uses the active Xcode SDK, builds all slices and invokes
    # xcodebuild for the wrapper. Keep its VLC checkout, patches and contribs.
    script = (kit / "buildMobileVLCKit.sh").read_text()
    script = script.replace("git://git.videolan.org/vlc.git", "https://code.videolan.org/videolan/vlc.git")
    script = script.replace("git://github.com/", "https://github.com/")
    script = re.sub(r"^([ \t]*SDKROOT=).*$", lambda match: match[1] + '"' + str(sdk) + '"', script, flags=re.M)
    script = re.sub(r"^([ \t]*SDK_MIN=).*$", r"\g<1>6.1", script, flags=re.M)
    script = re.sub(r"^([ \t]*(?:ARCHS|ARCHITECTURES|architectures|archs)=).*armv7.*$",
                    r"\g<1>armv7", script, flags=re.M)
    script = re.sub(r"for arch in armv7[ \t]+[^;\n]+", "for arch in armv7", script)
    script = script.replace("--disable-avcodec", "--enable-avcodec").replace("--disable-a52", "--enable-a52")
    script = script.replace("--disable-ffmpeg", "--enable-ffmpeg")
    script = script.replace("git://code.videolan.org/", "https://code.videolan.org/")
    script = script.replace("http://git.videolan.org/git/vlc.git", "https://code.videolan.org/videolan/vlc.git")
    script = re.sub(r"(?m)^([ \t]*)(?:buildxcodeproj|xcodebuild)[ \t]+(?:[^\n]*\\\n)*[^\n]*",
                    r"\1:", script)

    script = script.replace("-fembed-bitcode", "")
    if re.search(r"(?m)^\s*xcodebuild\b", script):
        raise SystemExit("Unexpected VLCKit build script. Check the pinned revision.")
    path = kit / "build-armv7.sh"
    path.write_text(script)
    return path


def symbols(archive):
    return subprocess.check_output(["nm", "-g", archive], text=True, errors="replace")


def verify_codecs(plugins, avcodec):
    if not any("avcodec" in p.name for p in plugins):
        raise SystemExit("VLC avcodec plugin missing")
    available = symbols(avcodec)
    for codec in ("ac3", "eac3"):
        if not re.search(r"\b[DS] _?ff_" + codec + r"_decoder\b", available):
            raise SystemExit(f"Missing {codec.upper()} decoder in {avcodec}")
    print("Verified AC-3 and E-AC-3 and the VLC avcodec plugin", flush=True)


def collect(kit, lib):
    headers = list(kit.rglob("vlc-plugins-iPhone.h")) + list(kit.rglob("vlc-plugins-ios.h"))
    if not headers:
        headers = [p for p in kit.rglob("vlc-plugins*.h") if "simulator" not in p.name.lower()]
    if len(headers) != 1:
        raise SystemExit(f"Expected one generated VLC plugin registry, found {headers}")
    registry = headers[0]
    entries = set(re.findall(r"\bvlc_entry__[a-zA-Z0-9_]+", registry.read_text()))
    if not entries:
        raise SystemExit("Empty VLC static plugin registry")

    candidates = list(kit.rglob("libvlc.a"))
    core = next((p for p in candidates if "install" in str(p) and "Simulator" not in str(p)), None)
    if not core:
        raise SystemExit(f"Missing installed libvlc.a: {candidates}")
    install = next(p for p in core.parents if p.name.startswith("install"))
    plugins = sorted(install.rglob("lib*_plugin.a"))
    if not plugins:
        raise SystemExit("No VLC plugins found")
    core_libraries = sorted(p for p in install.rglob("*.a") if p not in plugins)
    contribs = list(kit.rglob("libavcodec.a"))
    avcodec = next((p for p in contribs if "armv7" in str(p) and "armv7s" not in str(p)), None)
    if not avcodec:
        avcodec = next((p for p in contribs if "install" in str(p)), None)
    if not avcodec:
        raise SystemExit("Missing armv7 libavcodec.a")
    verify_codecs(plugins, avcodec)
    all_libraries = plugins + core_libraries
    names = {p.name for p in all_libraries}
    all_libraries.extend(p for p in sorted(avcodec.parent.glob("*.a")) if p.name not in names)
    registered = set()
    for plugin in plugins:
        registered.update(re.findall(r"\b_vlc_entry__([a-zA-Z0-9_]+)", symbols(plugin)))
    missing = entries - {"vlc_entry__" + name for name in registered}
    if missing:
        raise SystemExit(f"Missing registered plugins: {sorted(missing)}")
    if not any("avcodec" in entry for entry in entries):
        raise SystemExit("avcodec is absent from the static plugin registry")
    include = lib.parent / "include"
    shutil.copy2(registry, include / registry.name)
    vlc_headers = next(kit.rglob("include/vlc/vlc.h")).parent
    shutil.copytree(vlc_headers, include / "vlc", dirs_exist_ok=True)
    flags = []
    for archive in all_libraries:
        subprocess.run(["lipo", "-verify_arch", "armv7", archive], check=True)
        flags.append('"' + str(archive) + '"')
    (lib / "vlc-link.flags").write_text("\n".join(flags) + "\n")


def main():
    kit, sdk, lib = map(Path, sys.argv[1:])
    script = adapt_script(kit, sdk)
    env = os.environ.copy()
    env.update(SDKROOT=str(sdk), IPHONEOS_DEPLOYMENT_TARGET="6.1", ARCHS="armv7",
               CFLAGS="-Wno-error=implicit-function-declaration -Wno-error=incompatible-pointer-types")
    arguments = ["bash", script, "-k", sdk.stem.removeprefix("iPhoneOS")]
    if re.search(r"\ba\)\s*", script.read_text()):
        arguments.extend(["-a", "armv7"])
    subprocess.run(arguments, cwd=kit, env=env, check=True)
    collect(kit, lib)


if __name__ == "__main__":
    main()
