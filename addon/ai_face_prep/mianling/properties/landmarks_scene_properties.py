# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
from bpy.props import BoolProperty, IntProperty
from bpy.types import Scene, Object

def register():

    Scene.mianling_asymmetric = BoolProperty(
        name='Symmetry or no symmetry',
        description='Enable this if the Character Geometry is not symmetrical in X Axis. \
Use the manual Mirror tools instead of the Mirror modifier',
        default=False,
    )


def unregister():
    # Remove only the RNA names installed by this module.
    if hasattr(Scene, "mianling_asymmetric"):
        delattr(Scene, "mianling_asymmetric")
