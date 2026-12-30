"""Stage the iOS 6 bundle, including images that predate Assets.car."""
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess

resources = Path("Resources")
output = Path("External/Resources")
assets = Path("vlc-ios/Images.xcassets")
library = Path("ImportedSources/MediaLibraryKit")
compiled = os.environ.get("VLC6_COMPILED_RESOURCES")


def copy(source, destination):
    if source.is_dir():
        shutil.copytree(source, destination)
    else:
        shutil.copy2(source, destination)


def compile_resource(source, name, tool):
    target = output / name
    if compiled:
        copy(Path(compiled) / name, target)
    elif tool == "ibtool":
        subprocess.run(["xcrun", tool, "--minimum-deployment-target", "6.1",
                        "--compile", target, source], check=True)
    else:
        subprocess.run(["xcrun", tool, "--sdkroot", "iphoneos",
                        "--iphoneos-deployment-target", "6.1", source, target], check=True)


def stage():
    if output.exists():
        shutil.rmtree(output)
    output.mkdir(parents=True)
    for item in resources.iterdir():
        if item.suffix in (".lproj", ".ttf", ".png", ".html", ".bundle"):
            copy(item, output / item.name)
    for folder in (resources / "web", resources / "arrows", Path("PAPasscode/Assets"),
                   assets / "LaunchImage.launchimage"):
        for item in folder.iterdir():
            if item.is_file() and item.name != "Contents.json":
                copy(item, output / item.name)

    for images in assets.rglob("*.imageset"):
        entries = json.loads((images / "Contents.json").read_text())["images"]
        for entry in entries:
            if "filename" not in entry:
                continue
            scale = entry.get("scale", "1x")
            suffix = "" if scale == "1x" else "@" + scale
            idiom = entry.get("idiom", "universal")
            if idiom != "universal":
                suffix += "~" + idiom
            source = images / entry["filename"]
            copy(source, output / (images.stem + suffix + source.suffix))

    info = plistlib.loads(Path("Sources/VLC for iOS-Info.plist").read_bytes())
    info.update(CFBundleExecutable="VLC6", CFBundleName="VLC6", MinimumOSVersion="6.1",
                UIDeviceFamily=[1, 2], CFBundleSupportedPlatforms=["iPhoneOS"])
    info.pop("UILaunchStoryboardName", None)
    icons = assets / "AppIcon.appiconset"
    for suffix, sizes in (("", (57, 29, 60)), ("~ipad", (72, 50, 29, 76))):
        names = ["AppIcon%dx%d" % (size, size) for size in sizes]
        for name in names:
            for icon in icons.glob(name + "*.png"):
                if "-" not in icon.name:
                    copy(icon, output / icon.name)
        info["CFBundleIcons" + suffix] = {"CFBundlePrimaryIcon": {"CFBundleIconFiles": names,
                                                                  "UIPrerenderedIcon": True}}
        info["CFBundleIconFiles" + suffix] = names
    (output / "Info.plist").write_bytes(plistlib.dumps(info))

    for folder in (resources, Path("Sources")):
        for source in sorted(folder.glob("*.xib")):
            if source.name.startswith(("VLCCloud", "VLCFirstStepsFourth", "Launch Screen")):
                continue
            compile_resource(source, source.stem + ".nib", "ibtool")
    compile_resource(library / "MediaLibrary.xcdatamodeld", "MediaLibrary.momd", "momc")
    mapping = "MappingModel_2_5_to_2_6"
    compile_resource(library / (mapping + ".xcmappingmodel"), mapping + ".cdm", "mapc")


if __name__ == "__main__":
    stage()
