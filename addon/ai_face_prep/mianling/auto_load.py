# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
# by JacquesLucke / Animation Nodes
import bpy
import typing
import inspect
import pkgutil
import importlib
from pathlib import Path

__all__ = (
    "init",
    "register",
    "unregister",
)

blender_version = bpy.app.version

modules = None
ordered_classes = None


def init():
    global modules
    global ordered_classes

    modules = get_all_submodules(Path(__file__).parent)
    ordered_classes = get_ordered_classes_to_register(modules)


_registered_classes = []
_registered_hooks = []
_cleanup_only = []


def register():
    if _registered_classes or _registered_hooks:
        raise RuntimeError("面灵引擎注册状态不为空")
    try:
        for cls in ordered_classes:
            bpy.utils.register_class(cls)
            _registered_classes.append(cls)

        candidates = [mod for mod in modules if mod.__name__ != __name__]
        candidates.sort(key=lambda mod: (".properties." not in mod.__name__, mod.__name__))
        for mod in candidates:
            if hasattr(mod, "register"):
                # Record before invocation so partially installed hooks can be rolled back.
                _registered_hooks.append(mod)
                mod.register()
            elif hasattr(mod, "unregister"):
                _cleanup_only.append(mod)
    except Exception:
        try:
            unregister()
        except Exception:
            import traceback
            traceback.print_exc()
        raise


def unregister():
    errors = []
    # Runtime callbacks/draw handles/socket receiver must stop while RNA exists.
    runtime = [mod for mod in _registered_hooks if ".properties." not in mod.__name__]
    properties = [mod for mod in _registered_hooks if ".properties." in mod.__name__]
    for mod in list(reversed(runtime)) + list(reversed(_cleanup_only)) + list(reversed(properties)):
        fn = getattr(mod, "unregister", None)
        if fn is not None:
            try:
                fn()
            except Exception as exc:
                errors.append((mod.__name__, str(exc)))
    _registered_hooks.clear()
    _cleanup_only.clear()
    for cls in reversed(_registered_classes):
        try:
            bpy.utils.unregister_class(cls)
        except Exception as exc:
            errors.append((cls.__name__, str(exc)))
    _registered_classes.clear()
    if errors:
        raise RuntimeError("面灵卸载存在残留，请重启 Blender：" + repr(errors))


# Import modules
#################################################

def get_all_submodules(directory):
    return list(iter_submodules(directory, __package__))


def iter_submodules(path, package_name):
    for name in sorted(iter_submodule_names(path)):
        yield importlib.import_module("." + name, package_name)


def iter_submodule_names(path, root=""):
    for _, module_name, is_package in pkgutil.iter_modules([str(path)]):
        if is_package:
            sub_path = path / module_name
            sub_root = root + module_name + "."
            yield from iter_submodule_names(sub_path, sub_root)
        else:
            yield root + module_name


# Find classes to register
#################################################

def get_ordered_classes_to_register(modules):
    return toposort(get_register_deps_dict(modules))


def get_register_deps_dict(modules):
    my_classes = set(iter_my_classes(modules))
    my_classes_by_idname = {cls.bl_idname: cls for cls in my_classes if hasattr(cls, "bl_idname")}

    deps_dict = {}
    for cls in my_classes:
        deps_dict[cls] = set(iter_my_register_deps(cls, my_classes, my_classes_by_idname))
    return deps_dict


def iter_my_register_deps(cls, my_classes, my_classes_by_idname):
    yield from iter_my_deps_from_parent_id(cls, my_classes_by_idname)
    yield from iter_my_deps_from_annotations(cls, my_classes)
    yield from iter_my_deps_from_mianling_predecessor(cls, my_classes)


def iter_my_deps_from_annotations(cls, my_classes):
    for value in typing.get_type_hints(cls, {}, {}).values():
        dependency = get_dependency_from_annotation(value)
        if dependency is not None:
            if dependency in my_classes:
                yield dependency


def get_dependency_from_annotation(value):
    if blender_version >= (2, 93):
        if isinstance(value, bpy.props._PropertyDeferred):
            return value.keywords.get("type")
    else:
        if isinstance(value, tuple) and len(value) == 2:
            if value[0] in (bpy.props.PointerProperty, bpy.props.CollectionProperty):
                return value[1]["type"]
    return None


def iter_my_deps_from_mianling_predecessor(cls, my_classes_by_idname):
    if bpy.types.Panel in cls.__bases__:
        if getattr(cls, "mianling_predecessor", None):
            for other_cls in my_classes_by_idname:
                if other_cls.__name__ == cls.mianling_predecessor:
                    yield other_cls


def iter_my_deps_from_parent_id(cls, my_classes_by_idname):
    if bpy.types.Panel in cls.__bases__:
        parent_idname = getattr(cls, "bl_parent_id", None)
        if parent_idname is not None:
            parent_cls = my_classes_by_idname.get(parent_idname)
            if parent_cls is not None:
                yield parent_cls


def iter_my_classes(modules):
    base_types = get_register_base_types()
    for cls in get_classes_in_modules(modules):
        if any(base in base_types for base in cls.__bases__):
            if not getattr(cls, "is_registered", False):
                yield cls


def get_classes_in_modules(modules):
    classes = set()
    for module in modules:
        for cls in iter_classes_in_module(module):
            classes.add(cls)
    return classes


def iter_classes_in_module(module):
    for value in module.__dict__.values():
        if inspect.isclass(value):
            yield value


def get_register_base_types():
    return set(getattr(bpy.types, name) for name in [
        "Panel", "Operator", "PropertyGroup",
        "AddonPreferences", "Header", "Menu",
        "Node", "NodeSocket", "NodeTree",
        "UIList", "RenderEngine",
        "Gizmo", "GizmoGroup",
    ])


# Find order to register to solve dependencies
#################################################

def toposort(deps_dict):
    sorted_list = []
    sorted_values = set()
    while len(deps_dict) > 0:
        unsorted = []
        for value, deps in deps_dict.items():
            if len(deps) == 0:
                sorted_list.append(value)
                sorted_values.add(value)
            else:
                unsorted.append(value)
        if len(unsorted) == len(deps_dict):
            raise RuntimeError("面灵 RNA 注册依赖存在循环：" + ", ".join(cls.__name__ for cls in unsorted))
        deps_dict = {value: deps_dict[value] - sorted_values for value in unsorted}
    return sorted_list
