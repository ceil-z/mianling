# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.


from bpy.props import BoolProperty
from bpy.types import Scene


def register():

    Scene.mianling_shapes_generated = BoolProperty(
        name='Generated Shape Keys',
        default=False,
    )


def unregister():
    # Remove only the RNA names installed by this module.
    if hasattr(Scene, "mianling_shapes_generated"):
        delattr(Scene, "mianling_shapes_generated")
