"""Build the universal, resource-free GitHub release reproducibly. Python 3.11+."""
import argparse
import ast
import hashlib
import re
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "addon" / "ai_face_prep"
TOP_FILES = {"__init__.py", "preferences.py", "blender_manifest.toml", "LICENSE",
             "NOTICE.md", "README.md", "README_2.2.1.md", "CHANGELOG.md",
             "TEST_REPORT.md", "ASSET_INVENTORY.csv"}
CODE_DIRS = {"core", "mianling", "operators", "ui"}
EXCLUDED = {"tests", "__pycache__"}

def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def collect():
    manifest = tomllib.loads((SRC / "blender_manifest.toml").read_text(encoding="utf-8"))
    version = manifest["version"]
    if (manifest["id"] != "ai_face_prep" or manifest["type"] != "add-on"
            or not re.fullmatch(r"\d+\.\d+\.\d+", version)):
        raise ValueError("Unexpected extension identity/version")
    if manifest.get("platforms") or manifest.get("wheels"):
        raise ValueError("This release is intended to be one universal package")
    if (SRC / "mianling" / "resources").exists():
        raise ValueError("Unreviewed private resources in source tree; refuse to package")
    items = []
    for p in sorted(SRC.rglob("*")):
        if p.is_symlink():
            raise ValueError(f"Symlinks not accepted: {p}")
        if not p.is_file():
            continue
        rel = p.relative_to(SRC)
        if any(part in EXCLUDED for part in rel.parts) or p.suffix == ".pyc":
            continue
        name = rel.as_posix()
        if name not in TOP_FILES and not (rel.parts[0] in CODE_DIRS and p.suffix == ".py"):
            raise ValueError(f"Unexpected release file: {name}")
        if p.suffix == ".py":
            ast.parse(p.read_text(encoding="utf-8"), filename=name, feature_version=(3,11))
        items.append((name,p))
    names={n for n,_ in items}
    if len({n.casefold() for n in names})!=len(names):
        raise ValueError("Case-insensitive file-name collision")
    reserved={"CON","PRN","AUX","NUL",*(f"COM{i}" for i in range(1,10)),*(f"LPT{i}" for i in range(1,10))}
    for n in names:
        for component in Path(n).parts:
            if re.search(r'[<>:"|?*]',component) or component.endswith((" ", ".")):
                raise ValueError(f"Windows-incompatible path: {n}")
            if component.split(".")[0].upper() in reserved:
                raise ValueError(f"Windows-reserved path: {n}")
    if not TOP_FILES.issubset(names):
        raise ValueError(f"Missing files: {TOP_FILES-names}")
    init = ast.parse((SRC/"__init__.py").read_text(encoding="utf-8"))
    info = next(ast.literal_eval(n.value) for n in init.body
                if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=="bl_info" for t in n.targets))
    if tuple(map(int,version.split("."))) != tuple(info["version"]):
        raise ValueError("Manifest and bl_info version mismatch")
    return version, items

def build(out_dir, tag=None):
    version,items=collect()
    if tag and tag != "v"+version:
        raise ValueError(f"Tag {tag!r} must be v{version}")
    out_dir.mkdir(parents=True,exist_ok=True)
    archive=out_dir/f"ai_face_prep-{version}.zip"
    with zipfile.ZipFile(archive,"w",zipfile.ZIP_DEFLATED,compresslevel=9) as z:
        for name,p in items:
            info=zipfile.ZipInfo(name,date_time=(2020,1,1,0,0,0))
            info.compress_type=zipfile.ZIP_DEFLATED
            info.create_system=3
            info.external_attr=0o100644 << 16
            z.writestr(info,p.read_bytes(),compress_type=zipfile.ZIP_DEFLATED,compresslevel=9)
    with zipfile.ZipFile(archive) as z:
        if z.testzip() is not None or set(z.namelist()) != {n for n,_ in items}:
            raise RuntimeError("ZIP integrity failure")
    digest=sha256(archive)
    (out_dir/"SHA256SUMS.txt").write_text(f"{digest}  {archive.name}\n",encoding="utf-8",newline="\n")
    print(archive, len(items), "files", digest)
    return archive

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,default=ROOT/"dist")
    parser.add_argument("--tag",default=None)
    args=parser.parse_args()
    build(args.out.resolve(),args.tag)
