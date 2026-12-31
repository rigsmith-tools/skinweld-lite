# SPDX-License-Identifier: GPL-3.0-or-later
"""The picture in the pop-up: before and after, made with the full version."""

import os

import bpy
import bpy.utils.previews
import numpy as np

_kept = {}


def load():
    """Two square halves. Blender's own preview of a picture is 256 points wide, this keeps all of them."""
    if _kept or bpy.app.background:
        return
    im = bpy.data.images.load(os.path.join(os.path.dirname(os.path.abspath(__file__)), "full.jpg"))
    w, h = im.size
    a = np.empty(w * h * 4, "f")
    im.pixels.foreach_get(a)
    bpy.data.images.remove(im)
    a, p = a.reshape(h, w, 4), bpy.utils.previews.new()
    for k, name in enumerate(("before", "after")):
        one = p.new(name)
        one.image_size = (w // 2, h)
        one.image_pixels_float.foreach_set(a[:, k * w // 2:(k + 1) * w // 2].ravel())
    _kept["both"] = p


def draw(lay):
    """In a pop-up 560 wide: both halves side by side and the line below."""
    if not _kept:
        return
    row = lay.row(align=True)
    for name in ("before", "after"):
        row.template_icon(icon_value=_kept["both"][name].icon_id, scale=13.5)
    row = lay.row()
    row.alignment = "CENTER"
    row.label(text="Made with the full version")


def forget():
    for p in _kept.values():
        bpy.utils.previews.remove(p)
    _kept.clear()
