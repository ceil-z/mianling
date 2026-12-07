# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
'''
Copyright (C) 2020 Fynn Braren
fynn.braren@posteo.de

Created by Fynn Braren

    This program is free software: you can redistribute it and/or modify
    it under the terms of the GNU General Public License as published by
    the Free Software Foundation, either version 3 of the License, or
    (at your option) any later version.

    This program is distributed in the hope that it will be useful,
    but WITHOUT ANY WARRANTY; without even the implied warranty of
    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
    GNU General Public License for more details.

    You should have received a copy of the GNU General Public License
    along with this program.  If not, see <http://www.gnu.org/licenses/>.
'''

"""Embedded GPL face-animation engine; registration owned by the parent addon."""
import bpy
from . import auto_load

ADDON_PACKAGE = __package__.rsplit(".", 1)[0]
VERSION = 2
_registered = False


def is_registered():
    return _registered


def register():
    global _registered
    if _registered:
        return
    if hasattr(bpy.types.Scene, "mianling_face_objects"):
        raise RuntimeError("检测到重复的面灵 3.1 引擎接口；请禁用重复版本并重启 Blender。")
    auto_load.init()
    auto_load.register()
    _registered = True


def unregister():
    global _registered
    if not _registered:
        return
    _registered = False
    auto_load.unregister()
