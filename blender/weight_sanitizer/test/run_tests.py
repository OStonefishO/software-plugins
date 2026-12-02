# -*- coding: utf-8 -*-
"""
权重净化器 —— 自动化验收

核心指标：**旋转 bone_R 之后，左块质心移动了多少**。
    干净绑定     -> 应该几乎不动（左块只认 bone_L）
    污染 0.6     -> 被带着飞，明显位移
    修复后       -> 回到几乎不动
    还原后       -> 又飞起来

这就是用户说的"不相干的部位别被带着飞"。

跑法： blender.exe -b --factory-startup test_project.blend --python run_tests.py
"""
import importlib.util
import math
import os
import sys

import bpy
from mathutils import Vector

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADDON = os.path.join(ROOT, "weight_sanitizer.py")

PASS = []
FAIL = []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("  PASS  " if cond else "  FAIL  ") + name
          + (("   <" + str(detail) + ">") if detail else ""))
    return bool(cond)


def load_addon():
    spec = importlib.util.spec_from_file_location("ws_addon", ADDON)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ws_addon"] = mod
    spec.loader.exec_module(mod)
    mod.register()
    return mod


def arm():
    return bpy.data.objects["rig"]


def set_pose(deg, axis=0):
    b = arm().pose.bones["bone_R"]
    b.rotation_mode = "XYZ"
    e = [0.0, 0.0, 0.0]
    e[axis] = math.radians(deg)
    b.rotation_euler = e
    bpy.context.view_layer.update()


def centroid(ob):
    dg = bpy.context.evaluated_depsgraph_get()
    ev = ob.evaluated_get(dg)
    me = ev.to_mesh()
    mw = ev.matrix_world
    acc = Vector((0.0, 0.0, 0.0))
    n = len(me.vertices)
    for v in me.vertices:
        acc += mw @ v.co
    ev.to_mesh_clear()
    return acc / max(n, 1)


def travel(ob):
    """把 bone_R 摆 50 度，量目标对象质心走了多远，然后复位"""
    set_pose(0)
    c0 = centroid(ob)
    set_pose(50)
    c1 = centroid(ob)
    set_pose(0)
    return (c1 - c0).length


def activate(name):
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    ob = bpy.data.objects[name]
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    return ob


def main():
    print("=" * 74)
    print("WS test — Blender", bpy.app.version_string, "|", bpy.data.filepath)
    print("=" * 74)

    mod = load_addon()
    scene = bpy.context.scene

    # ---------------------------------------------------------- 0) 基线
    print("\n[0] 对照组：干净绑定不该动")
    clean = bpy.data.objects["A_Clean"]
    d_clean = travel(clean)
    check("干净左块位移 < 1mm", d_clean < 1e-3, f"{d_clean * 1000:.3f} mm")

    # ---------------------------------------------------------- 1) 复现污染
    print("\n[1] 复现：左块掺了 bone_R 0.6 权重")
    polluted = bpy.data.objects["B_Polluted"]
    d_polluted = travel(polluted)
    check("污染左块被带着飞 > 50mm", d_polluted > 0.05,
          f"{d_polluted * 1000:.1f} mm")

    # ---------------------------------------------------------- 2) 检测
    print("\n[2] 检测权重")
    activate("B_Polluted")
    r = bpy.ops.ws.detect()
    check("detect FINISHED", "FINISHED" in r, r)
    rep = mod._REPORT
    check("报告里有 8 根顶点", rep and len(rep["flags"]) == 8,
          len(rep["flags"]) if rep else 0)
    far = int((rep["flags"] == mod.FAR).sum()) if rep else -1
    check("8 个顶点判为远距污染", far == 8, far)
    check("统计文案包含问题数", "远距污染" in scene.ws_stats or "问题顶点" in scene.ws_stats,
          scene.ws_stats)

    # ---------------------------------------------------------- 3) 刚性重刷
    print("\n[3] 刚性重刷（每点只认最近骨骼）")
    bpy.ops.ws.rebuild_rigid()
    d_fixed = travel(bpy.data.objects["B_Polluted"])
    check("修复后被带着飞 < 1mm", d_fixed < 1e-3, f"{d_fixed * 1000:.3f} mm")
    check("原权重已快照", "B_Polluted" in mod._SNAPSHOT)

    # 重刷后应该只剩一根骨骼的权重
    ob = bpy.data.objects["B_Polluted"]
    used = set()
    for v in ob.data.vertices:
        for g in v.groups:
            if g.weight > 1e-4:
                used.add(ob.vertex_groups[g.group].name)
    check("只剩 bone_L 一个影响", used == {"bone_L"}, used)

    # ---------------------------------------------------------- 4) 还原
    print("\n[4] 还原权重")
    activate("B_Polluted")
    bpy.ops.ws.restore()
    d_back = travel(bpy.data.objects["B_Polluted"])
    check("还原后又飞起来", abs(d_back - d_polluted) < 1e-6,
          f"{d_back * 1000:.1f} vs {d_polluted * 1000:.1f} mm")

    # ---------------------------------------------------------- 5) 清理远端
    print("\n[5] 清理远端（保守修法）")
    activate("B_Polluted")
    bpy.ops.ws.detect()
    bpy.ops.ws.clean()
    d_clean2 = travel(bpy.data.objects["B_Polluted"])
    check("清理后被带着飞 < 1mm", d_clean2 < 1e-3, f"{d_clean2 * 1000:.3f} mm")

    # ---------------------------------------------------------- 6) 杂症检测
    print("\n[6] 零权重 / 权重和异常")
    activate("C_Mixed")
    bpy.ops.ws.detect()
    rep = mod._REPORT
    zero = int((rep["flags"] == mod.ZERO).sum())
    bad_sum = int((rep["flags"] == mod.SUM).sum())
    check("4 个零权重顶点", zero == 4, zero)
    check("4 个权重和异常顶点", bad_sum == 4, bad_sum)

    # ---------------------------------------------------------- 7) 修杂症
    print("\n[7] 刚性重刷修杂症")
    bpy.ops.ws.rebuild_rigid()
    ob = bpy.data.objects["C_Mixed"]
    zeros = 0
    for v in ob.data.vertices:
        s = sum(g.weight for g in v.groups)
        if s < 1e-4:
            zeros += 1
    check("零权重顶点清空", zeros == 0, zeros)
    sums = [sum(g.weight for g in v.groups) for v in ob.data.vertices]
    check("所有权重和都 = 1", all(abs(s - 1.0) < 0.02 for s in sums),
          [round(s, 3) for s in sums])

    # ---------------------------------------------------------- 8) 平滑重刷
    print("\n[8] 平滑重刷（连续网格用）")
    activate("B_Polluted")
    bpy.ops.ws.detect()
    bpy.ops.ws.rebuild_smooth()
    ob = bpy.data.objects["B_Polluted"]
    sums = [sum(g.weight for g in v.groups) for v in ob.data.vertices]
    check("平滑重刷后权重和 = 1", all(abs(s - 1.0) < 0.02 for s in sums),
          [round(s, 3) for s in sums])
    d_smooth = travel(bpy.data.objects["B_Polluted"])
    check("平滑重刷后不被带着飞 < 2mm", d_smooth < 2e-3, f"{d_smooth * 1000:.3f} mm")

    # ---------------------------------------------------------- 汇总
    print("\n" + "=" * 72)
    print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("FAILED:")
        for f in FAIL:
            print("  -", f)
    print("=" * 72)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    code = 1
    try:
        code = main()
    except Exception:
        import traceback
        traceback.print_exc()
        code = 1
    sys.exit(code)
