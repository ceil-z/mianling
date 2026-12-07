# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
from bpy.props import (BoolProperty)
from bpy.types import Scene


def register():

    Scene.mianling_weights_restorable = BoolProperty(
        default=False,
    )
    Scene.mianling_expressions_restorable = BoolProperty(
        default=False,
    )
    Scene.mianling_corrective_sk_restorable = BoolProperty(
        default=False,
    )


def unregister():
    # Remove only the RNA names installed by this module.
    if hasattr(Scene, "mianling_corrective_sk_restorable"):
        delattr(Scene, "mianling_corrective_sk_restorable")
    if hasattr(Scene, "mianling_expressions_restorable"):
        delattr(Scene, "mianling_expressions_restorable")
    if hasattr(Scene, "mianling_weights_restorable"):
        delattr(Scene, "mianling_weights_restorable")
