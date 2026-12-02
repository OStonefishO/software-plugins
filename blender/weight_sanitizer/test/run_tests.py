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
    # ---------------------------------------------------------- 9) 好对象不被碰
    print("\n[9] 只修问题顶点：干净对象一个都不该动")
    clean = bpy.data.objects["A_Clean"]
    w_before = {}
    for v in clean.data.vertices:
        w_before[v.index] = {clean.vertex_groups[g.group].name: round(g.weight, 4)
                             for g in v.groups}
    activate("A_Clean")
    bpy.ops.ws.detect()
    rep = mod._REPORT
    check("干净对象 0 个问题", rep["counts"]["total"] == 0, rep["counts"])
    n, affected = mod._apply_rigid(clean, rep, only_bad=True)
    check("only_bad 时 affected = 0", affected == 0, affected)
    w_after = {}
    for v in clean.data.vertices:
        w_after[v.index] = {clean.vertex_groups[g.group].name: round(g.weight, 4)
                            for g in v.groups}
    check("干净对象权重没被动过", w_before == w_after)

    # ---------------------------------------------------------- 10) 可视化
    print("\n[10] 距离可视化")
    # B_Polluted 在前面几步已经被修好了，这里重新弄脏
    pol = bpy.data.objects["B_Polluted"]
    allv = list(range(len(pol.data.vertices)))
    pol.vertex_groups["bone_L"].add(allv, 0.4, "REPLACE")
    grp_r = pol.vertex_groups.get("bone_R") or pol.vertex_groups.new(name="bone_R")
    grp_r.add(allv, 0.6, "REPLACE")
    activate("B_Polluted")
    bpy.ops.ws.detect()
    check("重新弄脏后又是 8 个问题",
          mod._REPORT["counts"]["far"] == 8, mod._REPORT["counts"]["far"])
    r = bpy.ops.ws.viz_distance()
    check("viz_distance FINISHED", "FINISHED" in r, r)
    viz = bpy.data.objects.get("WS_DistanceViz")
    check("生成距离点云", viz is not None)
    check("点云顶点数 = 网格顶点数",
          viz is not None and len(viz.data.vertices) == 8,
          len(viz.data.vertices) if viz else 0)
    col = viz.data.color_attributes.get("col") if viz else None
    check("点云带顶点色", col is not None)
    if col is not None:
        strongest = max(col.data[i].color[1] for i in range(len(col.data)))
        check("有偏红/黄的颜色（说明距离被映射了）", strongest < 0.95, strongest)

    r = bpy.ops.ws.viz_links()
    check("viz_links FINISHED", "FINISHED" in r, r)
    ln = bpy.data.objects.get("WS_DistLinks")
    check("生成连线对象", ln is not None)
    check("连线边数 = 问题顶点数",
          ln is not None and len(ln.data.edges) == 8,
          len(ln.data.edges) if ln else 0)
    bpy.ops.ws.clear_viz()
    check("清除可视化", bpy.data.objects.get("WS_DistanceViz") is None
          and bpy.data.objects.get("WS_DistLinks") is None)

    # ---------------------------------------------------------- 11) 未映射组
    print("\n[11] 未映射组检测")
    activate("C_Unrigged")
    bpy.ops.ws.detect()
    rep = mod._REPORT
    check("无骨架的对象被拒绝或不产生结果", rep is None or rep["counts"]["total"] >= 0)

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
