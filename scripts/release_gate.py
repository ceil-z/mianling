"""Require recorded review before creating a GitHub draft release."""
import json, subprocess,tomllib,sys
from pathlib import Path
root=Path(__file__).resolve().parents[1]
review=json.loads((root/"RELEASE_REVIEW.json").read_text(encoding="utf-8"))
version=tomllib.loads((root/"addon/ai_face_prep/blender_manifest.toml").read_text(encoding="utf-8"))["version"]
if (review.get("public_distribution_review")!="approved"
        or review.get("version")!=version
        or not str(review.get("reviewed_by","")).strip()
        or not str(review.get("reviewed_on","")).strip()):
    sys.exit("Publication blocked: complete and record provenance/GPL review first.")
tracked=subprocess.check_output(["git","ls-files","-z"],cwd=root).decode("utf-8").split("\0")
prohibited=[p for p in tracked if p and (
    "LOCAL_ONLY_DO_NOT_UPLOAD/" in p or "mianling/resources/" in p or
    Path(p).suffix.lower() in {".blend",".blend1",".face",".glb",".fbx",".zip"} or
    Path(p).name.startswith(".env"))]
if prohibited:
    sys.exit("Publication blocked: prohibited tracked files: "+repr(prohibited))
print("Recorded review and tracked-file gate passed. Human publication approval remains required.")
