# -*- coding: utf-8 -*-
"""
权重净化器的测试项目：故意造出四种权重病。

A_Clean      干净绑定，对照组 —— 左块只认 bone_L，右块只认 bone_R
B_Polluted   远距污染 —— 左块每个顶点都掺了 bone_R 的 0.6 权重
             一旋 bone_R，左边的块就被带着飞（这就是要修的病）
C_Mixed      两种杂症 —— 部分顶点零权重、部分顶点权重和只有 0.5

跑法： blender.exe -b --python make_test_scene.py
"""
import math
import os

import bpy
import bmesh

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "test_project.blend")


def new_box(name, size, loc, arm, weights):
    """weights: {bone_name: weight}，直接写成顶点组"""
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co.x *= size[0]
        v.co.y *= size[1]
        v.co.z *= size[2]
    bm.to_mesh(me)
    bm.free()
    me.update()

    ob = bpy.data.objects.new(name, me)
    bpy.context.collection.objects.link(ob)
    ob.location = loc

    for bone_name, w in weights.items():
        if w <= 0:
            continue
        vg = ob.vertex_groups.new(name=bone_name)
        vg.add(list(range(len(me.vertices))), w, "REPLACE")

    mod = ob.modifiers.new("Armature", "ARMATURE")
    mod.object = arm
    ob.parent = arm
    return ob


def build():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.name = "WS_Test"
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0

    # ---- 骨架：左右两根互不相干的竖直骨头 ----
    arm_data = bpy.data.armatures.new("rig")
    arm = bpy.data.objects.new("rig", arm_data)
    bpy.context.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    arm.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones

    b_l = eb.new("bone_L")
    b_l.head = (-1.0, 0.0, 0.0)
    b_l.tail = (-1.0, 0.0, 1.0)
    b_r = eb.new("bone_R")
    b_r.head = (1.0, 0.0, 0.0)
    b_r.tail = (1.0, 0.0, 1.0)

    bpy.ops.object.mode_set(mode="OBJECT")
    arm.show_in_front = True

    # ---- A 对照：干净 ----
    new_box("A_Clean", (0.6, 0.6, 1.0), (-1.0, 0.0, 0.5), arm, {"bone_L": 1.0})
    new_box("A_Clean_R", (0.6, 0.6, 1.0), (1.0, 0.0, 0.5), arm, {"bone_R": 1.0})

    # ---- B 污染：左块掺了远处 bone_R 的 0.6 ----
    new_box("B_Polluted", (0.6, 0.6, 1.0), (-1.0, 0.0, 0.5), arm,
            {"bone_L": 0.4, "bone_R": 0.6})
    new_box("B_Polluted_R", (0.6, 0.6, 1.0), (1.0, 0.0, 0.5), arm,
            {"bone_R": 1.0})

    # ---- C 杂症：左块 0.5 权重和（会塌），右块零权重（不动） ----
    ob_c = new_box("C_Mixed", (0.6, 0.6, 1.0), (-1.0, 0.0, 0.5), arm,
                   {"bone_L": 0.5})
    # 前 4 个顶点清空 -> 零权重
    for g in ob_c.vertex_groups:
        g.remove([0, 1, 2, 3])

    ob_ur = new_box("C_Unrigged", (0.6, 0.6, 1.0), (1.0, 0.0, 0.5), arm, {})

    # 默认选中 B，方便直接点检测
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    bpy.data.objects["B_Polluted"].select_set(True)
    bpy.context.view_layer.objects.active = bpy.data.objects["B_Polluted"]

    # ---- 相机 ----
    cam_data = bpy.data.cameras.new("Camera")
    cam = bpy.data.objects.new("Camera", cam_data)
    bpy.context.collection.objects.link(cam)
    cam.location = (0.0, -6.5, 2.6)
    cam.rotation_euler = (math.radians(72), 0.0, 0.0)
    scene.camera = cam

    light_data = bpy.data.lights.new("Key", type="SUN")
    light_data.energy = 3.5
    light = bpy.data.objects.new("Key", light_data)
    bpy.context.collection.objects.link(light)
    light.rotation_euler = (math.radians(55), math.radians(10), math.radians(30))

    return scene


def main():
    build()
    bpy.ops.wm.save_as_mainfile(filepath=OUT)
    print("[SCENE] saved ->", OUT)
    for ob in bpy.data.objects:
        if ob.type == "MESH":
            ws = {}
            for v in ob.data.vertices:
                for g in v.groups:
                    if g.weight > 0:
                        ws[ob.vertex_groups[g.group].name] = ws.get(
                            ob.vertex_groups[g.group].name, 0) + 1
            print(f"[SCENE]   {ob.name}: {len(ob.data.vertices)} verts, groups={ws}")


if __name__ == "__main__":
    main()
