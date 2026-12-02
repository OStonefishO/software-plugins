# -*- coding: utf-8 -*-
"""
顶点重合排查插件 —— 自动化验收
跑法： blender.exe -b test_project.blend --python run_tests.py
"""
import importlib.util
import os
import sys
import time

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADDON = os.path.join(ROOT, "vertex_overlap_inspector.py")
BLEND = os.path.join(ROOT, "test", "test_project.blend")

_PASS = []
_FAIL = []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("  PASS  " if cond else "  FAIL  ") + name + (("   <" + str(detail) + ">") if detail else ""))
    return bool(cond)


PASS = []
FAIL = []


def load_addon():
    spec = importlib.util.spec_from_file_location("voi_addon", ADDON)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["voi_addon"] = mod
    spec.loader.exec_module(mod)
    mod.register()
    return mod


def deselect_all():
    for ob in bpy.context.view_layer.objects:
        ob.select_set(False)


def select_only(*names):
    deselect_all()
    act = None
    for n in names:
        ob = bpy.data.objects.get(n)
        if ob:
            ob.select_set(True)
            act = ob
    bpy.context.view_layer.objects.active = act


def select_all_mesh():
    deselect_all()
    first = None
    for ob in bpy.context.view_layer.objects:
        if ob.type == "MESH":
            ob.select_set(True)
            if first is None:
                first = ob
    bpy.context.view_layer.objects.active = first


def redundancy(ents):
    return sum(e["count"] - 1 for e in ents)


def reset_scan(scene, eps=0.0, cross=False, scope="SELECTED"):
    scene.voi_scope = scope
    scene.voi_eps = eps
    scene.voi_cross_object = cross
    scene.voi_skip_linked = True
    scene.voi_min_count = 2


def main():
    print("=" * 72)
    print("VOI addon test — Blender", bpy.app.version_string)
    print("blend:", bpy.data.filepath)
    print("=" * 72)

    mod = load_addon()
    scene = bpy.context.scene

    # ---------------------------------------------------------------- case 1
    print("\n[1] 精确扫描（跨对象关）——期望 115 簇 / 最大 16 / 冗余 369")
    select_all_mesh()
    reset_scan(scene, eps=0.0, cross=False)
    r = bpy.ops.voi.scan()
    ents = mod._entries()
    total_v = sum(len(o.data.vertices) for o in bpy.data.objects if o.type == "MESH")
    check("scan FINISHED", "FINISHED" in r, r)
    check("总顶点 792", total_v == 792, total_v)
    check("簇数 115", len(ents) == 115, len(ents))
    check("最大簇 16", ents[0]["count"] == 16, ents[0]["count"])
    check("冗余顶点 369", redundancy(ents) == 369, redundancy(ents))
    poles = [e for e in ents if abs(abs(e["location"][2]) - 1.0) < 1e-6 and e["count"] == 16]
    check("两极各一个 16x 簇", len(poles) == 2, len(poles))
    check("B 的 4x 簇存在", any(abs(e["location"][0] - 3.0) < 1e-6 and e["count"] == 4 for e in ents),
          [e["location"] for e in ents if e["count"] == 4][:2])
    check("E 同位平面未计（跨对象关）",
          not any(abs(e["location"][1] - 8.0) < 1e-3 for e in ents))

    # ---------------------------------------------------------------- case 2
    print("\n[2] 容差 1e-5 —— 应多抓 C 的 5e-6 孪生点（116 簇 / 370 冗余）")
    reset_scan(scene, eps=1e-5, cross=False)
    bpy.ops.voi.scan()
    ents = mod._entries()
    check("簇数 116", len(ents) == 116, len(ents))
    check("冗余 370", redundancy(ents) == 370, redundancy(ents))
    near = [e for e in ents
            if abs(e["location"][0] - 7.0) < 0.01
            and abs(e["location"][1] + 1.0) < 0.01
            and e["count"] == 2]
    check("C 的近重合被命中", len(near) == 1, [e["location"] for e in near])

    # ---------------------------------------------------------------- case 3
    print("\n[3] 跨对象开 —— E 的两个同位平面应贡献 4 个新簇（116+4=120）")
    reset_scan(scene, eps=1e-5, cross=True)
    bpy.ops.voi.scan()
    ents = mod._entries()
    check("簇数 120", len(ents) == 120, len(ents))
    check("冗余 374", redundancy(ents) == 374, redundancy(ents))
    cross = [e for e in ents
             if 7.0 < e["location"][1] < 9.0 and abs(e["location"][0]) < 1.0]
    check("E 的 4 个跨对象簇", len(cross) == 4, len(cross))
    check("跨对象簇含 2 个对象", all(len(e["objects"]) == 2 for e in cross),
          [e["objects"] for e in cross])
    check("跨对象簇 size 都是 2", all(e["count"] == 2 for e in cross),
          [e["count"] for e in cross])

    # ---------------------------------------------------------------- case 4
    print("\n[4] 对照组：只扫干净圆环 D_Clean —— 必须 0 命中")
    select_only("D_Clean")
    reset_scan(scene, eps=1e-5, cross=False)
    bpy.ops.voi.scan()
    ents = mod._entries()
    check("干净对象 0 簇", len(ents) == 0, len(ents))
    check("统计文案含'没有重合'", "没有重合" in scene.voi_stats, scene.voi_stats)

    # ---------------------------------------------------------------- case 5
    print("\n[5] 选中冗余顶点 —— 应选中 369 个")
    select_all_mesh()
    reset_scan(scene, eps=0.0, cross=False)
    bpy.ops.voi.scan()
    bpy.ops.voi.select_redundant()
    sel = 0
    per_obj_sel = {}
    for ob in bpy.context.view_layer.objects:
        if ob.type != "MESH":
            continue
        c = sum(1 for v in ob.data.vertices if v.select)
        per_obj_sel[ob.name] = c
        sel += c
    print("     per-object selected:", per_obj_sel)
    check("选中 369 个冗余顶点", sel == 369, sel)

    # ---------------------------------------------------------------- case 6
    print("\n[6] 合并：只对 B_CubeDup 合并当前簇 —— 11 -> 8 顶点")
    select_only("B_CubeDup")
    reset_scan(scene, eps=0.0, cross=False)
    bpy.ops.voi.scan()
    ents = mod._entries()
    check("B 扫出 1 簇", len(ents) == 1, len(ents))
    check("B 簇 4 个顶点", ents and ents[0]["count"] == 4, ents[0]["count"] if ents else None)
    bpy.ops.voi.merge(scope="CLUSTER")
    n_after = len(bpy.data.objects["B_CubeDup"].data.vertices)
    check("合并后 8 顶点", n_after == 8, n_after)

    # ---------------------------------------------------------------- case 7
    print("\n[7] 标记点对象 —— 应生成与簇数相同的顶点")
    select_all_mesh()
    reset_scan(scene, eps=0.0, cross=False)
    bpy.ops.voi.scan()
    ents = mod._entries()
    bpy.ops.voi.make_markers()
    mk = bpy.data.objects.get("VOI_Markers")
    check("标记对象存在", mk is not None)
    check("标记点数 == 簇数", mk is not None and len(mk.data.vertices) == len(ents),
          f"{len(mk.data.vertices) if mk else 0} vs {len(ents)}")

    # ---------------------------------------------------------------- case 8
    print("\n[8] CSV 导出")
    out_csv = os.path.join(ROOT, "test", "vertex_overlap_report.csv")
    if os.path.exists(out_csv):
        os.remove(out_csv)
    bpy.ops.voi.export_csv(filepath=out_csv)
    ok = os.path.exists(out_csv)
    check("CSV 已写出", ok)
    if ok:
        with open(out_csv, "r", encoding="utf-8-sig") as fh:
            rows = fh.read().strip().splitlines()
        check("CSV 行数 = 1 + 簇数", len(rows) == len(ents) + 1, len(rows))
        print("     header:", rows[0])
        print("     first :", rows[1])

    # ---------------------------------------------------------------- case 9
    print("\n[9] 性能：5 万级拆点网格")
    bpy.ops.mesh.primitive_uv_sphere_add(segments=160, ring_count=80, radius=1.0,
                                         location=(20, 0, 0))
    big = bpy.context.object
    big.name = "Z_Perf"
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.edge_split()
    bpy.ops.object.mode_set(mode="OBJECT")
    nv = len(big.data.vertices)
    select_only("Z_Perf")
    reset_scan(scene, eps=0.0, cross=False)
    t0 = time.time()
    bpy.ops.voi.scan()
    dt = time.time() - t0
    ents = mod._entries()
    check("性能网格已拆点", nv > 40000, nv)
    check("扫完有结果", len(ents) > 0, len(ents))
    print(f"     {nv} verts / {len(ents)} clusters / {dt:.2f}s")

    # ---------------------------------------------------------------- 汇总
    # ---------------------------------------------------------- case 10
    print("\n[10] 快捷合并（一键，不用先扫描）")
    me = bpy.data.meshes.new("Z_Quick")
    verts = ([(0.0, 0.0, 0.0)] * 10 + [(1.0, 1.0, 0.0)] * 10
             + [(2.0, 0.0, 0.0), (3.0, 0.0, 0.0)])
    me.from_pydata(verts, [], [])
    me.update()
    qob = bpy.data.objects.new("Z_Quick", me)
    bpy.context.collection.objects.link(qob)
    before_q = len(qob.data.vertices)
    select_only("Z_Quick")
    reset_scan(scene, eps=0.0, cross=False)
    r = bpy.ops.voi.quick_merge(scope="SELECTED")
    after_q = len(bpy.data.objects["Z_Quick"].data.vertices)
    check("quick_merge FINISHED", "FINISHED" in r, r)
    check("快捷合并 22 -> 4", (before_q, after_q) == (22, 4),
          f"{before_q} -> {after_q}")
    check("合并后热点列表已清空", len(scene.voi_results) == 0)

    # ---------------------------------------------------------- case 11
    print("\n[11] 总开关")
    scene.voi_enabled = False
    check("能关掉", scene.voi_enabled is False)
    scene.voi_enabled = True
    check("能开回来", scene.voi_enabled is True)
    check("默认是开的", bpy.types.Scene.voi_enabled.keywords["default"] is True)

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
    except Exception as exc:
        import traceback
        traceback.print_exc()
        code = 1
    sys.exit(code)
