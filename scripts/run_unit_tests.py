"""Run standalone regression tests in the source tree (requires NumPy)."""
from pathlib import Path
import subprocess,sys
root=Path(__file__).resolve().parents[1]
tests=root/"addon"/"ai_face_prep"/"tests"
files=sorted(tests.glob("test_*.py"))
assert files
for p in files:
    print(f"\n=== {p.name} ===",flush=True)
    subprocess.run([sys.executable,str(p)],check=True,cwd=root)
