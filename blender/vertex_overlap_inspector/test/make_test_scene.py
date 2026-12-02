# -*- coding: utf-8 -*-
"""
生成顶点重合排查插件的测试项目 test_project.blend
已知答案的六个对象：
    A_SplitSphere  16x8 经纬球，全部边 split（模拟 FBX/STL 三角化拆点）
                   原始 114 位置 -> 480 顶点；每个位置重复 4 次，两极各 16 次
    B_CubeDup      立方体 + 3 个重复角点 -> 1 簇 4 个
    C_NearDup      平面 + 1 个偏移 5e-6 的副本 -> 只在容差>=1e-5 时命中
    D_Clean        干净圆环（对照组，必须 0 命中）
    E_CrossA/B     两片完全同位的平面（跨对象开关的对照组）

跑法： blender.exe -b --python make_test_scene.py
"""
import os
import sys
import math

import bpy
import bmesh

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "test_project.blend")


# --------------------------------------------------------------------------
# 手工几何（不依赖 ops，后台模式也稳）
# --------------------------------------------------------------------------

def make_uvsphere(seg=16, ring=8, r=1.0):
    verts = [(0.0, 0.0, r)]
    for i in range(1, ring):
        phi = math.pi * i / ring
        z = r * math.cos(phi)
        rr = r * math.sin(phi)
        for j in range(seg):
            th = 2.0 * math.pi * j / seg
            verts.append((rr * math.cos(th), rr * math.sin(th), z))
    verts.append((0.0, 0.0, -r))
    south = len(verts) - 1

    faces = []
    for j in range(seg):
        j2 = (j + 1) % seg
        faces.append((0, 1 + j, 1 + j2))
    for i in range(ring - 2):
        base = 1 + i * seg
        nxt = base + seg
        for j in range(seg):
            j2 = (j + 1) % seg
            faces.append((base + j, base + j2, nxt + j2, nxt + j))
    last = 1 + (ring - 2) * seg
    for j in range(seg):
        j2 = (j + 1) % seg
        faces.append((south, last + j2, last + j))
    return verts, faces


def make_cube(size=2.0):
    h = size * 0.5
    verts = [
        (-h, -h, -h), (h, -h, -h), (h, h, -h), (-h, h, -h),
        (-h, -h, h), (h, -h, h), (h, h, h), (-h, h, h),
    ]
    faces = [
        (0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1),
        (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0),
    ]
    return verts, faces


def make_plane(size=2.0):
    h = size * 0.5
    verts = [(-h, -h, 0.0), (h, -h, 0.0), (h, h, 0.0), (-h, h, 0.0)]
    faces = [(0, 1, 2, 3)]
    return verts, faces


def make_torus(major=1.0, minor=0.3, maj_seg=24, min_seg=12):
    verts, faces = [], []
    for i in range(maj_seg):
        a = 2.0 * math.pi * i / maj_seg
        ca, sa = math.cos(a), math.sin(a)
        for j in range(min_seg):
            b = 2.0 * math.pi * j / min_seg
            rr = major + minor * math.cos(b)
            verts.append((ca * rr, sa * rr, minor * math.sin(b)))
    for i in range(maj_seg):
        i2 = (i + 1) % maj_seg
        for j in range(min_seg):
            j2 = (j + 1) % min_seg
            faces.append(
                (i * min_seg + j, i2 * min_seg + j,
                 i2 * min_seg + j2, i * min_seg + j2)
            )
    return verts, faces


def new_obj(name, verts, faces, loc=(0, 0, 0)):
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.update()
    ob = bpy.data.objects.new(name, me)
    bpy.context.collection.objects.link(ob)
    ob.location = loc
    return ob


# --------------------------------------------------------------------------
# 搭场景
# --------------------------------------------------------------------------

def build():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.name = "VOI_Test"
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0

    # --- A：拆点球 ---
    v, f = make_uvsphere(16, 8, 1.0)
    ob = new_obj("A_SplitSphere", v, f, (0, 0, 0))
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    bmesh.ops.split_edges(bm, edges=list(bm.edges))
    bm.to_mesh(ob.data)
    bm.free()
    ob.data.update()

    # --- B：立方体 + 3 个重复角点 ---
    v, f = make_cube(2.0)
    ob = new_obj("B_CubeDup", v, f, (4, 0, 0))
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    bm.verts.ensure_lookup_table()
    corner = min(bm.verts, key=lambda vv: (vv.co.x, vv.co.y, vv.co.z))
    co = corner.co.copy()
    for _ in range(3):
        bm.verts.new(co)
    bm.to_mesh(ob.data)
    bm.free()
    ob.data.update()

    # --- C：平面 + 偏移 5e-6 的孪生点 ---
    v, f = make_plane(2.0)
    v = [list(p) for p in v]
    v.append([v[0][0] + 5e-6, v[0][1], v[0][2]])
    ob = new_obj("C_NearDup", v, f, (8, 0, 0))

    # --- D：干净圆环（对照）---
    v, f = make_torus(1.0, 0.3, 24, 12)
    new_obj("D_Clean", v, f, (0, 4, 0))

    # --- E：两片同位平面（跨对象对照）---
    v, f = make_plane(1.0)
    new_obj("E_CrossA", v, f, (0, 8, 0))
    new_obj("E_CrossB", v, f, (0, 8, 0))

    # 全部选中，方便一键扫描
    for o in bpy.data.objects:
        o.select_set(True)
    bpy.context.view_layer.objects.active = bpy.data.objects["A_SplitSphere"]

    # 相机 + 光，方便打开就有画面
    cam_data = bpy.data.cameras.new("Camera")
    cam = bpy.data.objects.new("Camera", cam_data)
    bpy.context.collection.objects.link(cam)
    cam.location = (10.0, -10.0, 8.0)
    cam.rotation_euler = (math.radians(62), 0.0, math.radians(45))
    scene.camera = cam

    light_data = bpy.data.lights.new("Key", type="SUN")
    light_data.energy = 3.0
    light = bpy.data.objects.new("Key", light_data)
    bpy.context.collection.objects.link(light)
    light.rotation_euler = (math.radians(50), math.radians(10), math.radians(30))

    return scene


def main():
    build()
    bpy.ops.wm.save_as_mainfile(filepath=OUT)
    counts = {
        o.name: len(o.data.vertices)
        for o in bpy.data.objects
        if o.type == "MESH"
    }
    print("[SCENE] saved ->", OUT)
    for k, val in counts.items():
        print(f"[SCENE]   {k}: {val} verts")
    print("[SCENE] total:", sum(counts.values()))


if __name__ == "__main__":
    main()
