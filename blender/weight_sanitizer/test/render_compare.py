# -*- coding: utf-8 -*-
"""
渲染"静止 / 污染摆姿势 / 修复后摆姿势"三张对比图并横向拼接。

跑法： blender.exe -b --factory-startup test_project.blend --python render_compare.py
"""
import importlib.util
import math
import os
import sys

import bpy
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADDON = os.path.join(ROOT, "weight_sanitizer.py")
SHOT = os.path.join(ROOT, "test", "shots")
os.makedirs(SHOT, exist_ok=True)

RES = (720, 820)


def load_addon():
    spec = importlib.util.spec_from_file_location("ws_addon", ADDON)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ws_addon"] = mod
    spec.loader.exec_module(mod)
    mod.register()
    return mod


def setup_render(scene):
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_x, scene.render.resolution_y = RES
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.film_transparent = False
    sh = scene.display.shading
    sh.light = "STUDIO"
    sh.color_type = "OBJECT"
    sh.show_cavity = True
    sh.cavity_type = "BOTH"
    sh.show_object_outline = True
    sh.object_outline_color = (0.05, 0.05, 0.06)
    sh.show_shadows = True
    sh.background_type = "VIEWPORT"
    sh.background_color = (0.16, 0.17, 0.19)
    scene.display.render_aa = "8"
    scene.view_settings.view_transform = "Standard"

    r = scene.render
    r.use_stamp = True
    for attr in ("use_stamp_date", "use_stamp_time", "use_stamp_render_time",
                 "use_stamp_frame", "use_stamp_scene", "use_stamp_camera",
                 "use_stamp_filename", "use_stamp_hostname", "use_stamp_memory",
                 "use_stamp_lens", "use_stamp_marker", "use_stamp_sequencer_strip",
                 "use_stamp_frame_range"):
        if hasattr(r, attr):
            setattr(r, attr, False)
    r.use_stamp_note = True
    r.stamp_font_size = 24
    r.stamp_foreground = (1.0, 1.0, 1.0, 1.0)
    r.stamp_background = (0.0, 0.0, 0.0, 0.55)


def aim_camera(scene):
    from mathutils import Vector

    cam = scene.camera
    cam.data.lens = 50
    target = Vector((0.0, 0.0, 0.55))
    cam.location = Vector((0.0, -6.2, 2.1))
    cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()


def set_pose(deg):
    b = bpy.data.objects["rig"].pose.bones["bone_R"]
    b.rotation_mode = "XYZ"
    b.rotation_euler = (math.radians(deg), 0.0, 0.0)
    bpy.context.view_layer.update()


def render_to(scene, name, note):
    path = os.path.join(SHOT, name)
    scene.render.stamp_note_text = note
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    print("[RENDER]", name, "|", note)
    return path


def load_pixels(path):
    img = bpy.data.images.load(path)
    w, h = img.size
    buf = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(buf)
    arr = buf.reshape(h, w, 4).copy()
    bpy.data.images.remove(img)
    return arr


def combine(paths, out_path):
    tiles = [load_pixels(p) for p in paths]
    h = min(t.shape[0] for t in tiles)
    tiles = [t[:h, :, :] for t in tiles]
    w = sum(t.shape[1] for t in tiles)
    canvas = np.zeros((h, w, 4), dtype=np.float32)
    x = 0
    for t in tiles:
        canvas[:, x:x + t.shape[1], :] = t
        x += t.shape[1]
    for i in range(1, len(tiles)):
        xb = sum(t.shape[1] for t in tiles[:i])
        canvas[:, xb:xb + 3, :3] = 0.86
        canvas[:, xb:xb + 3, 3] = 1.0
    out = bpy.data.images.new("combo", w, h, alpha=True)
    out.pixels.foreach_set(canvas.ravel())
    out.filepath_raw = out_path
    out.file_format = "PNG"
    out.save()
    print("[RENDER] combined ->", out_path)


def activate(name):
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    ob = bpy.data.objects[name]
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    return ob


def main():
    mod = load_addon()
    scene = bpy.context.scene
    setup_render(scene)
    aim_camera(scene)

    ob = bpy.data.objects["B_Polluted"]
    ob.color = (0.32, 0.55, 0.88, 1.0)
    bpy.data.objects["B_Polluted_R"].color = (0.42, 0.66, 0.40, 1.0)
    for n in ("A_Clean", "A_Clean_R", "C_Mixed", "C_Unrigged"):
        o = bpy.data.objects.get(n)
        if o:
            o.hide_render = True

    set_pose(0)
    p1 = render_to(scene, "01_rest.png", "1 / REST POSE")

    set_pose(50)
    p2 = render_to(scene, "02_polluted.png", "2 / POLLUTED + bone_R 50deg")

    activate("B_Polluted")
    bpy.ops.ws.detect()
    bpy.ops.ws.rebuild_rigid()
    set_pose(50)
    p3 = render_to(scene, "03_fixed.png", "3 / REBUILT + bone_R 50deg")

    combine([p1, p2, p3], os.path.join(SHOT, "compare.png"))


if __name__ == "__main__":
    main()
