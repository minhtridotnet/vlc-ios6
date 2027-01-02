"""Build the VLC 2.2 maintenance branch for armv7 and verify static decoder registration."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


VLC_URL = "https://github.com/videolan/vlc-2.2.git"
VLC_BRANCH = "master"
CONTRIB_MIRROR = "https://download.videolan.org/pub/contrib"
IOS_LINK_FLAGS = "-miphoneos-version-min=6.1 -Wl,-ld_classic"


def fail_fast(script):
    # Preserve the shebang and enable errexit before any commands.
    lines = script.splitlines(keepends=True)
    start = 1 if script.startswith("#!") else 0
    if lines[start:start + 1] != ["set -e\n"]:
        lines.insert(start, "set -e\n")
    # Preserve the failing command even when an upstream script redirects stdout.
    failure = (
        "trap 'status=$?; printf \"VLC build failed in %s:%s (exit %s): %s\\n\" "
        "\"$0\" \"$LINENO\" \"$status\" \"$BASH_COMMAND\" >&2; exit \"$status\"' ERR\n"
    )
    if failure not in lines:
        lines.insert(start + 1, failure)
    # Bash exempts the left hand side of && from errexit.
    return re.sub(r"(?m)^([ \t]*)make[ \t]+&&[ \t]+make\b", r"\1make\n\1make", "".join(lines))


def adapt_ios_script(script):
    script = fail_fast(configure_vlc(script))
    # VLC 2.2's contrib bootstrap takes --host but rejects --arch. Keep
    # the armv7 compiler flags and the per-architecture installation prefix.
    def prepare_bootstrap(match):
        command = re.sub(r"[ \t]+--arch=(?:\$\{ARCH\}|\$ARCH|armv7)(?=[ \t\\\n]|$)", "", match[0])
        # The iOS build skips automatic GPL package selection. Request just
        # liba52 explicitly so VLC's a52 plugin can find its headers.
        if "--enable-a52" not in command:
            command = command.replace("../bootstrap", "../bootstrap --enable-a52", 1)
        return command

    script = re.sub(r"(?m)^[ \t]*\.\./bootstrap\b(?:[^\n]*\\\n)*[^\n]*",
                    prepare_bootstrap, script)
    # Pass the deployment target to Clang itself so it selects the iOS
    # runtime and linker for configure's executable tests.
    if IOS_LINK_FLAGS not in script:
        script = re.sub(
            r"(?m)^([ \t]*)\.\./bootstrap\b",
            lambda match: (match[1] + 'export LDFLAGS="$LDFLAGS ' + IOS_LINK_FLAGS + '"\n'
                           + match[0]), script)
    # The checkout persists across local builds. Apply the host setup only once.
    host_path = 'export PATH="$VLC6_MAKE_BIN:$PATH:$VLC6_HOST_PATH"'
    if host_path in script:
        return script
    script = script.replace('export PATH="$PATH:$VLC6_HOST_PATH"\n', '')
    # VLC's fixed PATH omits Homebrew on Apple Silicon and unlinked formulae.
    script = re.sub(r"(?m)^([ \t]*(?:export[ \t]+)?PATH=.*)$",
                    lambda match: match[0] + "\n" + host_path, script)
    # Keep the iPhoneOS sysroot out of the native tools build, then restore
    # the environment for contribs by leaving the subshell.
    return re.sub(
        r"""(?m)^([ \t]*(?:spushd|pushd)[ \t]+[^\n]*extras/tools/?['"]?[ \t]*\n)"""
        r"((?:[^\n]*\n)*?)(^[ \t]*(?:spopd|popd)[ \t]*(?:#.*)?$)",
        r"\1(\n    unset SDKROOT IPHONEOS_DEPLOYMENT_TARGET ARCHS\n    set -e\n\2)\n\3",
        script)


def configure_vlc(script):
    for codec in ("a52", "avcodec", "ffmpeg"):
        script = script.replace("--disable-" + codec, "--enable-" + codec)
    # The Mac's pkg-config can find ncursesw even though the iOS SDK has
    # no ncurses headers. Disable the terminal UI only in VLC's configure.
    def configure(match):
        command = match[0].replace("--enable-ncurses", "--disable-ncurses")
        flags = ("--enable-a52", "--enable-avcodec", "--disable-ncurses")
        missing = [flag for flag in flags if flag not in command]
        if missing:
            command = match[1] + " " + " ".join(missing) + command[len(match[1]):]
        return command

    return re.sub(r'(?m)^([ \t]*(?:"?[^ \t\n"]*/)?configure"?)(?=[ \t])(?:[^\n]*\\\n)*[^\n]*',
                  configure, script)


def use_contrib_mirror(vlc):
    for path in (vlc / "contrib/src").rglob("*.mak"):
        original = path.read_text()
        data = re.sub(r"https?://downloads?\.videolan\.org/pub/contrib\b", CONTRIB_MIRROR, original)
        data = re.sub(r"http://downloads?\.videolan\.org/", "https://download.videolan.org/", data)
        if path.name == "main.mak" and "# VLC6 HTTPS mirror" not in data:
            # Old recipes call download directly for HTTP URLs. Preserve the
            # upstream downloader and checksum rules for both download attempts.
            data, count = re.subn(r"(?m)^download(\s*[:?+]?=)", r"vlc6_download\1", data)
            if count:
                data += f"""
# VLC6 HTTPS mirror
# libvpx archives live in the vpx subdirectory of the mirror.
vlc6_mirror_path = $(if $(filter libvpx-%,$(notdir $@)),vpx/)$(notdir $@)
download = $(if $(filter http://%,$(1)),$(call vlc6_download,{CONTRIB_MIRROR}/$(vlc6_mirror_path)) || )$(call vlc6_download,$(1))
"""
        if data != original:
            path.write_text(data)


def prepend_contrib_command(rules, target, command):
    # Run after unpacking the verified sources and before configure.
    if command in rules:
        return rules
    rules, count = re.subn(rf"(?m)^\.{target}:[^\n]*\n",
                           lambda match: match[0] + "\t" + command + "\n", rules, count=1)
    if not count:
        raise SystemExit(f"Cannot locate the .{target} build target")
    return rules


def fix_contrib_recipes(vlc):
    # GSM 1.0.13 calls memcpy without a visible declaration. Supply the
    # header to its C compiler only, keeping Clang's diagnostics enabled.
    gsm = vlc / "contrib/src/gsm/rules.mak"
    rules = gsm.read_text()
    flags = 'CFLAGS="$(CFLAGS) -include string.h"'
    if flags not in rules:
        rules, count = re.subn(
            r"(?m)^(\t[^\n]*\$\((?:HOSTVARS|HOSTVARS_PIC)\))([ \t]+(?:make|\$\(MAKE\))(?=[ \t]|$))",
            lambda match: match[1] + " " + flags + match[2], rules, count=1)
        if not count:
            raise SystemExit(f"Cannot locate the GSM build command in {gsm}")
        gsm.write_text(rules)

    # libebml's configure command clears the SDK and architecture flags
    # inherited from HOSTVARS. Keep those flags for the C preprocessor probe.
    ebml = vlc / "contrib/src/ebml/rules.mak"
    rules = ebml.read_text()
    if 'CPPFLAGS=""' in rules:
        ebml.write_text(rules.replace('CPPFLAGS=""', 'CPPFLAGS="$(CPPFLAGS)"'))

    # Live555 writes CXX directly into config.macosx and compiles with
    # CFLAGS. Carry over the C++ library selection used by the other contribs.
    live = vlc / "contrib/src/live555/rules.mak"
    rules = live.read_text()
    compiler = 's%c++%$(CXX) $(filter -stdlib=%,$(CXXFLAGS))%'
    if compiler not in rules:
        if 's%c++%$(CXX)%' not in rules:
            raise SystemExit(f"Cannot locate the Live555 compiler substitution in {live}")
        live.write_text(rules.replace('s%c++%$(CXX)%', compiler))

    # Native build utilities need the Mac SDK even while the libraries
    # themselves are cross-compiled for armv7.
    host_cc = "env -u SDKROOT -u IPHONEOS_DEPLOYMENT_TARGET cc"

    # FreeType's configure probes the native compiler via CC_BUILD.
    freetype = vlc / "contrib/src/freetype2/rules.mak"
    rules = freetype.read_text()
    build_cc = f'CC_BUILD="{host_cc}"'
    if build_cc not in rules:
        if "GNUMAKE=" not in rules:
            raise SystemExit(f"Cannot locate the FreeType configure command in {freetype}")
        freetype.write_text(rules.replace("GNUMAKE=", build_cc + " GNUMAKE=", 1))

    # Both libraries compile host tools during install (mkheader and yat2m).
    build_cc = f'CC_FOR_BUILD="{host_cc}"'
    for package in ("gpg-error", "gcrypt"):
        recipe = vlc / "contrib/src" / package / "rules.mak"
        rules = recipe.read_text()
        if build_cc in rules:
            continue
        rules, count = re.subn(r"(\$\(MAKE\)|\bmake)[ \t]+install\b",
                               lambda match: match[0] + " " + build_cc, rules)
        if not count:
            raise SystemExit(f"Cannot locate the {package} install command in {recipe}")
        recipe.write_text(rules)

    # libvpx 1.4 uses the unversioned Darwin target for iOS. Its Darwin
    # toolchain selects Clang via xcrun, without a GNU cross-compiler prefix.
    vpx = vlc / "contrib/src/vpx/rules.mak"
    rules = vpx.read_text()
    rules, count = re.subn(r"--target=[\w.$()-]+", "--target=armv7-darwin-gcc", rules)
    if not count:
        raise SystemExit(f"Cannot locate the libvpx target in {vpx}")
    rules = re.sub(r'\bCROSS=[\w.$()-]+', 'CROSS=', rules)
    rules = rules.replace('LDFLAGS="$(VPX_LDFLAGS)"', 'LDFLAGS="$(LDFLAGS)"')
    # The armv7 iOS target enables NEON at build time. libvpx 1.4 has
    # no runtime CPU detection implementation for this platform.
    rules = rules.replace("--enable-runtime-cpu-detect", "--disable-runtime-cpu-detect")
    # Translate legacy ARM mnemonics to unified syntax for Apple's assembler.
    # Make passes $$ through to Perl for the byte or halfword load suffix.
    arm_syntax = (r"""perl -pi -e 's/\bldrne([bh])\b/ldr\L$${1}ne/ig; """
                  r"""s/\bqaddsubx\b/qasx/ig; s/\bqsubaddx\b/qsax/ig' """
                  "libvpx/vp8/common/arm/armv6/*.asm")
    vpx.write_text(prepend_contrib_command(rules, "vpx", arm_syntax))

    # CMake's set() joins unquoted arguments with semicolons. Write each
    # flag string as one argument, including the C++ standard library flag.
    main = vlc / "contrib/src/main.mak"
    rules = main.read_text()
    rules, count = re.subn(
        r"""set\(CMAKE_(C|CXX|LD)_FLAGS [^\n]*?\)(?=["'])""",
        r"set(CMAKE_\1_FLAGS [=[$(\1FLAGS)]=])", rules)
    if not count:
        raise SystemExit(f"Cannot locate the CMake toolchain flags in {main}")
    main.write_text(rules)

    # TagLib 1.11 explicitly requests CMP0022 OLD, removed in CMake 4.
    taglib = vlc / "contrib/src/taglib/rules.mak"
    policy = r'''sed -i.bak -E 's/(CMP0022[[:space:]]+)OLD/\1NEW/' "$</CMakeLists.txt"'''
    taglib.write_text(prepend_contrib_command(taglib.read_text(), "taglib", policy))


def install_host_libtool(vlc):
    tools = vlc / "extras/tools"
    prefix = Path(subprocess.check_output(["brew", "--prefix", "libtool"], text=True).strip())
    bin_dir = tools / "build/bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    for name in ("libtool", "libtoolize"):
        source = prefix / "bin" / ("g" + name)
        if not source.is_file() or not os.access(source, os.X_OK):
            raise SystemExit(f"Missing Homebrew executable: {source}")
        link = bin_dir / name
        if link.is_symlink() and link.readlink() == source:
            continue
        link.unlink(missing_ok=True)
        link.symlink_to(source)

    macros = tools / "build/share/aclocal"
    macros.mkdir(parents=True, exist_ok=True)
    for macro in (prefix / "share/aclocal").glob("*.m4"):
        shutil.copy2(macro, macros / macro.name)

    # A stamp alone is insufficient: Make can still fetch and unpack libtool
    # or rebuild it when .automake becomes newer than the stamp.
    rules = tools / "tools.mak"
    original = rules.read_text()
    replacement = (
        ".libtool:\n"
        "\ttest -x build/bin/libtool && test -x build/bin/libtoolize\n"
        "\ttouch $@\n"
    )
    patched, count = re.subn(r"(?m)^\.libtool[ \t]*:[^\n]*\n(?:\t[^\n]*\n)*", replacement, original)
    if count != 1:
        raise SystemExit(f"Expected one .libtool target in {rules}, found {count}")
    if patched != original:
        rules.write_text(patched)
    (tools / ".libtool").touch()


def fix_static_assert(vlc):
    # The iOS 8.4 assert.h lacks static_assert, but Clang supports the
    # _Static_assert keyword. VLC's expression fallback fails at file scope.
    header = vlc / "include/vlc_fixups.h"
    source = header.read_text()
    fallback = "# define _Static_assert(x, s) ((void) sizeof (struct { unsigned:-!(x); }))"
    guarded = "# if !defined(__clang__)\n" + fallback + "\n# endif"
    if guarded in source:
        return
    if fallback not in source:
        raise SystemExit(f"Cannot locate the static assertion fallback in {header}")
    header.write_text(source.replace(fallback, guarded))


def disable_dolt(vlc):
    # Dolt treats --tag=OBJC as a command. Let Automake use the project's
    # Libtool, which already passed the Objective-C compiler check.
    configure = vlc / "configure.ac"
    source = configure.read_text()
    patched = re.sub(r"(?m)^([ \t]*)DOLT\b", r"\1dnl DOLT", source)
    if patched != source:
        configure.write_text(patched)


def prepare_vlc(kit):
    # Run the wrapper with -n so its legacy branch reset and patch queue
    # cannot replace the mirror checkout with an older VLC snapshot.
    vlc = kit / "vlc"
    if not vlc.exists():
        subprocess.run(["git", "clone", "--depth", "1", "--branch", VLC_BRANCH, VLC_URL, "vlc"],
                       cwd=kit, check=True)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=vlc, text=True).strip()
    origin = subprocess.check_output(["git", "remote", "get-url", "origin"], cwd=vlc, text=True).strip()
    if origin != VLC_URL:
        raise SystemExit(f"{vlc} has a different origin. Move it aside to clone {VLC_URL}.")
    branch = subprocess.check_output(["git", "rev-parse", "refs/remotes/origin/" + VLC_BRANCH],
                                     cwd=vlc, text=True).strip()
    if head != branch:
        raise SystemExit(f"{vlc} must be checked out at origin/{VLC_BRANCH}")
    print(f"Building VLC 2.2 from {VLC_URL} ({VLC_BRANCH} at {head})", flush=True)
    disable_dolt(vlc)
    fix_static_assert(vlc)
    use_contrib_mirror(vlc)
    fix_contrib_recipes(vlc)
    install_host_libtool(vlc)
    ios = vlc / "extras/package/ios/build.sh"
    if not ios.is_file():
        raise SystemExit(f"Missing VLC iOS build script: {ios}")
    ios.write_text(adapt_ios_script(ios.read_text()))


def adapt_script(kit, sdk):
    script = (kit / "buildMobileVLCKit.sh").read_text()
    script = re.sub(r"(?m)^([ \t]*)git clone[^\n]*\bvlc(?:-2\.2)?\.git[^\n]*$",
                    rf"\1git clone --depth 1 --branch {VLC_BRANCH} {VLC_URL} vlc", script)
    script = re.sub(r"(?m)^([ \t]*TESTEDHASH=).*$", rf'\1"{VLC_BRANCH}"', script)
    script = re.sub(r"(?m)^([ \t]*)git branch --set-upstream-to=.*$", r"\1:", script)
    if "git.videolan.org/" in script or "code.videolan.org/videolan/vlc.git" in script:
        raise SystemExit("Unexpected VLC checkout command in buildMobileVLCKit.sh")
    script = script.replace("git://github.com/", "https://github.com/")
    script = re.sub(r"^([ \t]*SDKROOT=).*$", lambda match: match[1] + '"' + str(sdk) + '"', script, flags=re.M)
    script = re.sub(r"^([ \t]*SDK_MIN=).*$", r"\g<1>6.1", script, flags=re.M)
    script = re.sub(r"^([ \t]*(?:ARCHS|ARCHITECTURES|architectures|archs)=).*armv7.*$",
                    r"\g<1>armv7", script, flags=re.M)
    script = re.sub(r"for arch in armv7[ \t]+[^;\n]+", "for arch in armv7", script)
    script = configure_vlc(script)
    script = script.replace("git://code.videolan.org/", "https://code.videolan.org/")
    script = re.sub(r"(?m)^([ \t]*)(?:buildxcodeproj|xcodebuild)[ \t]+(?:[^\n]*\\\n)*[^\n]*",
                    r"\1:", script)

    script = script.replace("-fembed-bitcode", "")
    if re.search(r"(?m)^\s*xcodebuild\b", script):
        raise SystemExit("Unexpected VLCKit build script. Check the pinned revision.")
    # Older wrappers chain device builds with &&. A failed armv7 build can
    # otherwise be ignored by set -e and followed by a success message.
    script = re.sub(r"(?m)^([ \t]*\./build\.sh[ \t]+-a[ \t]+armv7\b[^\n&]*)(?:[ \t]*&&[^\n]*)?$",
                    r"\1 || exit $?", script)
    # The upstream wrapper can change directories before entering the iOS build.
    lines = script.splitlines(keepends=True)
    lines.insert(1 if script.startswith("#!") else 0,
                 'VLC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/vlc"\n')
    # Historical VLCKit uses spushd, a helper that calls pushd "$1".
    script, count = re.subn(
        r"""(?m)^([ \t]*)(spushd|pushd|cd)[ \t]+['"]?(?:\./)?vlc/extras/package/ios/?['"]?""",
        r'\1pwd\n\1ls -la\n\1\2 "$VLC_DIR/extras/package/ios"', "".join(lines))
    if not count:
        candidates = [line for line in lines if "extras/package/ios" in line]
        raise SystemExit(f"Cannot locate the iOS directory change in buildMobileVLCKit.sh: {candidates}")
    # Plugin collection also visits the checkout using VLCKit's original layout.
    script = re.sub(r'(?m)^([ \t]*(?:spushd|pushd|cd)[ \t]+)MobileVLCKit/ImportedSources/vlc(?=/|[ \t]|$)',
                    r'\1"$VLC_DIR"', script)
    path = kit / "build-armv7.sh"
    path.write_text(fail_fast(script))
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
    # The checkout is temporary. Keep all link inputs in the cached library directory.
    binaries = lib / "vlc"
    binaries.mkdir(exist_ok=True)
    flags = []
    for archive in all_libraries:
        subprocess.run(["lipo", archive, "-verify_arch", "armv7"], check=True)
        target = binaries / archive.name
        shutil.copy2(archive, target)
        flags.append('"' + str(target.relative_to(lib.parent.parent)) + '"')
    (lib / "vlc-link.flags").write_text("\n".join(flags) + "\n")


def check_armv7_link(sdk, env):
    # Catch SDK, compiler and linker failures before the long contrib build.
    with tempfile.TemporaryDirectory() as directory:
        binary = Path(directory) / "conftest"
        print(f"Checking armv7 pthread headers and linking with {sdk}", flush=True)
        subprocess.run(["xcrun", "clang", "-arch", "armv7", "-isysroot", str(sdk),
                        *IOS_LINK_FLAGS.split(), "-x", "c", "-", "-o", str(binary)],
                       input="#include <pthread.h>\n"
                             "pthread_once_t once = PTHREAD_ONCE_INIT;\n"
                             "int main(void) { return 0; }\n",
                       text=True, env=env, check=True)
        subprocess.run(["lipo", binary, "-verify_arch", "armv7"], check=True)


def report_configure_failures(vlc):
    for log in sorted((vlc / "contrib/iPhoneOS-armv7").rglob("config.log")):
        text = log.read_text(errors="replace")
        failure = re.search(r'C(?:\+\+)? (?:compiler cannot create executables|preprocessor .* fails sanity check)', text)
        if not failure:
            continue
        probe = max(text.rfind("checking whether the ", 0, failure.start()),
                    text.rfind("checking how to run the ", 0, failure.start()))
        lines = text[max(probe, 0):failure.end()].splitlines()
        print(f"Compiler check in {log}:", flush=True)
        print("\n".join(lines[-40:]), flush=True)


def main():
    kit, sdk, lib = map(Path, sys.argv[1:])
    env = os.environ.copy()
    env.update(CMAKE_POLICY_VERSION_MINIMUM="3.5",
               VLC6_HOST_PATH=env["PATH"], VLC6_MAKE_BIN=str(Path(shutil.which("make")).parent),
               SDKROOT=str(sdk), IPHONEOS_DEPLOYMENT_TARGET="6.1", ARCHS="armv7",
               CFLAGS="-Wno-error=implicit-function-declaration -Wno-error=incompatible-pointer-types")
    check_armv7_link(sdk, env)
    prepare_vlc(kit)
    script = adapt_script(kit, sdk)
    # VLCKit forwards -v to the iOS script, which otherwise hides bootstrap
    # and configure output in /dev/null.
    arguments = ["bash", "-e", script, "-n", "-v", "-k", sdk.stem.removeprefix("iPhoneOS")]
    if re.search(r"\ba\)\s*", script.read_text()):
        arguments.extend(["-a", "armv7"])
    # Keep diagnostics in the same stream as build output for GitHub Actions.
    try:
        subprocess.run(arguments, cwd=kit, env=env, stderr=subprocess.STDOUT, check=True)
    except subprocess.CalledProcessError:
        report_configure_failures(kit / "vlc")
        raise
    collect(kit, lib)


if __name__ == "__main__":
    main()
