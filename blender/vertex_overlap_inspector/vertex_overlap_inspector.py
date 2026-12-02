# SPDX-License-Identifier: GPL-3.0-or-later
"""
Vertex Overlap Inspector / 顶点重合排查
=========================================

扫描网格里"多个不同顶点索引落在同一个位置（或在容差内）"的地方，
按重合的顶点数量排序，定位、可视化、选中、合并。

为什么值得查：重合顶点通常来自
  * 布尔运算 / 镜像 / 阵列留下的重复壳
  * 导入 FBX/OBJ/STL 时三角化拆点（一个角被拆成 3 个顶点）
  * 手动 extrude 后没合并
  * 布料/扫描/雕刻转网格后的细碎重合
它们会导致：法线断裂、平滑着色出硬边、UV 拉伸、导出体积膨胀、
3D 打印切片报错、物理碰撞抖动。

安装：Edit > Preferences > Add-ons > Install from Disk... 选本文件，
勾选 "Mesh: Vertex Overlap Inspector"。
入口：3D 视图右侧栏 N > 「顶点重合」标签。

也能纯脚本调用：
    bpy.ops.voi.scan(scope='SELECTED', eps=0.0001)
    bpy.ops.voi.select_redundant()
"""

bl_info = {
    "name": "Vertex Overlap Inspector (顶点重合排查)",
    "author": "Xs",
    "version": (1, 0, 0),
    "blender": (4, 0, 0),
    "location": "View3D > Sidebar(N) > 顶点重合",
    "description": "扫描并定位网格中重合 / 近重合的顶点簇，支持可视化、选中与合并",
    "category": "Mesh",
}

import csv
import os
import time

import bpy
import bmesh
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    FloatVectorProperty,
    IntProperty,
    StringProperty,
)
from bpy.types import Operator, Panel, PropertyGroup, UIList
from mathutils import Vector

try:
    import numpy as np
    _HAS_NUMPY = True
except Exception:  # pragma: no cover - Blender 自带 numpy
    _HAS_NUMPY = False


# ---------------------------------------------------------------------------
# 全局运行态（纯分析缓存，不写入 .blend）
# ---------------------------------------------------------------------------

_RESULTS = {}
_OVERLAY_HANDLE = None
_CATEGORY = "顶点重合"


def _tag_redraw():
    wm = bpy.context.window_manager
    if not wm:
        return
    for win in wm.windows:
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def _log(msg):
    print(f"[VOI] {msg}")


def _clear_vertex_selection(context):
    """把所有网格对象的顶点选择清空。

    新建/导入的网格顶点默认是选中的，如果只覆盖目标对象，
    用户随后按 X 会把别的对象整个删掉。
    """
    for ob in context.view_layer.objects:
        if ob.type != "MESH":
            continue
        n = len(ob.data.vertices)
        if n:
            ob.data.vertices.foreach_set("select", np.zeros(n, dtype=bool))
            ob.data.update()


# ---------------------------------------------------------------------------
# 几何采集
# ---------------------------------------------------------------------------

def _collect_objects(context, scope, include_hidden, skip_linked):
    """按范围回收网格对象。返回 (objects, notes)"""
    notes = []
    if scope == "ACTIVE":
        objs = [context.active_object] if context.active_object else []
    elif scope == "SELECTED":
        objs = list(context.selected_objects)
    elif scope == "VISIBLE":
        objs = list(context.view_layer.objects)
    else:  # ALL
        objs = list(bpy.data.objects)

    picked = []
    seen_mesh = set()
    for ob in objs:
        if ob is None or ob.type != "MESH":
            continue
        if not include_hidden and ob.hide_viewport:
            continue
        if not include_hidden and ob.hide_get():
            continue
        if skip_linked:
            key = ob.data.name
            if key in seen_mesh:
                notes.append(f"跳过 {ob.name}（与已扫描对象共用网格 {key}）")
                continue
            seen_mesh.add(key)
        picked.append(ob)

    return picked, notes


def _object_coords(ob, depsgraph, use_evaluated, use_world):
    """把对象顶点读成 (N,3) float64 世界坐标数组。"""
    if use_evaluated and depsgraph is not None:
        eval_ob = ob.evaluated_get(depsgraph)
        me = eval_ob.to_mesh()
        try:
            n = len(me.vertices)
            if n == 0:
                return np.empty((0, 3), dtype=np.float64)
            buf = np.empty(n * 3, dtype=np.float32)
            me.vertices.foreach_get("co", buf)
            co = buf.reshape(n, 3).astype(np.float64)
        finally:
            eval_ob.to_mesh_clear()
    else:
        me = ob.data
        n = len(me.vertices)
        if n == 0:
            return np.empty((0, 3), dtype=np.float64)
        buf = np.empty(n * 3, dtype=np.float32)
        me.vertices.foreach_get("co", buf)
        co = buf.reshape(n, 3).astype(np.float64)

    if use_world:
        mw = np.array(ob.matrix_world, dtype=np.float64)
        co = co @ mw[:3, :3].T + mw[:3, 3]

    # -0.0 -> 0.0，否则精确比对会把 -0.0 和 0.0 当成两个位置
    co[np.equal(co, 0.0)] = 0.0
    return co


# ---------------------------------------------------------------------------
# 聚类核心
# ---------------------------------------------------------------------------

def _union_find_groups(n, exact_groups, tol_pairs=None):
    """返回 root -> [index...] 的字典。

    exact_groups: [(first_idx, [其余索引...]), ...] 已知必须合并的组
    tol_pairs:    (M,2) int 数组，容差内的点对
    """
    parent = list(range(n))

    def find(a):
        p = parent
        while p[a] != a:
            p[a] = p[p[a]]
            a = p[a]
        return a

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for first, rest in exact_groups:
        for m in rest:
            union(first, m)

    if tol_pairs is not None and len(tol_pairs):
        for a, b in tol_pairs:
            union(int(a), int(b))

    root_of = [find(i) for i in range(n)]
    groups = {}
    for i, r in enumerate(root_of):
        groups.setdefault(r, []).append(i)
    return {r: m for r, m in groups.items() if len(m) > 1}


def _find_groups(coords, eps, progress_cb=None):
    """找出所有重合簇。返回 list[list[int]]（只含 size>=2 的簇）。"""
    n = len(coords)
    if n < 2:
        return []

    # --- 1) 精确重合：numpy 一次性分组，O(n log n) ---
    uniq, inv, counts = np.unique(
        coords, axis=0, return_inverse=True, return_counts=True
    )
    inv = np.asarray(inv).reshape(-1)

    exact_groups = []
    if len(uniq) < n:
        order = np.argsort(inv, kind="stable")
        sorted_inv = inv[order]
        dup_labels = np.nonzero(counts > 1)[0]
        if len(dup_labels):
            starts = np.searchsorted(sorted_inv, dup_labels, side="left")
            ends = np.searchsorted(sorted_inv, dup_labels, side="right")
            for s, e in zip(starts, ends):
                idxs = order[s:e]
                exact_groups.append((int(idxs[0]), idxs[1:].tolist()))

    # --- 2) 容差重合：KDTree 半径查询 ---
    tol_pairs = None
    if eps > 0.0:
        from mathutils.kdtree import KDTree

        kd = KDTree(n)
        pts = coords.tolist()
        for i, p in enumerate(pts):
            kd.insert(p, i)
        kd.balance()

        pairs = []
        step = max(1, n // 200)
        for i in range(n):
            for (_co, j, _d) in kd.find_range(pts[i], eps):
                if j > i:
                    pairs.append((i, j))
            if progress_cb and (i % step == 0):
                progress_cb(i / n)
        if pairs:
            tol_pairs = np.asarray(pairs, dtype=np.int64)

    groups = _union_find_groups(n, exact_groups, tol_pairs)
    return [m for m in groups.values() if len(m) > 1]


# ---------------------------------------------------------------------------
# 结果存储
# ---------------------------------------------------------------------------

def _store_results(scene, objects, coords_list, group_index_lists, eps):
    """把簇写进 _RESULTS 与 UI 列表。"""
    global _RESULTS

    point_map = []
    for ob, co in zip(objects, coords_list):
        for i in range(len(co)):
            point_map.append((ob.name, i))

    all_coords = (
        np.concatenate(coords_list, axis=0) if coords_list else np.empty((0, 3))
    )

    entries = []
    for members in group_index_lists:
        loc = all_coords[members].mean(axis=0)
        objs = sorted({point_map[m][0] for m in members})
        entries.append(
            {
                "count": len(members),
                "location": (float(loc[0]), float(loc[1]), float(loc[2])),
                "obj_names": ", ".join(objs[:3]) + ("…" if len(objs) > 3 else ""),
                "objects": objs,
                "members": [(point_map[m][0], point_map[m][1]) for m in members],
            }
        )

    entries.sort(key=lambda e: (-e["count"], e["location"]))

    _RESULTS = {
        "scene": scene.name,
        "eps": eps,
        "entries": entries,
        "total_verts": int(all_coords.shape[0]),
        "objects": [ob.name for ob in objects],
    }

    scene.voi_results.clear()
    limit = max(1, scene.voi_max_report)
    for e in entries[:limit]:
        item = scene.voi_results.add()
        item.count = e["count"]
        item.location = e["location"]
        item.obj_names = e["obj_names"]
        item.members_note = (
            f"{len(e['objects'])} 个对象" if len(e["objects"]) > 1 else ""
        )

    scene.voi_active_index = 0 if scene.voi_results else -1
    return entries


def _entries():
    return _RESULTS.get("entries", [])


# ---------------------------------------------------------------------------
# 视口叠加绘制
# ---------------------------------------------------------------------------

_CAT_COLORS = (
    (0.20, 1.00, 0.45, 1.0),    # 2 个 —— 绿（轻微）
    (1.00, 0.85, 0.15, 1.0),    # 3-4 个 —— 黄
    (1.00, 0.45, 0.10, 1.0),    # 5-9 个 —— 橙
    (1.00, 0.12, 0.25, 1.0),    # 10+ 个 —— 红
)
_CAT_SIZES = (9.0, 12.0, 16.0, 21.0)


def _cat_of(count):
    if count >= 10:
        return 3
    if count >= 5:
        return 2
    if count >= 3:
        return 1
    return 0


def _draw_overlay():
    try:
        context = bpy.context
        region = context.region
        rv3d = context.region_data
        scene = context.scene
        space = context.space_data
    except Exception:
        return

    if not region or not rv3d or not scene or not space:
        return
    if space.type != "VIEW_3D":
        return
    if not getattr(scene, "voi_enabled", True):
        return
    if not getattr(scene, "voi_show_overlay", False):
        return

    res = _RESULTS
    if not res or res.get("scene") != scene.name:
        return
    entries = res.get("entries") or []
    if not entries:
        return

    try:
        import gpu
        from gpu_extras.batch import batch_for_shader
    except Exception:
        return

    # ---- 投影 ----
    locs = np.array([e["location"] for e in entries], dtype=np.float64)
    m = np.array(rv3d.perspective_matrix, dtype=np.float64)
    homo = np.concatenate([locs, np.ones((len(locs), 1))], axis=1)
    clip = homo @ m.T
    w = clip[:, 3]
    ok = w > 1e-9
    w_safe = np.where(ok, w, 1.0)
    ndc = clip[:, :3] / w_safe[:, None]

    rx, ry = region.width, region.height
    px = (ndc[:, 0] * 0.5 + 0.5) * rx
    py = (ndc[:, 1] * 0.5 + 0.5) * ry
    visible = (
        ok
        & (ndc[:, 2] > -1.0)
        & (ndc[:, 2] < 1.0)
        & (px > -40)
        & (px < rx + 40)
        & (py > -40)
        & (py < ry + 40)
    )
    if not visible.any():
        return

    counts = np.array([e["count"] for e in entries], dtype=np.int64)
    cats = np.vectorize(_cat_of, otypes=[np.int64])(counts)

    shader = None
    for name in ("UNIFORM_COLOR", "POINT_UNIFORM_COLOR"):
        try:
            shader = gpu.shader.from_builtin(name)
            break
        except Exception:
            shader = None
    if shader is None:
        return

    try:
        gpu.matrix.push()
        gpu.matrix.load_identity()
        gpu.state.blend_set("ALPHA")
        gpu.state.depth_test_set("NONE")

        quad = np.array(
            [[-1, -1], [1, -1], [1, 1], [-1, -1], [1, 1], [-1, 1]],
            dtype=np.float64,
        )
        for cat in range(4):
            sel = np.nonzero(visible & (cats == cat))[0]
            if len(sel) == 0:
                continue
            size = _CAT_SIZES[cat]
            nx = px[sel] / rx * 2.0 - 1.0
            ny = py[sel] / ry * 2.0 - 1.0
            hx = size / rx
            hy = size / ry
            base = np.stack([nx, ny], axis=1)[:, None, :]
            offs = quad[None, :, :] * np.array([hx, hy])[None, None, :]
            verts = (base + offs).reshape(-1, 2)

            vb = np.concatenate(
                [verts * 1.6, np.zeros((len(verts), 1))], axis=1
            ).astype(np.float32)
            vi = np.concatenate(
                [verts, np.zeros((len(verts), 1))], axis=1
            ).astype(np.float32)

            b_out = batch_for_shader(shader, "TRIS", {"pos": vb})
            shader.bind()
            shader.uniform_float("color", (0.0, 0.0, 0.0, 0.85))
            b_out.draw(shader)

            b_in = batch_for_shader(shader, "TRIS", {"pos": vi})
            shader.bind()
            c = _CAT_COLORS[cat]
            shader.uniform_float("color", (c[0], c[1], c[2], 0.95))
            b_in.draw(shader)

        # ---- 数字标签 ----
        if getattr(scene, "voi_show_labels", True):
            try:
                import blf

                fontid = 0
                blf.size(fontid, 12.0)
                show_n = min(len(entries), 40)
                order = np.argsort(-counts)[:show_n]
                for k in order:
                    if not visible[k]:
                        continue
                    c = _CAT_COLORS[cats[k]]
                    tx = float(px[k] + _CAT_SIZES[cats[k]] + 4.0)
                    ty = float(py[k] - 6.0)
                    txt = f"{int(counts[k])}"
                    # 黑描边（四个方向各偏 1px），保证在任何底色上都读得清
                    blf.color(fontid, 0.0, 0.0, 0.0, 0.85)
                    for ox, oy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                        blf.position(fontid, tx + ox, ty + oy, 0.0)
                        blf.draw(fontid, txt)
                    blf.color(fontid, c[0], c[1], c[2], 1.0)
                    blf.position(fontid, tx, ty, 0.0)
                    blf.draw(fontid, txt)
            except Exception:
                pass

        gpu.state.depth_test_set("LESS_EQUAL")
        gpu.state.blend_set("NONE")
        gpu.matrix.pop()
    except Exception as exc:
        _log(f"overlay draw failed: {exc}")


def _ensure_overlay():
    global _OVERLAY_HANDLE
    if _OVERLAY_HANDLE is None:
        _OVERLAY_HANDLE = bpy.types.SpaceView3D.draw_handler_add(
            _draw_overlay, (), "WINDOW", "POST_PIXEL"
        )
        _log("overlay handler registered")


def _remove_overlay():
    global _OVERLAY_HANDLE
    if _OVERLAY_HANDLE is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(_OVERLAY_HANDLE, "WINDOW")
        except Exception:
            pass
        _OVERLAY_HANDLE = None
        _log("overlay handler removed")


# ---------------------------------------------------------------------------
# 属性
# ---------------------------------------------------------------------------

class VOI_ClusterItem(PropertyGroup):
    count: IntProperty(name="顶点数", default=0)
    location: FloatVectorProperty(name="位置", size=3, subtype="TRANSLATION")
    obj_names: StringProperty(name="对象")
    members_note: StringProperty(name="跨对象")


def _on_enabled(self, context):
    _tag_redraw()


def _on_overlay_toggle(self, context):
    if self.voi_show_overlay:
        _ensure_overlay()
    _tag_redraw()


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------

class VOI_OT_scan(Operator):
    """扫描网格中重合 / 近重合的顶点簇"""

    bl_idname = "voi.scan"
    bl_label = "扫描重合顶点"
    bl_options = {"REGISTER", "UNDO"}

    scope: EnumProperty(
        name="范围",
        default="PANEL",
        items=(
            ("PANEL", "跟随面板", "用侧栏里选的范围"),
            ("ACTIVE", "激活对象", ""),
            ("SELECTED", "选中对象", ""),
            ("VISIBLE", "可见对象", ""),
            ("ALL", "全部对象", ""),
        ),
    )
    eps: FloatProperty(name="容差覆盖", default=-1.0, min=-1.0, precision=6)

    def execute(self, context):
        scene = context.scene
        t0 = time.time()

        scope = self.scope if self.scope != "PANEL" else scene.voi_scope
        eps = self.eps if self.eps >= 0.0 else scene.voi_eps

        objs, notes = _collect_objects(
            context,
            scope,
            scene.voi_include_hidden,
            scene.voi_skip_linked,
        )
        for n in notes:
            _log(n)

        if not objs:
            self.report({"WARNING"}, "范围内没有可扫描的网格对象")
            _RESULTS.clear()
            scene.voi_results.clear()
            scene.voi_stats = "没有可扫描的网格"
            return {"CANCELLED"}

        depsgraph = context.evaluated_depsgraph_get()
        coords_list = []
        for ob in objs:
            try:
                coords_list.append(
                    _object_coords(ob, depsgraph, scene.voi_use_evaluated, True)
                )
            except Exception as exc:
                _log(f"读取 {ob.name} 失败: {exc}")
                coords_list.append(np.empty((0, 3), dtype=np.float64))

        total = sum(len(c) for c in coords_list)
        if total < 2:
            self.report({"INFO"}, "顶点太少，无需排查")
            scene.voi_stats = "顶点太少"
            return {"CANCELLED"}

        if not scene.voi_cross_object:
            all_groups = []
            probe = 0
            for co in coords_list:
                if len(co) > 1:
                    for g in _find_groups(co, eps):
                        all_groups.append([probe + i for i in g])
                probe += len(co)
            groups = all_groups
        else:
            merged = np.concatenate(coords_list, axis=0)
            groups = _find_groups(merged, eps)

        min_c = max(2, scene.voi_min_count)
        groups = [g for g in groups if len(g) >= min_c]

        if not groups:
            _RESULTS.clear()
            scene.voi_results.clear()
            scene.voi_stats = f"扫了 {total} 个顶点，没有重合 ✅"
            _tag_redraw()
            self.report({"INFO"}, f"扫描 {total} 个顶点，未发现重合")
            return {"FINISHED"}

        entries = _store_results(scene, objs, coords_list, groups, eps)

        redundant = sum(e["count"] - 1 for e in entries)
        biggest = entries[0]["count"]
        per_obj = {}
        for e in entries:
            for on in e["objects"]:
                per_obj[on] = per_obj.get(on, 0) + 1
        worst = max(per_obj.items(), key=lambda kv: kv[1]) if per_obj else ("-", 0)

        dt = time.time() - t0
        scene.voi_stats = (
            f"{total} 顶点 / {len(entries)} 处重合 / 冗余 {redundant} / "
            f"最大 {biggest}×　最糟: {worst[0]}({worst[1]}处)"
        )

        if scene.voi_show_overlay:
            _ensure_overlay()
        _tag_redraw()

        self.report(
            {"INFO"},
            f"{dt:.2f}s · 找到 {len(entries)} 处重合，共 {redundant} 个冗余顶点",
        )
        _log(scene.voi_stats)
        return {"FINISHED"}


class VOI_OT_clear(Operator):
    """清除扫描结果与视口标记"""

    bl_idname = "voi.clear"
    bl_label = "清除结果"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        global _RESULTS
        _RESULTS = {}
        context.scene.voi_results.clear()
        context.scene.voi_active_index = -1
        context.scene.voi_stats = "已清除"
        for ob in list(bpy.data.objects):
            if ob.name.startswith("VOI_Markers"):
                bpy.data.objects.remove(ob, do_unlink=True)
        _tag_redraw()
        return {"FINISHED"}


class VOI_OT_focus(Operator):
    """把视口移到选中的重合簇（3D 光标 + 居中）"""

    bl_idname = "voi.focus"
    bl_label = "定位到该处"
    bl_options = {"REGISTER", "UNDO"}

    index: IntProperty(name="簇索引", default=-1)

    def execute(self, context):
        scene = context.scene
        idx = self.index if self.index >= 0 else scene.voi_active_index
        ents = _entries()
        if not (0 <= idx < len(ents)):
            self.report({"WARNING"}, "没有可定位的结果")
            return {"CANCELLED"}
        scene.voi_active_index = idx
        loc = Vector(ents[idx]["location"])

        scene.cursor.location = loc
        screen = getattr(context, "screen", None)
        if screen:
            for area in screen.areas:
                if area.type != "VIEW_3D":
                    continue
                with context.temp_override(area=area):
                    try:
                        bpy.ops.view3d.view_center_cursor(zoom=False)
                    except Exception:
                        pass
        _tag_redraw()
        return {"FINISHED"}


class VOI_OT_select_cluster(Operator):
    """选中当前簇的全部顶点（跨对象）"""

    bl_idname = "voi.select_cluster"
    bl_label = "选中这些顶点"
    bl_options = {"REGISTER", "UNDO"}

    index: IntProperty(name="簇索引", default=-1)

    def execute(self, context):
        scene = context.scene
        idx = self.index if self.index >= 0 else scene.voi_active_index
        ents = _entries()
        if not (0 <= idx < len(ents)):
            self.report({"WARNING"}, "没有可操作的簇")
            return {"CANCELLED"}
        entry = ents[idx]

        per_obj = {}
        for oname, vidx in entry["members"]:
            per_obj.setdefault(oname, []).append(vidx)

        for ob in context.view_layer.objects:
            ob.select_set(False)
        _clear_vertex_selection(context)
        first = None
        for oname, idxs in per_obj.items():
            ob = bpy.data.objects.get(oname)
            if ob is None or ob.type != "MESH":
                continue
            n = len(ob.data.vertices)
            mask = np.zeros(n, dtype=bool)
            valid = [i for i in idxs if 0 <= i < n]
            mask[valid] = True
            ob.data.vertices.foreach_set("select", mask)
            ob.data.update()
            ob.select_set(True)
            if first is None:
                first = ob
        if first:
            context.view_layer.objects.active = first
        self.report({"INFO"}, f"已选中 {entry['count']} 个顶点（{len(per_obj)} 个对象）")
        _tag_redraw()
        return {"FINISHED"}


class VOI_OT_select_redundant(Operator):
    """每个重合簇保留 1 个顶点，选中其余多余顶点"""

    bl_idname = "voi.select_redundant"
    bl_label = "选中冗余顶点"
    bl_options = {"REGISTER", "UNDO"}

    keep_lowest: BoolProperty(
        name="保留索引最小者",
        default=True,
        description="关掉则保留每个对象里索引最大的那个",
    )

    def execute(self, context):
        ents = _entries()
        if not ents:
            self.report({"WARNING"}, "先扫描一次")
            return {"CANCELLED"}

        per_obj = {}
        for entry in ents:
            by_obj = {}
            for oname, vidx in entry["members"]:
                by_obj.setdefault(oname, []).append(vidx)
            for oname, idxs in by_obj.items():
                if len(idxs) < 2:
                    continue
                idxs = sorted(idxs)
                drop = idxs[1:] if self.keep_lowest else idxs[:-1]
                per_obj.setdefault(oname, set()).update(drop)

        if not per_obj:
            self.report({"INFO"}, "没有冗余顶点")
            return {"CANCELLED"}

        for ob in context.view_layer.objects:
            ob.select_set(False)
        _clear_vertex_selection(context)
        total = 0
        first = None
        for oname, drop in per_obj.items():
            ob = bpy.data.objects.get(oname)
            if ob is None or ob.type != "MESH":
                continue
            n = len(ob.data.vertices)
            mask = np.zeros(n, dtype=bool)
            valid = [i for i in drop if 0 <= i < n]
            mask[valid] = True
            ob.data.vertices.foreach_set("select", mask)
            ob.data.update()
            ob.select_set(True)
            total += len(valid)
            if first is None:
                first = ob
        if first:
            context.view_layer.objects.active = first
        self.report({"INFO"}, f"已选中 {total} 个冗余顶点，可直接 X 删除或按容差合并")
        _tag_redraw()
        return {"FINISHED"}


class VOI_OT_merge(Operator):
    """按当前容差合并重合顶点（bmesh remove_doubles）"""

    bl_idname = "voi.merge"
    bl_label = "按容差合并"
    bl_options = {"REGISTER", "UNDO"}

    scope: EnumProperty(
        name="范围",
        items=(
            ("CLUSTER", "仅当前簇", "只合并选中的那一簇"),
            ("ALL", "全部命中对象", "对扫描到的所有对象按容差合并"),
        ),
        default="CLUSTER",
    )
    index: IntProperty(name="簇索引", default=-1)

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def execute(self, context):
        scene = context.scene
        eps = max(0.0, scene.voi_eps)
        dist = eps if eps > 0.0 else 1e-6

        if self.scope == "CLUSTER":
            ents = _entries()
            idx = self.index if self.index >= 0 else scene.voi_active_index
            if not (0 <= idx < len(ents)):
                self.report({"WARNING"}, "没有可合并的簇")
                return {"CANCELLED"}
            targets = {}
            for oname, vidx in ents[idx]["members"]:
                targets.setdefault(oname, set()).add(vidx)
        else:
            res = _RESULTS
            if not res:
                self.report({"WARNING"}, "先扫描一次")
                return {"CANCELLED"}
            targets = {}
            for entry in res["entries"]:
                for oname, vidx in entry["members"]:
                    targets.setdefault(oname, set()).add(vidx)

        merged = 0
        touched = 0
        for oname, idxs in targets.items():
            ob = bpy.data.objects.get(oname)
            if ob is None or ob.type != "MESH":
                continue
            me = ob.data
            bm = bmesh.new()
            bm.from_mesh(me)
            bm.verts.ensure_lookup_table()
            vs = [bm.verts[i] for i in idxs if 0 <= i < len(bm.verts)]
            if len(vs) < 2:
                bm.free()
                continue
            before = len(bm.verts)
            bmesh.ops.remove_doubles(bm, verts=vs, dist=dist)
            after = len(bm.verts)
            merged += before - after
            bm.to_mesh(me)
            bm.free()
            me.update()
            touched += 1

        scene.voi_stats = f"合并完成：{touched} 个对象，移除 {merged} 个重复顶点"
        _RESULTS.clear()
        scene.voi_results.clear()
        _tag_redraw()
        self.report({"INFO"}, scene.voi_stats)
        return {"FINISHED"}

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)


class VOI_OT_cycle(Operator):
    """跳到下一个重合热点（按数量从大到小循环）"""

    bl_idname = "voi.cycle"
    bl_label = "下一个热点"
    bl_options = {"REGISTER", "UNDO"}

    direction: IntProperty(name="方向", default=1)

    def execute(self, context):
        scene = context.scene
        n = len(scene.voi_results)
        if n == 0:
            self.report({"WARNING"}, "先扫描一次")
            return {"CANCELLED"}
        idx = (scene.voi_active_index + self.direction) % n
        scene.voi_active_index = idx
        return bpy.ops.voi.focus(index=idx)


class VOI_OT_make_markers(Operator):
    """生成一个临时点云对象，把重合位置摆成标记点"""

    bl_idname = "voi.make_markers"
    bl_label = "生成标记点对象"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        ents = _entries()
        if not ents:
            self.report({"WARNING"}, "先扫描一次")
            return {"CANCELLED"}

        name = "VOI_Markers"
        old = bpy.data.objects.get(name)
        if old:
            bpy.data.objects.remove(old, do_unlink=True)

        me = bpy.data.meshes.new(name)
        verts = [tuple(e["location"]) for e in ents]
        me.from_pydata(verts, [], [])
        me.update()

        ob = bpy.data.objects.new(name, me)
        context.collection.objects.link(ob)

        attr = me.color_attributes.new(name="voi", type="FLOAT_COLOR", domain="POINT")
        for i, e in enumerate(ents):
            attr.data[i].color = _CAT_COLORS[_cat_of(e["count"])]

        mat = bpy.data.materials.get("VOI_MarkerMat")
        if mat is None:
            mat = bpy.data.materials.new("VOI_MarkerMat")
            mat.use_nodes = True
            nt = mat.node_tree
            nt.nodes.clear()
            out = nt.nodes.new("ShaderNodeOutputMaterial")
            bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
            attr_node = nt.nodes.new("ShaderNodeVertexColor")
            attr_node.layer_name = "voi"
            nt.links.new(attr_node.outputs["Color"], bsdf.inputs["Base Color"])
            nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
        me.materials.append(mat)

        ob.show_in_front = True
        self.report({"INFO"}, f"已生成 {name}（{len(verts)} 个标记点）")
        return {"FINISHED"}


class VOI_OT_export_csv(Operator):
    """把扫描结果导出成 CSV 报表"""

    bl_idname = "voi.export_csv"
    bl_label = "导出 CSV"
    bl_options = {"REGISTER"}

    filepath: StringProperty(subtype="FILE_PATH")
    filter_glob: StringProperty(default="*.csv", options={"HIDDEN"})

    def invoke(self, context, event):
        if not self.filepath:
            base = bpy.path.abspath("//") or os.path.expanduser("~")
            self.filepath = os.path.join(base, "vertex_overlap_report.csv")
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        ents = _entries()
        if not ents:
            self.report({"WARNING"}, "先扫描一次")
            return {"CANCELLED"}
        path = bpy.path.ensure_ext(self.filepath, ".csv")
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as fh:
                w = csv.writer(fh)
                w.writerow(["rank", "count", "x", "y", "z", "objects", "object_count"])
                for i, e in enumerate(ents, 1):
                    w.writerow(
                        [
                            i,
                            e["count"],
                            f"{e['location'][0]:.6f}",
                            f"{e['location'][1]:.6f}",
                            f"{e['location'][2]:.6f}",
                            ";".join(e["objects"]),
                            len(e["objects"]),
                        ]
                    )
        except Exception as exc:
            self.report({"ERROR"}, f"写文件失败: {exc}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"已导出 {len(ents)} 行 -> {path}")
        _log(f"CSV -> {path}")
        return {"FINISHED"}


class VOI_OT_quick_merge(Operator):
    """一键把所有网格里的重合顶点焊掉（不用先扫描）"""

    bl_idname = "voi.quick_merge"
    bl_label = "快捷合并全部重合"
    bl_options = {"REGISTER", "UNDO"}

    scope: EnumProperty(
        name="范围",
        default="PANEL",
        items=(
            ("PANEL", "跟随面板", "用侧栏里选的范围"),
            ("ACTIVE", "激活对象", ""),
            ("SELECTED", "选中对象", ""),
            ("VISIBLE", "可见对象", ""),
            ("ALL", "全部对象", ""),
        ),
    )
    eps: FloatProperty(name="容差覆盖", default=-1.0, min=-1.0, precision=6)

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def execute(self, context):
        scene = context.scene
        scope = self.scope if self.scope != "PANEL" else scene.voi_scope
        eps = self.eps if self.eps >= 0.0 else scene.voi_eps
        dist = eps if eps > 0.0 else 1e-6

        objs, _notes = _collect_objects(
            context, scope, scene.voi_include_hidden, scene.voi_skip_linked
        )
        if not objs:
            self.report({"WARNING"}, "范围内没有网格")
            return {"CANCELLED"}

        t0 = time.time()
        before_total = sum(len(o.data.vertices) for o in objs)
        removed = 0
        touched = 0

        for ob in objs:
            me = ob.data
            before = len(me.vertices)
            if before < 2:
                continue
            bm = bmesh.new()
            bm.from_mesh(me)
            bm.verts.ensure_lookup_table()
            bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=dist)
            bm.to_mesh(me)
            bm.free()
            me.update()
            n = before - len(me.vertices)
            if n:
                removed += n
                touched += 1

        after_total = sum(len(o.data.vertices) for o in objs)
        scene.voi_stats = (
            f"快捷合并：{touched} 个对象，移除 {removed} 个重复顶点"
            f"（{before_total} -> {after_total}）"
        )
        _RESULTS.clear()
        scene.voi_results.clear()
        scene.voi_active_index = -1
        _tag_redraw()
        self.report(
            {"INFO"},
            f"{time.time() - t0:.2f}s · 合并 {touched} 个对象，移除 {removed} 个顶点",
        )
        return {"FINISHED"}

    def invoke(self, context, event):
        scene = context.scene
        scope = self.scope if self.scope != "PANEL" else scene.voi_scope
        eps = self.eps if self.eps >= 0.0 else scene.voi_eps
        objs, _ = _collect_objects(
            context, scope, scene.voi_include_hidden, scene.voi_skip_linked
        )
        total = sum(len(o.data.vertices) for o in objs)
        scene.voi_stats = (
            f"准备合并：{len(objs)} 个对象 / {total} 个顶点，容差 {eps:g}"
        )
        return context.window_manager.invoke_confirm(self, event)


class VOI_OT_toggle_overlay(Operator):
    """开关视口里的重合点高亮"""

    bl_idname = "voi.toggle_overlay"
    bl_label = "高亮开关"

    def execute(self, context):
        s = context.scene
        s.voi_show_overlay = not s.voi_show_overlay
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

class VOI_UL_clusters(UIList):
    def draw_item(self, context, layout, data, item, icon, active_data,
                  active_propname, index):
        cat = _cat_of(item.count)
        icons = ("LAYER_USED", "INFO", "ERROR", "CANCEL")
        row = layout.row(align=True)
        row.label(text=f"{item.count:>3}x", icon=icons[cat])
        sub = row.row(align=True)
        sub.scale_x = 0.85
        loc = item.location
        sub.label(text=f"{loc[0]:.3f} {loc[1]:.3f} {loc[2]:.3f}")
        row.label(text=item.obj_names)


class VOI_PT_main(Panel):
    bl_label = "顶点重合排查"
    bl_idname = "VOI_PT_main"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = _CATEGORY

    def draw_header(self, context):
        on = context.scene.voi_enabled
        self.layout.label(text="", icon="MESH_DATA" if on else "HIDE_ON")

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        on = scene.voi_enabled

        # ---- 顶部：总开关 + 显示开关 ----
        top = layout.box()
        row = top.row(align=True)
        row.scale_y = 1.45
        row.prop(
            scene, "voi_enabled", text="插件启用", toggle=True,
            icon="CHECKBOX_HLT" if on else "CHECKBOX_DEHLT",
        )
        sub = top.row(align=True)
        sub.scale_y = 1.1
        sub.prop(
            scene, "voi_show_overlay", text="视口高亮", toggle=True,
            icon="HIDE_OFF" if scene.voi_show_overlay else "HIDE_ON",
        )
        sub.prop(scene, "voi_show_labels", text="数字", toggle=True)

        if not on:
            note = layout.box()
            note.label(text="插件已关闭", icon="INFO")
            note.label(text="视口不再绘制标记，扫描结果仍保留")
            note.label(text="重新打开开关即可恢复")
            return

        col = layout.column(align=True)

        box = col.box()
        box.label(text="扫描设置", icon="SETTINGS")
        col2 = box.column(align=True)
        col2.prop(scene, "voi_scope", text="范围")
        col2.prop(scene, "voi_eps", text="容差")
        row = col2.row(align=True)
        row.prop(scene, "voi_cross_object", toggle=True, text="跨对象")
        row.prop(scene, "voi_skip_linked", toggle=True, text="去重共用")
        row = col2.row(align=True)
        row.prop(scene, "voi_include_hidden", toggle=True, text="含隐藏")
        row.prop(scene, "voi_use_evaluated", toggle=True, text="含修改器")
        row = col2.row(align=True)
        row.prop(scene, "voi_min_count", text="最小簇")
        row.prop(scene, "voi_max_report", text="最多列")

        col.separator()
        r = col.row(align=True)
        r.scale_y = 1.5
        r.operator("voi.scan", icon="VIEWZOOM")
        r.operator("voi.clear", text="", icon="X")

        # ---- 快捷合并：不用先扫描 ----
        r = col.row(align=True)
        r.scale_y = 1.4
        r.operator("voi.quick_merge", icon="AUTOMERGE_ON")

        if scene.voi_stats:
            box = col.box()
            box.label(text=scene.voi_stats, icon="INFO")

        n = len(scene.voi_results)
        if n:
            col.separator()
            col.label(text=f"重合热点（{n} 处，按数量排序）", icon="SORT_DESC")
            col.template_list(
                "VOI_UL_clusters", "",
                scene, "voi_results",
                scene, "voi_active_index",
                rows=6,
            )
            r = col.row(align=True)
            r.operator("voi.cycle", text="< 上一个", icon="TRIA_LEFT").direction = -1
            r.operator("voi.cycle", text="下一个 >", icon="TRIA_RIGHT").direction = 1
            r = col.row(align=True)
            r.operator("voi.focus", text="定位", icon="ZOOM_IN")
            r.operator("voi.select_cluster", text="选中", icon="RESTRICT_SELECT_OFF")
            col.operator("voi.select_redundant", icon="DUPLICATE")

            col.separator()
            box = col.box()
            box.label(text="修复", icon="TOOL_SETTINGS")
            box.operator("voi.merge", text="合并当前簇…").scope = "CLUSTER"
            box.operator("voi.merge", text="全部按容差合并…").scope = "ALL"

            col.separator()
            r = col.row(align=True)
            r.operator("voi.make_markers", text="标记点", icon="POINTCLOUD_DATA")
            r.operator("voi.export_csv", text="CSV", icon="EXPORT")


class VOI_PT_help(Panel):
    bl_label = "怎么读这份报告"
    bl_idname = "VOI_PT_help"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = _CATEGORY
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        col = layout.column(align=True)
        col.scale_y = 0.85
        col.label(text="绿 2x   轻微，常见于三角化拆点", icon="LAYER_USED")
        col.label(text="黄 3-4x 该合并", icon="INFO")
        col.label(text="橙 5-9x 布尔/镜像残留", icon="ERROR")
        col.label(text="红 10x+ 结构性错误", icon="CANCEL")
        col.separator()
        col.label(text="容差 0 = 只抓完全同位", icon="DOT")
        col.label(text="容差 1e-4 ≈ 0.1mm（米制）", icon="DOT")
        col.label(text="跨对象 = 抓贴面穿插", icon="DOT")
        col.separator()
        col.label(text="1. 扫描 -> 看列表", icon="FORWARD")
        col.label(text="2. 点行 -> 定位 / 选中", icon="FORWARD")
        col.label(text="3. 选中冗余 -> X 删除或合并", icon="FORWARD")


# ---------------------------------------------------------------------------
# 注册
# ---------------------------------------------------------------------------

_classes = (
    VOI_ClusterItem,
    VOI_UL_clusters,
    VOI_OT_scan,
    VOI_OT_clear,
    VOI_OT_focus,
    VOI_OT_select_cluster,
    VOI_OT_select_redundant,
    VOI_OT_merge,
    VOI_OT_cycle,
    VOI_OT_make_markers,
    VOI_OT_export_csv,
    VOI_OT_toggle_overlay,
    VOI_OT_quick_merge,
    VOI_PT_main,
    VOI_PT_help,
)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)

    s = bpy.types.Scene
    s.voi_scope = EnumProperty(
        name="范围",
        items=(
            ("ACTIVE", "激活对象", "只查当前激活的网格"),
            ("SELECTED", "选中对象", "查所有选中的网格"),
            ("VISIBLE", "可见对象", "当前视图层里可见的网格"),
            ("ALL", "全部对象", "文件里所有网格，含其他集合"),
        ),
        default="SELECTED",
    )
    s.voi_eps = FloatProperty(
        name="容差",
        description="两点距离小于等于它就视为重合。0 = 只抓完全相同的位置",
        default=0.0,
        min=0.0,
        soft_max=0.01,
        precision=6,
        step=0.01,
        subtype="DISTANCE",
    )
    s.voi_cross_object = BoolProperty(
        name="跨对象",
        default=False,
        description="把不同对象之间贴在一起/穿插的顶点也算重合",
    )
    s.voi_skip_linked = BoolProperty(
        name="去重共用",
        default=True,
        description="多个对象共用同一份网格数据时只扫一次，避免重复计数",
    )
    s.voi_include_hidden = BoolProperty(name="含隐藏", default=False)
    s.voi_use_evaluated = BoolProperty(
        name="含修改器",
        default=False,
        description="按修改器（布尔/镜像/阵列）之后的结果扫描",
    )
    s.voi_min_count = IntProperty(name="最小簇", default=2, min=2, max=1000)
    s.voi_max_report = IntProperty(name="最多列", default=500, min=10, max=100000)
    s.voi_enabled = BoolProperty(
        name="启用插件",
        default=True,
        description="关掉后视口不再绘制重合标记，面板只剩开关",
        update=_on_enabled,
    )
    s.voi_show_overlay = BoolProperty(
        name="视口高亮", default=True, update=_on_overlay_toggle
    )
    s.voi_show_labels = BoolProperty(name="数字标签", default=True)
    s.voi_stats = StringProperty(name="统计", default="")
    s.voi_results = CollectionProperty(type=VOI_ClusterItem)
    s.voi_active_index = IntProperty(name="当前簇", default=-1)

    # 注意：addon 加载时 context 是受限的（_RestrictContext），没有 .scene。
    # overlay 改成懒注册，扫描时或用户打开开关时再挂 handler。
    try:
        scene = bpy.context.scene
        if scene is not None and scene.voi_show_overlay:
            _ensure_overlay()
    except Exception:
        pass

    _log(f"registered v{'.'.join(map(str, bl_info['version']))}")


def unregister():
    _remove_overlay()
    s = bpy.types.Scene
    for prop in (
        "voi_scope", "voi_eps", "voi_cross_object", "voi_skip_linked",
        "voi_include_hidden", "voi_use_evaluated", "voi_min_count",
        "voi_max_report", "voi_enabled", "voi_show_overlay", "voi_show_labels",
        "voi_stats",
        "voi_results", "voi_active_index",
    ):
        if hasattr(s, prop):
            delattr(s, prop)
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
    _log("unregistered")


if __name__ == "__main__":
    register()
