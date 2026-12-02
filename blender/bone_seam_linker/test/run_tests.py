# -*- coding: utf-8 -*-
"""
骨骼接缝连接 —— 自动化验收

核心指标：接缝顶点到相邻块表面的**最大距离**。
    REST 姿态       -> 应该 ≈ 0（本来就贴合）
    摆姿势、未连接   -> 应该明显变大（这就是"鬼畜散架"）
    连接后          -> 应该回到 ≈ 0
    关掉效果        -> 又变大（证明真的可开关）

跑法： blender.exe -b --factory-startup test_project.blend --python run_tests.py
"""
import importlib.util
import os
import sys

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADDON = os.path.join(ROOT, "bone_seam_linker.py")
TOL = 0.001

PASS = []
FAIL = []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("  PASS  " if cond else "  FAIL  ") + name
          + (("   <" + str(detail) + ">") if detail else ""))
    return bool(cond)


def load_addon():
    spec = importlib.util.spec_from_file_location("bsl_addon", ADDON)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["bsl_addon"] = mod
    spec.loader.exec_module(mod)
    mod.register()
    return mod


def armature():
    return bpy.data.objects.get("rig")


def set_pose(pos):
    armature().data.pose_position = pos
    bpy.context.view_layer.update()


def seam_indices(src, dst, tol=TOL):
    """src 的哪些顶点贴着 dst 的表面（在 REST 下算）"""
    set_pose("REST")
    dg = bpy.context.evaluated_depsgraph_get()
    inv = dst.matrix_world.inverted()
    out = []
    for i, v in enumerate(src.data.vertices):
        world = src.matrix_world @ v.co
        ok, _loc, _n, _i = dst.closest_point_on_mesh(
            inv @ world, distance=tol, depsgraph=dg
        )
        if ok:
            out.append(i)
    return out


def max_gap(src, dst, indices):
    """当前姿态下，这批顶点到 dst 表面的最大距离（由调用方负责摆姿态）"""
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    se = src.evaluated_get(dg)
    me = se.to_mesh()
    mw_s = se.matrix_world
    mw_d = dst.matrix_world
    inv_d = mw_d.inverted()
    worst = 0.0
    for i in indices:
        world = mw_s @ me.vertices[i].co
        ok, loc, _n, _i = dst.closest_point_on_mesh(inv_d @ world, depsgraph=dg)
        worst = max(worst, (mw_d @ loc - world).length if ok else 999.0)
    se.to_mesh_clear()
    return worst


def has_cycle():
    meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    for start in meshes:
        seen = set()
        cur = start
        while cur is not None:
            if cur.name in seen:
                return True
            seen.add(cur.name)
            nxt = None
            for m in cur.modifiers:
                if m.name.startswith("SeamLink") and m.target:
                    nxt = m.target
                    break
            cur = nxt
    return False


def count_links():
    n = 0
    for ob in bpy.data.objects:
        if ob.type == "MESH":
            n += sum(1 for m in ob.modifiers if m.name.startswith("SeamLink"))
    return n


def main():
    print("=" * 74)
    print("BSL test — Blender", bpy.app.version_string, "|", bpy.data.filepath)
    print("=" * 74)

    mod = load_addon()
    scene = bpy.context.scene
    scene.bsl_tolerance = TOL

    src = bpy.data.objects["forearm_L"]
    dst = bpy.data.objects["upperarm_L"]

    # ---------------------------------------------------------- 0) 现象复现
    print("\n[0] 复现问题：刚性绑骨 + 摆姿势 = 接缝裂开")
    idx = seam_indices(src, dst)
    check("前臂贴住上臂的接缝顶点数 = 4", len(idx) == 4, idx)
    gap_rest = max_gap(src, dst, idx)
    check("REST 下接缝距离 ≈ 0", gap_rest < 1e-5, f"{gap_rest:.6f}")
    set_pose("POSE")
    gap_posed = max_gap(src, dst, idx)
    check("摆姿势后裂开 > 0.05", gap_posed > 0.05, f"{gap_posed:.4f} m")
    print(f"     裂开量：{gap_posed * 1000:.1f} mm  ← 这就是鬼畜的根源")

    # ---------------------------------------------------------- 1) 检测
    print("\n[1] 检测接缝")
    r = bpy.ops.bsl.detect()
    pairs = mod._PAIRS
    check("detect FINISHED", "FINISHED" in r, r)
    check("找到 7 处接缝（8 块拼成的角色）", len(pairs) == 7, len(pairs))
    listed = sorted((s, d) for s, d, _h in pairs)
    print("     配对：")
    for s, d in listed:
        print(f"        {s:<12} <- 吸 <- {d}")

    # 方向必须是子吸父
    dir_ok = all(
        ("forearm" in s and "upperarm" in d)
        or ("upperarm" in s and "torso" == d)
        or ("head_block" == s and "torso" == d)
        or ("thigh" in s and "torso" == d)
        or ("shin" in s and "thigh" in d)
        for s, d in listed
    )
    check("方向都是子骨骼吸父骨骼", dir_ok)
    check("无循环依赖", not has_cycle())

    # ---------------------------------------------------------- 2) 生成连接
    print("\n[2] 生成连接")
    bpy.ops.bsl.link()
    check("修改器数量 = 7", count_links() == 7, count_links())
    check("无循环依赖（连接后）", not has_cycle())

    gap_linked = max_gap(src, dst, idx)
    check("连接后接缝距离 < 0.1mm", gap_linked < 1e-4, f"{gap_linked * 1000:.3f} mm")
    print(f"     修复后：{gap_linked * 1000:.3f} mm　（原来 {gap_posed * 1000:.1f} mm）")

    # 其他接缝也检查一遍
    print("\n[2b] 其它接缝")
    for a_name, b_name in (
        ("head_block", "torso"),
        ("upperarm_R", "torso"),
        ("forearm_R", "upperarm_R"),
        ("shin_L", "thigh_L"),
    ):
        a = bpy.data.objects[a_name]
        b = bpy.data.objects[b_name]
        ii = seam_indices(a, b)
        if not ii:
            check(f"{a_name} 有接缝顶点", False)
            continue
        set_pose("POSE")
        g0 = max_gap(a, b, ii)
        check(f"{a_name} <- {b_name} 已贴合 ({len(ii)} 点)", g0 < 1e-4,
              f"{g0 * 1000:.3f} mm")

    # ---------------------------------------------------------- 3) 开关
    print("\n[3] 开关效果")
    scene.bsl_enabled = False
    gap_off = max_gap(src, dst, idx)
    check("关掉后重新裂开 > 0.05", gap_off > 0.05, f"{gap_off:.4f} m")
    scene.bsl_enabled = True
    gap_on = max_gap(src, dst, idx)
    check("再开回来又贴合", gap_on < 1e-4, f"{gap_on * 1000:.3f} mm")
    viewport_states = []
    for ob in bpy.data.objects:
        if ob.type == "MESH":
            for m in ob.modifiers:
                if m.name.startswith("SeamLink"):
                    viewport_states.append(m.show_viewport)
    check("所有连接修改器都在启用状态", all(viewport_states), viewport_states)

    # ---------------------------------------------------------- 4) 强度
    print("\n[4] 强度滑块")
    scene.bsl_strength = 0.5
    gap_half = max_gap(src, dst, idx)
    check("强度 0.5 时介于两者之间",
          gap_linked < gap_half < gap_posed,
          f"{gap_half * 1000:.1f} mm")
    scene.bsl_strength = 1.0

    # ---------------------------------------------------------- 5) 清除
    print("\n[5] 清除连接，资产回原样")
    bpy.ops.bsl.clear()
    check("修改器清空", count_links() == 0, count_links())
    leftover = [
        g.name for ob in bpy.data.objects if ob.type == "MESH"
        for g in ob.vertex_groups if g.name.startswith("SEAM_TO_")
    ]
    check("接缝顶点组清空", not leftover, leftover)
    gap_cleared = max_gap(src, dst, idx)
    check("清除后回到原始裂开状态", abs(gap_cleared - gap_posed) < 1e-6,
          f"{gap_cleared:.4f} vs {gap_posed:.4f}")

    # ---------------------------------------------------------- 汇总
    print("\n" + "=" * 74)
    print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("FAILED:")
        for f in FAIL:
            print("  -", f)
    print("=" * 74)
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
