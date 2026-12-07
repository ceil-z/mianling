"""Executed by Blender (not external Python) in a temporary profile."""
import os,sys,platform,runpy,json
import bpy,numpy,addon_utils
expected=os.environ["MIANLING_EXPECT_BLENDER"]
expected_platform=os.environ["MIANLING_EXPECT_PLATFORM"]
actual=".".join(map(str,bpy.app.version[:3]))
os_name={"Windows":"windows","Darwin":"macos","Linux":"linux"}[platform.system()]
arch={"AMD64":"x64","amd64":"x64","x86_64":"x64",
      "ARM64":"arm64","arm64":"arm64","aarch64":"arm64"}[platform.machine()]
print("MIANLING_RUNTIME",json.dumps({
    "blender":actual,"python":sys.version,"numpy":numpy.__version__,
    "platform":os_name+"-"+arch
}),flush=True)
assert actual==expected,(actual,expected)
assert os_name+"-"+arch==expected_platform,(os_name,arch,expected_platform)
runpy.run_path(os.environ["MIANLING_SMOKE_SCRIPT"],run_name="__main__")
