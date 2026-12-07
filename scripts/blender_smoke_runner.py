"""Download one official Blender release and validate/install/test the same ZIP.

Run from CI or an isolated developer environment, not inside Blender.
No user Blender preferences are touched. Downloads official Blender binaries
only for the test runner; no Blender binary is included in the plugin.
"""
import argparse
import hashlib
import os
import platform
import re
import shutil
import subprocess
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEST = ROOT / "addon" / "ai_face_prep" / "tests" / "blender_smoke.py"
WRAPPER = ROOT / "scripts" / "blender_runtime_info.py"
SUFFIX = {
    "windows-x64": "windows-x64.zip",
    "windows-arm64": "windows-arm64.zip",
    "macos-x64": "macos-x64.dmg",
    "macos-arm64": "macos-arm64.dmg",
    "linux-x64": "linux-x64.tar.xz",
}

def fetch(url, dest):
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=180) as src, dest.open("wb") as out:
                shutil.copyfileobj(src,out,length=1024*1024)
            return
        except (OSError, TimeoutError):
            dest.unlink(missing_ok=True)
            if attempt==2:raise
            time.sleep(3*(attempt+1))

def checksum_for(text, filename):
    for line in text.splitlines():
        fields=line.strip().split(maxsplit=1)
        if len(fields)==2 and re.fullmatch(r"[a-fA-F0-9]{64}",fields[0]):
            if fields[1].lstrip("* ").strip()==filename:
                return fields[0].lower()
    raise ValueError(f"No official SHA-256 for {filename}")

def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()

def host_platform():
    os_name={"Windows":"windows","Darwin":"macos","Linux":"linux"}[platform.system()]
    arch={"AMD64":"x64","amd64":"x64","x86_64":"x64",
          "ARM64":"arm64","arm64":"arm64","aarch64":"arm64"}[platform.machine()]
    return f"{os_name}-{arch}"

def verify_plugin_zip(zip_path):
    sums=zip_path.parent/"SHA256SUMS.txt"
    if sums.is_file():
        want=checksum_for(sums.read_text(encoding="utf-8"),zip_path.name)
        if sha256(zip_path)!=want:
            raise ValueError("Extension ZIP checksum does not match")
    with zipfile.ZipFile(zip_path) as z:
        if z.testzip() is not None or "blender_manifest.toml" not in z.namelist():
            raise ValueError("Invalid extension ZIP")

def run_blender(exe, package, userdir, version, expected_platform):
    env=os.environ.copy()
    # Prevent inherited BLENDER_USER_* variables from touching the real user profile.
    for key in list(env):
        if key.startswith("BLENDER_USER_"):
            env.pop(key)
    env.update({
        "BLENDER_USER_RESOURCES":str(userdir),
        "BLENDER_USER_CONFIG":str(userdir/"config"),
        "BLENDER_USER_SCRIPTS":str(userdir/"scripts"),
        "BLENDER_USER_EXTENSIONS":str(userdir/"extensions"),
        "PYTHONNOUSERSITE":"1",
        "MIANLING_EXPECT_BLENDER":version,
        "MIANLING_EXPECT_PLATFORM":expected_platform,
        "MIANLING_SMOKE_SCRIPT":str(TEST),
    })
    for key in ("PYTHONPATH","PYTHONHOME"):
        env.pop(key,None)
    userdir.mkdir(parents=True,exist_ok=True)
    def cmd(*args):
        print("+",exe,*args,flush=True)
        subprocess.run([str(exe),*map(str,args)],env=env,check=True,timeout=600)
    cmd("--version")
    cmd("--command","extension","validate",package)
    # Seed isolated default preferences. Blender 4.2+ creates user_default
    # as the default local repository; refuse to install elsewhere.
    init=("import bpy; "
          "assert any(r.module == 'user_default' for r in bpy.context.preferences.extensions.repos), "
          "'Missing default local extension repository'; bpy.ops.wm.save_userpref()")
    cmd("--background","--factory-startup","--python-exit-code","1","--python-expr",init)
    cmd("--command","extension","install-file","-r","user_default","-e",package)
    # Do not use --factory-startup after installation; it would ignore the saved preferences.
    cmd("--background","--python-exit-code","1","--python",WRAPPER)

def official_run(version, target, package):
    if not re.fullmatch(r"\d+\.\d+\.\d+",version):
        raise ValueError("Use exact Blender version, e.g. 4.5.17")
    if host_platform()!=target:
        raise RuntimeError(f"Expected native {target}; got {host_platform()}")
    if target=="macos-x64" and int(version.split(".")[0])>=5:
        raise ValueError("No official Intel Mac build of Blender 5.x")
    if target=="windows-arm64" and tuple(map(int,version.split(".")))<(4,5,0):
        raise ValueError("This matrix uses Windows ARM builds from Blender 4.5")
    minor=".".join(version.split(".")[:2])
    base=f"https://download.blender.org/release/Blender{minor}/"
    filename=f"blender-{version}-{SUFFIX[target]}"
    with tempfile.TemporaryDirectory(prefix="ml_ci_", ignore_cleanup_errors=True) as tmp:
        tmp=Path(tmp); archive=tmp/filename; checksum=tmp/"official.sha256"
        fetch(base+f"blender-{version}.sha256",checksum)
        want=checksum_for(checksum.read_text(encoding="utf-8"),filename)
        fetch(base+filename,archive)
        if sha256(archive)!=want:
            raise ValueError("Official Blender binary SHA-256 mismatch")
        print("Official download checksum verified",filename,flush=True)
        extracted=tmp/"blender"
        extracted.mkdir()
        if target.startswith("macos"):
            mount=tmp/"mount"
            mount.mkdir()
            subprocess.run(["hdiutil","attach",str(archive),"-readonly","-nobrowse",
                            "-mountpoint",str(mount)],check=True,timeout=180)
            try:
                apps=list(mount.glob("*.app"))
                if len(apps)!=1:
                    raise RuntimeError("Expected one Blender application in the DMG")
                # Run the signed app from the read-only DMG; user profile is isolated.
                exe=apps[0]/"Contents"/"MacOS"/"Blender"
                if not exe.exists():exe=apps[0]/"Contents"/"MacOS"/"blender"
                run_blender(exe,package,tmp/"profile",version,target)
            finally:
                # Blender can keep the read-only DMG busy briefly after exit;
                # retry the detach, force it as a last resort, and never let
                # cleanup turn a passed smoke test into a failed CI job.
                for attempt in range(4):
                    if subprocess.run(["hdiutil","detach",str(mount)],
                                      capture_output=True,timeout=180).returncode==0:
                        break
                    time.sleep(2*(attempt+1))
                else:
                    subprocess.run(["hdiutil","detach",str(mount),"-force"],
                                   capture_output=True,timeout=180)
        elif target.startswith("windows"):
            with zipfile.ZipFile(archive) as z:
                z.extractall(extracted)
            exes=list(extracted.rglob("blender.exe"))
            if len(exes)!=1:
                raise RuntimeError("Expected exactly one blender.exe")
            run_blender(exes[0],package,tmp/"profile",version,target)
        else:
            # Official archive has been checked against its SHA-256 manifest.
            subprocess.run(["tar","-xJf",str(archive),"-C",str(extracted)],check=True,timeout=300)
            exes=[p for p in extracted.glob("*/blender") if p.is_file()]
            if len(exes)!=1:
                raise RuntimeError("Expected exactly one Linux Blender executable")
            run_blender(exes[0],package,tmp/"profile",version,target)

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version",required=True)
    parser.add_argument("--platform",choices=sorted(SUFFIX),required=True)
    parser.add_argument("--package",type=Path,required=True)
    parser.add_argument("--blender",type=Path,help="Use an already installed native Blender instead")
    args=parser.parse_args()
    package=args.package.resolve()
    if package.is_dir():
        archives=sorted(package.glob("ai_face_prep-*.zip"))
        if len(archives)!=1:
            raise RuntimeError("Expected one universal extension ZIP")
        package=archives[0]
    verify_plugin_zip(package)
    if args.blender:
        with tempfile.TemporaryDirectory(prefix="ml_ci_") as tmp:
            run_blender(args.blender.resolve(),package,Path(tmp)/"profile",args.version,args.platform)
    else:
        official_run(args.version,args.platform,package)
