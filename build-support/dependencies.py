"""Prepare the pinned source dependencies for the armv7 Theos build."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import urllib.request

ROOT = Path.cwd()
SOURCE = ROOT / "ImportedSources"
EXTERNAL = ROOT / "External"
INCLUDE = EXTERNAL / "include"
LIB = EXTERNAL / "lib"
MODELS = EXTERNAL / "Models"
MODEL_NAMES = ("MediaLibrary.xcdatamodeld", "MappingModel_2_5_to_2_6.xcmappingmodel")
ARCHIVES = ("libMobileVLCKit.a", "libMediaLibraryKit.a", "libVLCDependencies.a")
PODS = {
    "OBSlider": "1.1.0",
    "GHSidebarNav": "1.0.0",
    "InAppSettingsKit": "2.2.2",
    "upnpx": "1.3.4",
    "VLC-LXReorderableCollectionViewFlowLayout": "0.1.3v",
    "VLC-WhiteRaccoon": "1.0.0",
}


def run(*args, cwd=ROOT, **kwargs):
    return subprocess.run(args, cwd=cwd, check=True, **kwargs)


def checkout(name, url, revision):
    directory = SOURCE / name
    if not directory.exists():
        run("git", "clone", "--filter=blob:none", "--no-checkout", url, directory)
        run("git", "checkout", "--detach", revision, cwd=directory)
        run("git", "submodule", "update", "--init", "--recursive", cwd=directory)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=directory, text=True).strip()
    expected = subprocess.check_output(["git", "rev-parse", revision + "^{commit}"],
                                       cwd=directory, text=True).strip()
    if head != expected:
        raise SystemExit(f"{name} must be checked out at {revision}")
    return directory


def checkout_vlckit():
    SOURCE.mkdir(parents=True, exist_ok=True)
    return checkout("VLCKit", os.getenv("VLCKIT_URL", "https://github.com/videolan/vlckit.git"), "60f6062d")


def pod(name, version):
    digest = hashlib.md5(name.encode()).hexdigest()
    path = f"Specs/{'/'.join(digest[:3])}/{name}/{version}/{name}.podspec.json"
    print(f"Resolving {name} {version}", flush=True)
    errors = []
    for host in ("https://raw.githubusercontent.com/CocoaPods/Specs/master", "https://cdn.cocoapods.org"):
        request = urllib.request.Request(f"{host}/{path}", headers={"User-Agent": "VLC6-Theos/2.6.7"})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                spec = json.load(response)
        except (OSError, ValueError) as error:
            errors.append(f"{host}: {error}")
            continue
        if spec.get("name") != name or spec.get("version") != version:
            raise SystemExit(f"Unexpected podspec for {name} {version} from {host}")
        source = spec["source"]
        url = source["git"].replace("git://", "https://").replace("http://", "https://")
        return checkout(name, url, source.get("commit") or source["tag"])
    raise SystemExit(f"Cannot resolve {name} {version}: {'; '.join(errors)}")


def project_sources(directory, target):
    """Read the library target's compilation phase without invoking xcodebuild."""
    project = directory / (target + ".xcodeproj") / "project.pbxproj"
    if not project.is_file():
        project = next(directory.glob("*.xcodeproj/project.pbxproj"))
    data = json.loads(subprocess.check_output(["plutil", "-convert", "json", "-o", "-", project]))
    objects = data["objects"]
    native = next(item for item in objects.values()
                  if item["isa"] == "PBXNativeTarget" and item.get("name") == target)
    phase = next(objects[ref] for ref in native["buildPhases"] if objects[ref]["isa"] == "PBXSourcesBuildPhase")
    sources = []
    for ref in phase["files"]:
        file = objects[objects[ref]["fileRef"]]
        path = Path(file.get("path", file.get("name", "")))
        if path.suffix not in (".m", ".mm", ".c", ".cpp"):
            continue
        matches = [p for p in directory.rglob(path.name) if "vlc" not in p.relative_to(directory).parts]
        if len(matches) != 1:
            raise SystemExit(f"Cannot resolve {target} source {path}: {matches}")
        sources.extend(matches)
    return sources


def stage_headers(directory, namespace=None):
    dest = INCLUDE / namespace if namespace else INCLUDE
    dest.mkdir(exist_ok=True)
    for header in directory.rglob("*.h"):
        if "vlc" in header.relative_to(directory).parts:
            continue
        if any(part.lower() in ("examples", "demo", "test", "tests", "samples", "sample")
               for part in header.relative_to(directory).parts):
            continue
        shutil.copy2(header, dest / header.name)


def dependency_sources(directory):
    excluded = {"example", "examples", "demo", "test", "tests", "samples", "sample",
                "macos", "osx", "tvos", "watchos", "catalyst", "app", "supporting files"}
    files = []
    for path in sorted(directory.rglob("*.m")):
        if any(part.lower() in excluded or "demo" in part.lower() or "test" in part.lower()
               for part in path.relative_to(directory).parts):
            continue
        if path.name in ("main.m", "AppDelegate.m", "Reachability.m") or path.name.endswith("AppDelegate.m"):
            continue
        files.append(path)
    return files


def write_inputs(name, sources, flags):
    if not sources:
        raise SystemExit(f"Empty source list for {name}")
    paths = [str(Path("src") / path.relative_to(SOURCE)) for path in sources]
    if any(" " in path for path in paths):
        raise SystemExit(f"Unexpected spaces in {name} sources: {paths}")
    return f"lib{name}_FILES = {' '.join(paths)}\nlib{name}_CFLAGS = {flags}\n"


def cache_ready(stamp, build_id):
    if not stamp.is_file() or stamp.read_text() != build_id:
        return False
    if not all((LIB / name).is_file() for name in ARCHIVES):
        return False
    if not all((MODELS / name).is_dir() for name in MODEL_NAMES):
        return False
    if not all((INCLUDE / name / (name + ".h")).is_file() for name in ("MobileVLCKit", "MediaLibraryKit")):
        return False
    flags = LIB / "vlc-link.flags"
    if not flags.is_file():
        return False
    files = flags.read_text().splitlines()
    return bool(files) and all((ROOT / line.strip('"')).is_file() for line in files)


def build(target):
    sdk = target.split(":")[2]
    sdkroot = Path(os.environ["THEOS"]) / "sdks" / f"iPhoneOS{sdk}.sdk"
    if not sdkroot.is_dir():
        raise SystemExit(f"Missing SDK: {sdkroot}")
    stamp = LIB / "build-target"
    revision = hashlib.sha256()
    for path in (Path(__file__), Path("build-support/libraries.mk"), Path("build-support/libvlc.py")):
        revision.update(path.read_bytes())
    build_id = target + ":" + revision.hexdigest()
    if cache_ready(stamp, build_id):
        print(f"Using cached armv7 libraries for {target}", flush=True)
        return
    stamp.unlink(missing_ok=True)
    for folder in (SOURCE, INCLUDE, LIB):
        folder.mkdir(parents=True, exist_ok=True)
    if not (EXTERNAL / "src").exists():
        (EXTERNAL / "src").symlink_to(SOURCE, target_is_directory=True)
    kit = checkout_vlckit()
    library = checkout("MediaLibraryKit", os.getenv("MEDIALIBRARYKIT_URL",
                       "https://code.videolan.org/videolan/MediaLibraryKit.git"), "1a308536")
    http = checkout("CocoaHTTPServer", "https://github.com/fkuehne/CocoaHTTPServer.git",
                    "a73589dbb4c67a3a6e6441e1981ba1b5b70a77ad")
    dependencies = [pod(name, version) for name, version in PODS.items()]
    run(sys.executable, "build-support/libvlc.py", kit, sdkroot, LIB)

    for name in MODEL_NAMES:
        shutil.copytree(library / name, MODELS / name, dirs_exist_ok=True)
    stage_headers(kit, "MobileVLCKit")
    stage_headers(library, "MediaLibraryKit")
    for folder in dependencies + [http]:
        stage_headers(folder)
    for namespace in ("MediaLibraryKit", "MobileVLCKit"):
        if not (INCLUDE / namespace / (namespace + ".h")).exists():
            raise SystemExit(f"Missing public header for {namespace}")
        for header in (INCLUDE / namespace).glob("*.h"):
            shutil.copy2(header, INCLUDE / header.name)

    http_files = set(re.findall(r"/\* ([^/]+?\.m) in Sources \*/",
                                Path("VLC for iOS.xcodeproj/project.pbxproj").read_text()))
    sources = [path for path in http.rglob("*.m") if path.name in http_files]
    required = {"HTTPServer.m", "HTTPConnection.m", "GCDAsyncSocket.m", "MultipartFormDataParser.m"}
    missing = required - {path.name for path in sources}
    if missing:
        raise SystemExit(f"Missing CocoaHTTPServer sources: {sorted(missing)}")
    for folder in dependencies:
        sources.extend(dependency_sources(folder))
    inputs = write_inputs("VLCDependencies", sources, "-I../Sources")
    inputs += write_inputs("MediaLibraryKit", project_sources(library, "MediaLibraryKit"), "-Iinclude/MediaLibraryKit")
    inputs += write_inputs("MobileVLCKit", project_sources(kit, "MobileVLCKit"),
                           "-Iinclude/MobileVLCKit -Iinclude/vlc -Iinclude")
    (EXTERNAL / "inputs.mk").write_text(inputs)
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("THEOS_", "_THEOS_", "MAKE"))}
    run("make", "-f", "../build-support/libraries.mk", "all", "TARGET=" + target, "ARCHS=armv7",
        "FINALPACKAGE=1", cwd=EXTERNAL, env=env)
    for name in ARCHIVES:
        archive = next((EXTERNAL / ".theos/obj").rglob(name))
        run("lipo", "-verify_arch", "armv7", archive)
        shutil.copy2(archive, LIB / name)
    stamp.write_text(build_id)
    if not cache_ready(stamp, build_id):
        raise SystemExit("Incomplete armv7 library or resource inputs")


if __name__ == "__main__":
    if sys.argv[1] == "--checkout-vlckit":
        checkout_vlckit()
    else:
        build(sys.argv[1])
