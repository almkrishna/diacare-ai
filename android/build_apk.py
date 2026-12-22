"""Build the DiaCare AI Android app: dist/DiaCare_AI.apk.

Run it with  scripts\\build_apk.bat  (or  python android/build_apk.py).

No Android Studio and no Gradle are needed. The app is plain Java on the Android framework, so it
is built with the tools every Android build uses underneath:

    aapt2      compiles the resources and the manifest
    javac      compiles the Java sources against android.jar
    d8         turns the .class files into classes.dex
    zipalign   aligns the package
    apksigner  signs it

Those come from a JDK and two Android SDK packages (build-tools and one platform). If they are not
on this computer, the script offers to download them into android/.tools (about 320 MB, nothing
is installed system-wide). Tools already installed are used instead: JAVA_HOME, javac on PATH,
ANDROID_HOME, ANDROID_SDK_ROOT or the Android Studio SDK folder.

The Android SDK packages are published by Google under the Android Software Development Kit
License Agreement (https://developer.android.com/studio/terms). Downloading them means accepting it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

ANDROID = Path(__file__).resolve().parent
ROOT = ANDROID.parent
TOOLS = ANDROID / ".tools"
BUILD = ANDROID / "build"
OUT = ROOT / "dist" / "DiaCare_AI.apk"
KEYSTORE = ANDROID / "debug.keystore"

MIN_SDK = 26          # Android 8.0
TARGET_SDK = 34       # Android 14
GOOGLE_REPO = "https://dl.google.com/android/repository"
JDK_ASSETS = "https://api.adoptium.net/v3/assets/latest/17/hotspot?os=windows&architecture=x64&image_type=jdk"
LICENCE_NOTE = ("The Android build tools are published by Google under the Android Software Development Kit\n"
                "  License Agreement: https://developer.android.com/studio/terms\n"
                "  The Java kit is Eclipse Temurin (open source, GPL v2 with Classpath Exception).")


def exe(name: str) -> str:
    return name + (".exe" if os.name == "nt" else "")


def say(text: str = "") -> None:
    print(text, flush=True)


def stop(message: str) -> None:
    say()
    say("  [X] " + message)
    sys.exit(1)


# ------------------------------------------------------------------ finding the tools
def find_jdk() -> Path | None:
    homes = []
    if os.environ.get("JAVA_HOME"):
        homes.append(Path(os.environ["JAVA_HOME"]))
    homes += sorted(TOOLS.glob("jdk*"), reverse=True)
    on_path = shutil.which("javac")
    if on_path:
        homes.append(Path(on_path).resolve().parent.parent)
    for home in homes:
        if all((home / "bin" / exe(tool)).exists() for tool in ("java", "javac", "keytool")):
            return home
    return None


def version_key(name: str) -> tuple:
    return tuple(int(part) for part in re.findall(r"\d+", name)) or (0,)


def find_sdk() -> tuple[Path, Path] | None:
    """Return (build-tools folder, android.jar) from the first SDK that has both."""
    roots = [os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT"), str(TOOLS / "sdk")]
    if os.environ.get("LOCALAPPDATA"):
        roots.append(os.path.join(os.environ["LOCALAPPDATA"], "Android", "Sdk"))
    for root in filter(None, roots):
        root = Path(root)
        tools = [d for d in (root / "build-tools").glob("*")
                 if (d / exe("aapt2")).exists() and (d / exe("zipalign")).exists()
                 and (d / "lib" / "d8.jar").exists() and (d / "lib" / "apksigner.jar").exists()
                 and "rc" not in d.name and version_key(d.name) >= (30,)]
        jars = [d / "android.jar" for d in (root / "platforms").glob("android-*")
                if (d / "android.jar").exists() and d.name[8:].isdigit() and int(d.name[8:]) >= TARGET_SDK]
        if tools and jars:
            return max(tools, key=lambda d: version_key(d.name)), min(jars, key=lambda j: int(j.parent.name[8:]))
    return None


# ------------------------------------------------------------------ downloading the tools
def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "python-build-script"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def download(url: str, target: Path, digest: str | None, algorithm: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    hasher = hashlib.new(algorithm)
    request = urllib.request.Request(url, headers={"User-Agent": "python-build-script"})
    with urllib.request.urlopen(request, timeout=120) as response, open(target, "wb") as out:
        total = int(response.headers.get("Content-Length") or 0)
        done, shown = 0, -1
        while True:
            block = response.read(1024 * 256)
            if not block:
                break
            out.write(block)
            hasher.update(block)
            done += len(block)
            tenth = done * 10 // total if total else 0
            if tenth != shown:
                shown = tenth
                say(f"      {done // (1024 * 1024)} of {total // (1024 * 1024)} MB")
    if digest and hasher.hexdigest().lower() != digest.lower():
        target.unlink(missing_ok=True)
        stop(f"The download of {target.name} is damaged (checksum mismatch). Try again.")


def unpack(archive: Path, target: Path) -> None:
    """Extract a zip whose content sits in one top-level folder, so that ``target`` holds that content."""
    staging = target.parent / (target.name + ".unpacking")
    shutil.rmtree(staging, ignore_errors=True)
    shutil.rmtree(target, ignore_errors=True)
    with zipfile.ZipFile(archive) as z:
        z.extractall(staging)
    inner = [p for p in staging.iterdir()]
    source = inner[0] if len(inner) == 1 and inner[0].is_dir() else staging
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), str(target))
    shutil.rmtree(staging, ignore_errors=True)
    archive.unlink(missing_ok=True)


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def sdk_archives() -> dict:
    """Read Google's package list: {package path: (url, sha1)} for Windows archives."""
    xml = None
    for number in (3, 4, 2, 1):
        try:
            xml = fetch(f"{GOOGLE_REPO}/repository2-{number}.xml")
            break
        except urllib.error.URLError:
            continue
    if xml is None:
        stop("Google's Android package list could not be downloaded. Check the internet connection.")
    found = {}
    for package in ET.fromstring(xml).iter():
        if local(package.tag) != "remotePackage":
            continue
        for archive in package.iter():
            if local(archive.tag) != "archive":
                continue
            fields = {local(e.tag): (e.text or "").strip() for e in archive.iter()}
            if fields.get("host-os", "windows") == "windows" and fields.get("url"):
                found[package.get("path")] = (f"{GOOGLE_REPO}/{fields['url']}", fields.get("checksum"))
    return found


def get_tools(need_jdk: bool, need_sdk: bool) -> None:
    if need_jdk:
        say("  Downloading a Java development kit (Eclipse Temurin 17, about 190 MB) ...")
        asset = json.loads(fetch(JDK_ASSETS))[0]["binary"]["package"]
        archive = TOOLS / asset["name"]
        download(asset["link"], archive, asset.get("checksum"), "sha256")
        say("      unpacking ...")
        unpack(archive, TOOLS / "jdk-17")
    if need_sdk:
        archives = sdk_archives()
        wanted = {}
        for prefix, exact, folder in (("build-tools;", f"build-tools;{TARGET_SDK}.0.0", "build-tools"),
                                      ("platforms;android-", f"platforms;android-{TARGET_SDK}", "platforms")):
            names = [n for n in archives if n.startswith(prefix) and "rc" not in n.lower()
                     and re.fullmatch(r"[\d.]+", n[len(prefix):]) and version_key(n[len(prefix):]) >= (TARGET_SDK,)]
            if not names:
                stop(f"Google's package list has no {prefix.rstrip(';-')} for Android {TARGET_SDK} or newer.")
            name = exact if exact in names else min(names, key=lambda n: version_key(n[len(prefix):]))
            leaf = name.split(";")[1]
            wanted[name] = TOOLS / "sdk" / folder / leaf
        for name, target in wanted.items():
            url, sha1 = archives[name]
            say(f"  Downloading the Android package {name} ...")
            archive = TOOLS / url.rsplit("/", 1)[-1]
            download(url, archive, sha1, "sha1")
            say("      unpacking ...")
            unpack(archive, target)


# ------------------------------------------------------------------ building
def run(label: str, command: list, quiet_ok: bool = True) -> str:
    say(f"  {label} ...")
    result = subprocess.run([str(c) for c in command], capture_output=True, text=True, encoding="utf-8", errors="replace")
    output = (result.stdout or "") + (result.stderr or "")
    if result.returncode != 0:
        say(output.strip())
        stop(f"'{label}' failed. The message above says why.")
    return output


def app_version() -> tuple[str, int]:
    text = (ROOT / "diacare" / "config.py").read_text(encoding="utf-8")
    name = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', text).group(1)
    parts = [int(p) for p in re.findall(r"\d+", name)][:3] + [0, 0, 0]
    return name, parts[0] * 10000 + parts[1] * 100 + parts[2]


def build(jdk: Path, build_tools: Path, android_jar: Path) -> None:
    java, javac, keytool = (jdk / "bin" / exe(t) for t in ("java", "javac", "keytool"))
    aapt2, zipalign = build_tools / exe("aapt2"), build_tools / exe("zipalign")
    d8_jar, signer_jar = build_tools / "lib" / "d8.jar", build_tools / "lib" / "apksigner.jar"
    version_name, version_code = app_version()

    shutil.rmtree(BUILD, ignore_errors=True)
    gen, classes, dex = BUILD / "gen", BUILD / "classes", BUILD / "dex"
    for folder in (gen, classes, dex, OUT.parent):
        folder.mkdir(parents=True, exist_ok=True)

    run("Compiling the resources", [aapt2, "compile", "--dir", ANDROID / "res", "-o", BUILD / "res.zip"])
    run("Linking the manifest and resources", [
        aapt2, "link", "-o", BUILD / "base.apk", "-I", android_jar, "--manifest", ANDROID / "AndroidManifest.xml",
        "--java", gen, "--min-sdk-version", MIN_SDK, "--target-sdk-version", TARGET_SDK,
        "--version-code", version_code, "--version-name", version_name, BUILD / "res.zip"])

    sources = sorted((ANDROID / "src").rglob("*.java")) + sorted(gen.rglob("*.java"))
    # android.jar only declares the lambda support classes; the build tools ship the stubs javac needs.
    boot = [android_jar] + [p for p in [build_tools / "core-lambda-stubs.jar"] if p.exists()]
    run("Compiling the Java sources", [javac, "-encoding", "UTF-8", "-source", "8", "-target", "8", "-Xlint:-options",
                                       "-bootclasspath", os.pathsep.join(str(p) for p in boot), "-d", classes, *sources])
    class_files = sorted(classes.rglob("*.class"))
    run("Converting to Android bytecode", [java, "-cp", d8_jar, "com.android.tools.r8.D8", "--release",
                                           "--min-api", MIN_SDK, "--lib", android_jar, "--output", dex, *class_files])

    with zipfile.ZipFile(BUILD / "base.apk", "a", zipfile.ZIP_DEFLATED) as apk:
        apk.write(dex / "classes.dex", "classes.dex")
    run("Aligning the package", [zipalign, "-f", "-p", "4", BUILD / "base.apk", BUILD / "aligned.apk"])

    if not KEYSTORE.exists():
        run("Creating the debug signing key", [
            keytool, "-genkeypair", "-keystore", KEYSTORE, "-storepass", "android", "-keypass", "android",
            "-alias", "androiddebugkey", "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
            "-dname", "CN=Android Debug,O=Android,C=US"])
    OUT.unlink(missing_ok=True)
    run("Signing", [java, "-jar", signer_jar, "sign", "--ks", KEYSTORE, "--ks-pass", "pass:android",
                    "--key-pass", "pass:android", "--ks-key-alias", "androiddebugkey", "--out", OUT, BUILD / "aligned.apk"])
    (OUT.parent / (OUT.name + ".idsig")).unlink(missing_ok=True)

    verified = run("Checking the signature", [java, "-jar", signer_jar, "verify", "--verbose", OUT])
    badge = run("Reading the package back", [aapt2, "dump", "badging", OUT])
    shutil.rmtree(BUILD, ignore_errors=True)

    package = re.search(r"package: name='([^']+)' versionCode='(\d+)' versionName='([^']+)'", badge)
    schemes = ", ".join(m for m in re.findall(r"Verified using (v\d(?:\.\d)?) scheme[^:]*: true", verified))
    say()
    say(f"  Built {OUT}")
    say(f"    {OUT.stat().st_size // 1024} KB, package {package.group(1)}, version {package.group(3)} ({package.group(2)})")
    say(f"    Android {MIN_SDK_NAME} or newer; signed with the debug key ({schemes or 'verified'})")


MIN_SDK_NAME = {26: "8.0"}.get(MIN_SDK, f"API {MIN_SDK}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build dist/DiaCare_AI.apk")
    parser.add_argument("--accept-licence", action="store_true",
                        help="download missing build tools without asking (accepts Google's Android SDK licence)")
    args = parser.parse_args()

    say()
    say("  DiaCare AI - building the Android app")
    say()
    jdk, sdk = find_jdk(), find_sdk()
    if jdk is None or sdk is None:
        missing = [name for name, found in (("a Java development kit", jdk), ("the Android build tools", sdk)) if found is None]
        say(f"  Not on this computer yet: {' and '.join(missing)}.")
        say(f"  They can be downloaded into {TOOLS} (about 320 MB together).")
        say("  Nothing is installed system-wide; delete that folder to remove them again.")
        say()
        say("  " + LICENCE_NOTE)
        say()
        if not args.accept_licence:
            try:
                answer = input("  Download them and accept those terms? [y/N] ").strip().lower()
            except EOFError:
                answer = ""
            if answer not in ("y", "yes"):
                stop("Nothing was downloaded. The existing dist\\DiaCare_AI.apk, if any, is unchanged.")
        try:
            get_tools(jdk is None, sdk is None)
        except (urllib.error.URLError, OSError) as exc:
            stop(f"The download failed ({exc}). Check the internet connection and try again.")
        jdk, sdk = find_jdk(), find_sdk()
        if jdk is None or sdk is None:
            stop("The build tools were downloaded but could not be found afterwards. Delete android\\.tools and try again.")
        say()
    say(f"  Java kit:       {jdk}")
    say(f"  Android tools:  {sdk[0]}")
    say(f"  Android API:    {sdk[1]}")
    say()
    build(jdk, *sdk)


if __name__ == "__main__":
    main()
