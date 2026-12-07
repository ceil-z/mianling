# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.


from bpy.types import Scene
from bpy.props import FloatProperty

# --------------- CLASSES --------------------
# | - Property Groups (Collection-/PointerProperty)
# ----------------------------------------------


# --------------- FUNCTIONS --------------------
# | - Update/Getter/Setter
# ----------------------------------------------

def update_shape_key_slider_min(self, context):
    '''Set the minimum range always below max range'''
    min = self.mianling_shape_key_slider_min
    max = self.mianling_shape_key_slider_max
    if min >= max:
        self.mianling_shape_key_slider_min = max - .001


def update_shape_key_slider_max(self, context):
    '''Set the maximum range always above minimum range'''
    min = self.mianling_shape_key_slider_min
    max = self.mianling_shape_key_slider_max
    if max <= min:
        self.mianling_shape_key_slider_max = min + .001

# --------------- REGISTER/UNREGISTER --------------------
# |
# --------------------------------------------------------


def register():

    Scene.mianling_shape_key_slider_min = FloatProperty(
        name='Range Min',
        description='所有形状键的滑块最小值。',
        default=0,
        min=-10,
        max=10,
        precision=3,
        update=update_shape_key_slider_min,
    )

    Scene.mianling_shape_key_slider_max = FloatProperty(
        name='Max',
        description='所有形状键的滑块最大值。',
        default=1,
        min=-10,
        max=10,
        precision=3,
        update=update_shape_key_slider_max,
    )


def unregister():
    # Remove only the RNA names installed by this module.
    if hasattr(Scene, "mianling_shape_key_slider_max"):
        delattr(Scene, "mianling_shape_key_slider_max")
    if hasattr(Scene, "mianling_shape_key_slider_min"):
        delattr(Scene, "mianling_shape_key_slider_min")
