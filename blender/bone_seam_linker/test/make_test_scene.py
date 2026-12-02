# -*- coding: utf-8 -*-
"""
生成骨骼接缝连接的测试项目。

复现真实问题：低模角色由一堆独立方块拼成，每块 100% 刚性绑到一根骨骼，
静止时严丝合缝，一摆姿势就各走各的 —— 肘部裂开、头飞出去、腿和胯分家。

几何（Z 向上，单位米）：
    躯干  0.50 x 0.30 x 1.00   中心 (0, 0, 0.5)       -> spine
    头    0.40 x 0.25 x 0.35   中心 (0, 0, 1.175)     -> head      底面 z=1.00 贴躯干顶
    上臂L 0.30 x 0.20 x 0.20   中心 (0.40, 0, 0.9)    -> upperarm.L x∈[0.25,0.55]
    前臂L 0.30 x 0.18 x 0.18   中心 (0.70, 0, 0.9)    -> forearm.L  x∈[0.55,0.85]
    上臂R / 前臂R 关于 x=0 镜像
    大腿L 0.18 x 0.20 x 0.60   中心 (0.12, 0, -0.3)   -> thigh.L   顶面 z=0 贴躯干底
    小腿L 0.16 x 0.18 x 0.60   中心 (0.12, 0, -0.9)   -> shin.L

跑法： blender.exe -b --python make_test_scene.py
"""
import math
import os

import bpy
import bmesh

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "test_project.blend")


def new_block(name, size, loc, bone, arm):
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

    vg = ob.vertex_groups.new(name=bone)
    vg.add(list(range(len(me.vertices))), 1.0, "REPLACE")

    mod = ob.modifiers.new("Armature", "ARMATURE")
    mod.object = arm
    ob.parent = arm
    return ob


def build():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.name = "BSL_Test"
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0

    # ---- 骨架 ----
    arm_data = bpy.data.armatures.new("rig")
    arm = bpy.data.objects.new("rig", arm_data)
    bpy.context.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    arm.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones

    def bone(name, head, tail, parent=None, connect=False):
        b = eb.new(name)
        b.head = head
        b.tail = tail
        if parent:
            b.parent = eb[parent]
            b.use_connect = connect
        return b

    bone("root", (0, 0, 0), (0, 0, 0.2))
    bone("spine", (0, 0, 0), (0, 0, 1.0), "root")
    bone("head", (0, 0, 1.0), (0, 0, 1.35), "spine", True)
    bone("upperarm.L", (0.25, 0, 0.9), (0.55, 0, 0.9), "spine")
    bone("forearm.L", (0.55, 0, 0.9), (0.85, 0, 0.9), "upperarm.L", True)
    bone("upperarm.R", (-0.25, 0, 0.9), (-0.55, 0, 0.9), "spine")
    bone("forearm.R", (-0.55, 0, 0.9), (-0.85, 0, 0.9), "upperarm.R", True)
    bone("thigh.L", (0.12, 0, 0.0), (0.12, 0, -0.6), "root")
    bone("shin.L", (0.12, 0, -0.6), (0.12, 0, -1.2), "thigh.L", True)

    bpy.ops.object.mode_set(mode="OBJECT")
    arm.show_in_front = True
    arm.data.display_type = "OCTAHEDRAL"

    # ---- 身体块 ----
    blocks = [
        ("torso", (0.50, 0.30, 1.00), (0, 0, 0.5), "spine"),
        ("head_block", (0.40, 0.25, 0.35), (0, 0, 1.175), "head"),
        ("upperarm_L", (0.30, 0.20, 0.20), (0.40, 0, 0.9), "upperarm.L"),
        ("forearm_L", (0.30, 0.18, 0.18), (0.70, 0, 0.9), "forearm.L"),
        ("upperarm_R", (0.30, 0.20, 0.20), (-0.40, 0, 0.9), "upperarm.R"),
        ("forearm_R", (0.30, 0.18, 0.18), (-0.70, 0, 0.9), "forearm.R"),
        ("thigh_L", (0.18, 0.20, 0.60), (0.12, 0, -0.3), "thigh.L"),
        ("shin_L", (0.16, 0.18, 0.60), (0.12, 0, -0.9), "shin.L"),
    ]
    palette = {
        "torso": (0.30, 0.52, 0.85, 1.0),
        "head_block": (0.85, 0.72, 0.45, 1.0),
        "upperarm_L": (0.35, 0.78, 0.50, 1.0),
        "forearm_L": (0.30, 0.68, 0.42, 1.0),
        "upperarm_R": (0.72, 0.45, 0.80, 1.0),
        "forearm_R": (0.62, 0.38, 0.72, 1.0),
        "thigh_L": (0.85, 0.45, 0.35, 1.0),
        "shin_L": (0.72, 0.36, 0.28, 1.0),
    }
    for name, size, loc, bone_name in blocks:
        ob = new_block(name, size, loc, bone_name, arm)
        ob.color = palette.get(name, (0.6, 0.6, 0.6, 1.0))

    # ---- 默认姿势：摆一个"散架"的姿势，一眼就能看出问题 ----
    pb = arm.pose.bones
    for bn, eul in (
        ("upperarm.L", (math.radians(-55), 0, 0)),
        ("forearm.L", (math.radians(-70), 0, 0)),
        ("upperarm.R", (math.radians(30), 0, math.radians(-20))),
        ("head", (0, 0, math.radians(35))),
        ("thigh.L", (math.radians(25), 0, 0)),
        ("shin.L", (math.radians(-40), 0, 0)),
    ):
        b = pb.get(bn)
        if b:
            b.rotation_mode = "XYZ"
            b.rotation_euler = eul

    # ---- 相机 ----
    cam_data = bpy.data.cameras.new("Camera")
    cam = bpy.data.objects.new("Camera", cam_data)
    bpy.context.collection.objects.link(cam)
    cam.location = (2.6, -3.4, 1.6)
    cam.rotation_euler = (math.radians(72), 0, math.radians(37))
    scene.camera = cam

    light_data = bpy.data.lights.new("Key", type="SUN")
    light_data.energy = 4.0
    light = bpy.data.objects.new("Key", light_data)
    bpy.context.collection.objects.link(light)
    light.rotation_euler = (math.radians(55), math.radians(8), math.radians(35))

    return scene


def main():
    build()
    bpy.ops.wm.save_as_mainfile(filepath=OUT)
    print("[SCENE] saved ->", OUT)
    for ob in bpy.data.objects:
        if ob.type == "MESH":
            print(f"[SCENE]   {ob.name}: {len(ob.data.vertices)} verts, "
                  f"bone={[g.name for g in ob.vertex_groups]}")


if __name__ == "__main__":
    main()
