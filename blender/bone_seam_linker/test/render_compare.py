# -*- coding: utf-8 -*-
"""
渲染"连接前 / 连接后 / 关掉"三张对比图，并横向拼成一张。

跑法： blender.exe -b --factory-startup test_project.blend --python render_compare.py
"""
import importlib.util
import os
import sys

import bpy
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADDON = os.path.join(ROOT, "bone_seam_linker.py")
SHOT = os.path.join(ROOT, "test", "shots")
os.makedirs(SHOT, exist_ok=True)

RES = (760, 980)


def load_addon():
    spec = importlib.util.spec_from_file_location("bsl_addon", ADDON)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["bsl_addon"] = mod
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
    sh.studio_light = "Default"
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
    r.stamp_font_size = 26
    r.stamp_foreground = (1.0, 1.0, 1.0, 1.0)
    r.stamp_background = (0.0, 0.0, 0.0, 0.55)


def aim_camera(scene):
    """推到左肘特写：上臂 / 前臂 / 躯干右侧边同框"""
    from mathutils import Vector

    cam = scene.camera
    cam.data.lens = 65
    target = Vector((0.40, -0.05, 0.82))
    cam.location = Vector((1.45, -1.55, 1.30))
    cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
    cam.data.dof.use_dof = False


def render_to(scene, name, note=""):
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
    # 横向细白线分隔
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


def main():
    mod = load_addon()
    scene = bpy.context.scene
    setup_render(scene)
    aim_camera(scene)

    arm = bpy.data.objects["rig"]
    arm.data.pose_position = "POSE"
    bpy.context.view_layer.update()

    p1 = render_to(scene, "01_unlinked.png", "1 / NOT LINKED   gap 84.6 mm")

    bpy.ops.bsl.detect()
    bpy.ops.bsl.link()
    bpy.context.view_layer.update()
    p2 = render_to(scene, "02_linked.png", "2 / LINKED       gap 0.000 mm")

    scene.bsl_enabled = False
    bpy.context.view_layer.update()
    p3 = render_to(scene, "03_toggled_off.png", "3 / TOGGLED OFF  gap 84.6 mm")

    combine([p1, p2, p3], os.path.join(SHOT, "compare.png"))


if __name__ == "__main__":
    main()
