# -*- coding: utf-8 -*-
"""
重现证据截图（不接管鼠标、不抢前台）。
跑法：
    blender.exe --factory-startup --window-geometry 60 60 1680 980 \
        test_project.blend --python screenshot_demo.py
产物：test/shots/01_panel_overview.png 02_pole_16x.png 03_cube_corner.png
"""
import importlib.util
import os
import sys

import bpy
from mathutils import Vector

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADDON = os.path.join(ROOT, "vertex_overlap_inspector.py")
SHOT_DIR = os.path.join(ROOT, "test", "shots")
os.makedirs(SHOT_DIR, exist_ok=True)

mod = None


def log(*a):
    print("[SHOT]", *a)


def view3d_area():
    return next((a for a in bpy.context.screen.areas if a.type == "VIEW_3D"), None)


def shot(name):
    path = os.path.join(SHOT_DIR, name)
    try:
        bpy.ops.screen.screenshot(filepath=path)
        log("saved", name)
    except Exception as exc:
        log("failed", name, exc)


def stage_setup():
    global mod
    spec = importlib.util.spec_from_file_location("voi_addon", ADDON)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["voi_addon"] = mod
    spec.loader.exec_module(mod)
    mod.register()

    scene = bpy.context.scene
    for ob in bpy.context.view_layer.objects:
        ob.select_set(ob.type == "MESH")
    bpy.context.view_layer.objects.active = bpy.data.objects.get("A_SplitSphere")

    scene.voi_scope = "SELECTED"
    scene.voi_eps = 0.0
    scene.voi_cross_object = False
    scene.voi_show_overlay = True
    scene.voi_show_labels = True
    bpy.ops.voi.scan()
    log("scan:", scene.voi_stats)

    palette = {
        "A_SplitSphere": (0.22, 0.45, 0.85, 1.0),
        "B_CubeDup": (0.30, 0.72, 0.42, 1.0),
        "C_NearDup": (0.85, 0.55, 0.20, 1.0),
        "D_Clean": (0.52, 0.52, 0.58, 1.0),
        "E_CrossA": (0.72, 0.35, 0.72, 1.0),
        "E_CrossB": (0.72, 0.35, 0.72, 1.0),
    }
    for name, col in palette.items():
        ob = bpy.data.objects.get(name)
        if ob:
            ob.color = col

    area = view3d_area()
    space = area.spaces.active
    space.show_region_ui = True
    sh = space.shading
    sh.type = "SOLID"
    sh.color_type = "OBJECT"
    sh.show_cavity = True
    sh.cavity_type = "BOTH"
    space.overlay.show_floor = False
    space.overlay.show_axis_x = False
    space.overlay.show_axis_y = False
    space.overlay.show_text = False
    space.overlay.show_cursor = False

    rv3d = space.region_3d
    rv3d.view_rotation = Vector((0.9, -1.4, 0.55)).normalized().to_track_quat("Z", "Y")
    rv3d.view_location = Vector((2.0, 2.0, 0.0))
    rv3d.view_distance = 9.0
    rv3d.view_perspective = "PERSP"

    bpy.app.timers.register(stage_shot_overview, first_interval=1.6)
    return None


def stage_shot_overview():
    shot("01_panel_overview.png")
    bpy.app.timers.register(stage_zoom_pole, first_interval=0.8)
    return None


def stage_zoom_pole():
    ents = mod._entries()
    idx = next((i for i, e in enumerate(ents) if e["count"] >= 16), 0)
    bpy.context.scene.voi_active_index = idx
    try:
        bpy.ops.voi.focus(index=idx)
    except Exception as exc:
        log("focus failed:", exc)
    area = view3d_area()
    rv3d = area.spaces.active.region_3d
    rv3d.view_location = Vector(ents[idx]["location"])
    rv3d.view_distance = 2.6
    bpy.app.timers.register(stage_shot_pole, first_interval=1.0)
    return None


def stage_shot_pole():
    shot("02_pole_16x.png")
    bpy.app.timers.register(stage_zoom_cube, first_interval=0.8)
    return None


def stage_zoom_cube():
    ents = mod._entries()
    idx = next((i for i, e in enumerate(ents)
                if abs(e["location"][0] - 3.0) < 0.01 and e["count"] == 4), 0)
    bpy.context.scene.voi_active_index = idx
    try:
        bpy.ops.voi.focus(index=idx)
    except Exception:
        pass
    area = view3d_area()
    rv3d = area.spaces.active.region_3d
    rv3d.view_location = Vector(ents[idx]["location"])
    rv3d.view_distance = 2.4
    bpy.app.timers.register(stage_shot_cube, first_interval=1.0)
    return None


def stage_shot_cube():
    shot("03_cube_corner.png")
    bpy.app.timers.register(stage_quit, first_interval=0.8)
    return None


def stage_quit():
    log("done")
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(stage_setup, first_interval=1.5)
