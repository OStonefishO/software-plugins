# SPDX-License-Identifier: GPL-3.0-or-later
"""
Weight Sanitizer / 权重净化器
==============================

解决什么问题
------------
绑骨之后摆姿势，发现"不相干的部位被带着飞"：

    * 抬左手，右边肩膀也跟着动
    * 弯一条腿，另一条腿被扯过去
    * 转头的时候胸口塌一块
    * 整个身体像被一张网连在一起，动哪儿都牵着别的地方

根子都在顶点权重上：一个顶点被明显不相关的骨骼影响了。
常见来源是自动权重（Automatic Weights）在近邻块之间串了、权重转移
贴错了源、合并顶点后顶点组没同步、或者从别的模型套权重。

这个插件做什么
--------------
1. **体检**：把每个顶点到每根骨骼（骨段，不是骨头原点）的距离算出来，
   对照它当前的权重，找出四类问题：
     远距污染   离这根骨头很远，却还挂着权重
     超限影响   一个顶点被太多根骨骼影响
     权重和异常 权重加起来不等于 1（会塌陷或膨胀）
     零权重     完全没被任何骨骼影响（摆姿势时它不动）
2. **重刷**：三种修法，从保守到激进
     清理远端   保留原权重，只砍掉离得远的影响，再归一化
     刚性重刷   每个顶点只认最近的那一根骨骼，权重 1.0（适合分块硬表面）
     平滑重刷   最近的 K 根按距离衰减分配权重（适合有机体、连续网格）
3. **可回退**：重刷前自动快照原权重，一键还原

安装：Edit > Preferences > Add-ons > Install from Disk... 选本文件
入口：3D 视图右侧栏 N > 「权重净化」
"""

bl_info = {
    "name": "Weight Sanitizer (权重净化器)",
    "author": "Xs",
    "version": (1, 0, 0),
    "blender": (4, 0, 0),
    "location": "View3D > Sidebar(N) > 权重净化",
    "description": "检测顶点权重里的远距污染/超限/零权重，并按距离自动重刷，杜绝不相干部位被带着飞",
    "category": "Rigging",
}

import time

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    IntProperty,
    StringProperty,
)
from bpy.types import Operator, Panel, PropertyGroup, UIList

try:
    import numpy as np
    _HAS_NUMPY = True
except Exception:
    _HAS_NUMPY = False

_CATEGORY = "权重净化"
_MARKER_NAME = "WS_ProblemPoints"

# 内存快照： {obj_name: {vert_index: {group_name: weight}}}
_SNAPSHOT = {}
# 上次检测结果： {"obj": name, "dist": (M,B), "bones": [...], "flags": {...}}
_REPORT = {}


def _log(msg):
    print(f"[WS] {msg}")


def _tag_redraw():
    wm = bpy.context.window_manager
    if not wm:
        return
    for win in wm.windows:
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


# ---------------------------------------------------------------------------
# 骨架 / 几何
# ---------------------------------------------------------------------------

def _armature_of(ob):
    for m in ob.modifiers:
        if m.type == "ARMATURE" and m.object:
            return m.object
    if ob.parent and ob.parent.type == "ARMATURE":
        return ob.parent
    return None


def _deform_bones(arm):
    """只取参与变形的骨骼（use_deform）"""
    return [b for b in arm.data.bones if b.use_deform]


def _bone_segments(arm):
    """[(name, head_world(3,), tail_world(3,)), ...]"""
    mw = arm.matrix_world
    out = []
    for b in _deform_bones(arm):
        head = mw @ b.head_local
        tail = mw @ b.tail_local
        out.append((b.name, np.array(head, dtype=np.float64),
                    np.array(tail, dtype=np.float64)))
    return out


def _world_coords(ob):
    me = ob.data
    n = len(me.vertices)
    if n == 0:
        return np.empty((0, 3), dtype=np.float64)
    buf = np.empty(n * 3, dtype=np.float32)
    me.vertices.foreach_get("co", buf)
    co = buf.reshape(n, 3).astype(np.float64)
    mw = np.array(ob.matrix_world, dtype=np.float64)
    return co @ mw[:3, :3].T + mw[:3, 3]


def _seg_dist(P, a, b):
    """点集 P (M,3) 到线段 ab 的距离 (M,)"""
    ab = b - a
    denom = float(ab @ ab)
    if denom < 1e-12:
        return np.linalg.norm(P - a, axis=1)
    t = np.clip(((P - a) @ ab) / denom, 0.0, 1.0)
    proj = a[None, :] + t[:, None] * ab[None, :]
    return np.linalg.norm(P - proj, axis=1)


def _dist_matrix(coords, segments):
    """(M, B) 距离矩阵"""
    m = len(coords)
    b = len(segments)
    d = np.empty((m, b), dtype=np.float64)
    for i, (_name, head, tail) in enumerate(segments):
        d[:, i] = _seg_dist(coords, head, tail)
    return d


# ---------------------------------------------------------------------------
# 权重读写
# ---------------------------------------------------------------------------

def _read_weights(ob, bone_names):
    """返回 (M, B) 权重矩阵，只含 bone_names 里的组"""
    n = len(ob.data.vertices)
    b = len(bone_names)
    w = np.zeros((n, b), dtype=np.float64)
    col = {name: i for i, name in enumerate(bone_names)}

    gidx = {}
    for g in ob.vertex_groups:
        if g.name in col:
            gidx[g.index] = col[g.name]

    if not gidx:
        return w

    for v in ob.data.vertices:
        for g in v.groups:
            c = gidx.get(g.group)
            if c is not None:
                w[v.index, c] = g.weight
    return w


def _ensure_group(ob, name):
    g = ob.vertex_groups.get(name)
    if g is None:
        g = ob.vertex_groups.new(name=name)
    return g


def _write_weights(ob, bone_names, W, tol=0.01, unassign_others=True):
    """把 (M, B) 权重矩阵写回顶点组。

    权重会被量化到 tol 精度再按桶批量写，避免逐顶点调用。
    """
    n = len(ob.data.vertices)
    all_idx = list(range(n))

    # 先清空所有相关组（含不在本次列表里的骨骼组）
    keep = set(bone_names)
    for g in list(ob.vertex_groups):
        if unassign_others or g.name in keep:
            g.remove(all_idx)

    levels = max(1, int(round(1.0 / max(tol, 1e-4))))
    written = 0
    for j, name in enumerate(bone_names):
        colw = W[:, j]
        mask = colw > 1e-6
        if not mask.any():
            continue
        g = _ensure_group(ob, name)
        q = np.round(colw[mask] * levels).astype(np.int32)
        idxs = np.nonzero(mask)[0]
        for qv in np.unique(q):
            bucket = idxs[q == qv]
            if len(bucket) == 0:
                continue
            g.add(bucket.tolist(), float(qv) / levels, "REPLACE")
            written += len(bucket)
    return written


def _snapshot(ob, bone_names):
    snap = {}
    for v in ob.data.vertices:
        d = {}
        for g in v.groups:
            if g.weight > 0.0:
                name = ob.vertex_groups[g.group].name
                d[name] = g.weight
        if d:
            snap[v.index] = d
    _SNAPSHOT[ob.name] = snap
    return len(snap)


# ---------------------------------------------------------------------------
# 分析
# ---------------------------------------------------------------------------

NOISE = 0   # 没问题
FAR = 1     # 远距污染
OVER = 2    # 影响数超限
SUM = 3     # 权重和异常
ZERO = 4    # 零权重


def _analyze(ob, arm, scene):
    segments = _bone_segments(arm)
    if not segments:
        return None
    names = [s[0] for s in segments]

    coords = _world_coords(ob)
    n = len(coords)
    if n == 0:
        return None

    dist = _dist_matrix(coords, segments)
    W = _read_weights(ob, names)

    nearest = dist.min(axis=1, keepdims=True)
    # 污染判据：有权重，但距离 > 最近骨骼距离 * ratio + margin
    ratio = max(1.0, scene.ws_far_ratio)
    margin = scene.ws_far_margin
    limit = nearest * ratio + margin

    far_mask = (W > 1e-4) & (dist > limit)
    far_count = far_mask.sum(axis=1)

    infl = (W > 1e-4).sum(axis=1)
    wsum = W.sum(axis=1)

    max_infl = scene.ws_max_infl
    flags = np.full(n, NOISE, dtype=np.int32)
    flags[infl > max_infl] = OVER
    flags[np.abs(wsum - 1.0) > 0.02] = SUM
    flags[infl == 0] = ZERO
    flags[far_count > 0] = FAR

    report = {
        "obj": ob.name,
        "arm": arm.name,
        "bones": names,
        "dist": dist,
        "W": W,
        "flags": flags,
        "counts": {
            "far": int((flags == FAR).sum()),
            "over": int((flags == OVER).sum()),
            "sum": int((flags == SUM).sum()),
            "zero": int((flags == ZERO).sum()),
            "total": int((flags != NOISE).sum()),
        },
        "worst": int(far_count.max()) if n else 0,
    }
    return report


# ---------------------------------------------------------------------------
# 修复
# ---------------------------------------------------------------------------

def _apply_rigid(ob, report):
    """每个顶点只认最近的一根骨骼"""
    dist = report["dist"]
    names = report["bones"]
    n = len(dist)
    nearest = np.argmin(dist, axis=1)
    W = np.zeros((len(names) and n, len(names)), dtype=np.float64)
    W[np.arange(n), nearest] = 1.0
    return _write_weights(ob, names, W)


def _apply_smooth(ob, report, k, sigma):
    """最近 K 根骨骼，按高斯衰减分配"""
    dist = report["dist"]
    names = report["bones"]
    n, b = dist.shape
    k = max(1, min(k, b))

    idx = np.argsort(dist, axis=1)[:, :k]
    dsel = np.take_along_axis(dist, idx, axis=1)

    if sigma <= 0:
        # 反距离加权（对近邻更敏感）
        w = 1.0 / (dsel + 1e-5) ** 2
    else:
        w = np.exp(-(dsel / sigma) ** 2)

    w /= w.sum(axis=1, keepdims=True)

    W = np.zeros((n, b), dtype=np.float64)
    rows = np.repeat(np.arange(n)[:, None], k, axis=1)
    W[rows, idx] = w
    return _write_weights(ob, names, W)


def _apply_clean(ob, report, k, ratio, margin):
    """保留原权重，只砍掉远距/超限的影响，再归一化"""
    dist = report["dist"]
    W = report["W"].copy()
    names = report["bones"]
    n, b = W.shape
    if n == 0:
        return 0

    nearest = dist.min(axis=1, keepdims=True)
    limit = nearest * max(1.0, ratio) + margin

    # 远距影响清零
    W[(W > 1e-4) & (dist > limit)] = 0.0

    # 只保留最近的 k 根（对还剩权重的顶点）
    if k < b:
        order = np.argsort(dist, axis=1)
        kill = order[:, k:]
        rows = np.repeat(np.arange(n)[:, None], kill.shape[1], axis=1)
        W[rows, kill] = 0.0

    # 归一化
    s = W.sum(axis=1, keepdims=True)
    dead = (s[:, 0] <= 1e-6)
    if dead.any():
        # 完全没有有效权重的顶点，退回最近骨骼
        nearest_idx = np.argmin(dist, axis=1)
        W[dead, :] = 0.0
        W[dead, nearest_idx[dead]] = 1.0
        s = W.sum(axis=1, keepdims=True)

    W /= np.maximum(s, 1e-9)
    return _write_weights(ob, names, W)


def _make_markers(ob, report, context):
    me_name = _MARKER_NAME
    old = bpy.data.objects.get(me_name)
    if old:
        bpy.data.objects.remove(old, do_unlink=True)

    flags = report["flags"]
    idx = np.nonzero(flags != NOISE)[0]
    if len(idx) == 0:
        return 0

    coords = _world_coords(ob)
    pts = coords[idx]
    me = bpy.data.meshes.new(me_name)
    me.from_pydata([tuple(p) for p in pts], [], [])
    me.update()
    myobj = bpy.data.objects.new(me_name, me)
    context.collection.objects.link(myobj)

    attr = me.color_attributes.new(name="ws", type="FLOAT_COLOR", domain="POINT")
    palette = {
        FAR: (1.0, 0.25, 0.15, 1.0),
        OVER: (1.0, 0.75, 0.10, 1.0),
        SUM: (0.20, 0.60, 1.0, 1.0),
        ZERO: (0.65, 0.15, 0.85, 1.0),
    }
    for k, vi in enumerate(idx):
        c = palette.get(int(flags[vi]), (1.0, 1.0, 1.0, 1.0))
        attr.data[k].color = c

    mat = bpy.data.materials.get("WS_MarkerMat")
    if mat is None:
        mat = bpy.data.materials.new("WS_MarkerMat")
        mat.use_nodes = True
        nt = mat.node_tree
        nt.nodes.clear()
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        vc = nt.nodes.new("ShaderNodeVertexColor")
        vc.layer_name = "ws"
        nt.links.new(vc.outputs["Color"], bsdf.inputs["Base Color"])
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    me.materials.append(mat)
    myobj.show_in_front = True
    return len(idx)


# ---------------------------------------------------------------------------
# 属性
# ---------------------------------------------------------------------------

class WS_IssueItem(PropertyGroup):
    kind: StringProperty(name="类型")
    count: IntProperty(name="数量", default=0)
    note: StringProperty(name="说明")


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------

class WS_OT_detect(Operator):
    """体检：找出远距污染 / 超限 / 权重和异常 / 零权重"""

    bl_idname = "ws.detect"
    bl_label = "检测权重"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        scene = context.scene
        ob = context.active_object
        if ob is None or ob.type != "MESH":
            self.report({"WARNING"}, "先选一个网格对象")
            return {"CANCELLED"}
        arm = _armature_of(ob)
        if arm is None:
            self.report({"WARNING"}, f"{ob.name} 上没有骨架修改器")
            return {"CANCELLED"}

        t0 = time.time()
        rep = _analyze(ob, arm, scene)
        if rep is None:
            self.report({"WARNING"}, "没有可变形骨骼或顶点")
            return {"CANCELLED"}

        global _REPORT
        _REPORT = rep

        scene.ws_issues.clear()
        c = rep["counts"]
        rows = (
            ("远距污染", c["far"], "离骨头很远却还挂着权重 —— 会被带着飞"),
            ("影响超限", c["over"], f"受影响骨骼超过 {scene.ws_max_infl} 根"),
            ("权重和异常", c["sum"], "加起来不等于 1，会出现塌陷或膨胀"),
            ("零权重", c["zero"], "完全不受骨骼影响，摆姿势时它不动"),
        )
        for kind, cnt, note in rows:
            it = scene.ws_issues.add()
            it.kind = kind
            it.count = cnt
            it.note = note

        scene.ws_stats = (
            f"{ob.name} / {len(rep['bones'])} 根骨骼："
            f"问题顶点 {c['total']} / {len(rep['flags'])}，"
            f"最严重的一个顶点被 {rep['worst']} 根多余骨骼拖着"
        )
        if scene.ws_show_markers:
            n = _make_markers(ob, rep, context)
            _log(f"markers: {n}")
        _tag_redraw()
        self.report({"INFO"}, f"{time.time() - t0:.2f}s · {scene.ws_stats}")
        return {"FINISHED"}


class WS_OT_clean(Operator):
    """保守修复：保留原权重，砍掉远距 / 超限影响，再归一化"""

    bl_idname = "ws.clean"
    bl_label = "清理远端"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def execute(self, context):
        scene = context.scene
        rep = _REPORT
        ob = bpy.data.objects.get(rep.get("obj", "")) if rep else None
        if ob is None:
            self.report({"WARNING"}, "先后点一下「检测权重」")
            return {"CANCELLED"}

        _snapshot(ob, rep["bones"])
        n = _apply_clean(ob, rep, scene.ws_keep_infl, scene.ws_far_ratio, scene.ws_far_margin)
        scene.ws_stats = f"已清理 {ob.name}：重写 {n} 个权重（原权重已快照）"
        _after_fix(context, ob)
        self.report({"INFO"}, scene.ws_stats)
        return {"FINISHED"}

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)


class WS_OT_rebuild_rigid(Operator):
    """激进修复：每个顶点只认最近的一根骨骼，权重 1.0"""

    bl_idname = "ws.rebuild_rigid"
    bl_label = "重刷：刚性"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def execute(self, context):
        scene = context.scene
        rep = _REPORT
        ob = bpy.data.objects.get(rep.get("obj", "")) if rep else None
        if ob is None:
            self.report({"WARNING"}, "先后点一下「检测权重」")
            return {"CANCELLED"}

        _snapshot(ob, rep["bones"])
        n = _apply_rigid(ob, rep)
        scene.ws_stats = f"已按最近骨骼重刷 {ob.name}：{n} 个权重（原权重已快照）"
        _after_fix(context, ob)
        self.report({"INFO"}, scene.ws_stats)
        return {"FINISHED"}

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)


class WS_OT_rebuild_smooth(Operator):
    """温和修复：最近 K 根骨骼按距离衰减分配权重"""

    bl_idname = "ws.rebuild_smooth"
    bl_label = "重刷：平滑"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def execute(self, context):
        scene = context.scene
        rep = _REPORT
        ob = bpy.data.objects.get(rep.get("obj", "")) if rep else None
        if ob is None:
            self.report({"WARNING"}, "先后点一下「检测权重」")
            return {"CANCELLED"}

        _snapshot(ob, rep["bones"])
        sigma = scene.ws_sigma
        if sigma <= 0:
            # 自动：取模型对角线的一小段
            diag = float(np.linalg.norm(
                np.max(_world_coords(ob), axis=0) - np.min(_world_coords(ob), axis=0)
            ))
            sigma = max(diag * 0.08, 1e-4)
        n = _apply_smooth(ob, rep, scene.ws_keep_infl, sigma)
        scene.ws_stats = (
            f"已平滑重刷 {ob.name}：{n} 个权重，sigma={sigma:.4g}（原权重已快照）"
        )
        _after_fix(context, ob)
        self.report({"INFO"}, scene.ws_stats)
        return {"FINISHED"}

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)


class WS_OT_restore(Operator):
    """把权重还原成上次重刷前的样子"""

    bl_idname = "ws.restore"
    bl_label = "还原权重"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        ob = context.active_object
        if ob is None or ob.name not in _SNAPSHOT:
            self.report({"WARNING"}, "没有可还原的快照")
            return {"CANCELLED"}

        snap = _SNAPSHOT[ob.name]
        all_idx = list(range(len(ob.data.vertices)))
        for g in list(ob.vertex_groups):
            g.remove(all_idx)

        buckets = {}
        for vi, d in snap.items():
            for name, w in d.items():
                buckets.setdefault(name, []).append((vi, w))

        for name, pairs in buckets.items():
            g = _ensure_group(ob, name)
            levels = max(1, int(round(1.0 / 0.01)))
            by_q = {}
            for vi, w in pairs:
                by_q.setdefault(int(round(w * levels)), []).append(vi)
            for q, idxs in by_q.items():
                g.add(idxs, q / levels, "REPLACE")

        context.scene.ws_stats = f"已还原 {ob.name} 的 {len(snap)} 个顶点权重"
        self.report({"INFO"}, context.scene.ws_stats)
        return {"FINISHED"}


class WS_OT_clear_markers(Operator):
    """删掉问题点云"""

    bl_idname = "ws.clear_markers"
    bl_label = "清除标记点"

    def execute(self, context):
        ob = bpy.data.objects.get(_MARKER_NAME)
        if ob:
            bpy.data.objects.remove(ob, do_unlink=True)
        return {"FINISHED"}


def _after_fix(context, ob):
    """修完自动重扫一遍，让统计反映新状态"""
    rep = _analyze(ob, _armature_of(ob), context.scene)
    global _REPORT
    _REPORT = rep
    if rep and context.scene.ws_show_markers:
        _make_markers(ob, rep, context)
    _tag_redraw()


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

class WS_UL_issues(UIList):
    def draw_item(self, context, layout, data, item, icon, active_data,
                  active_propname, index):
        row = layout.row(align=True)
        bad = item.count > 0
        row.label(text=item.kind, icon="ERROR" if bad else "CHECKMARK")
        row.label(text=str(item.count))
        sub = row.row()
        sub.scale_x = 0.8
        sub.label(text=item.note)


class WS_PT_main(Panel):
    bl_label = "权重净化"
    bl_idname = "WS_PT_main"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = _CATEGORY

    def draw_header(self, context):
        self.layout.label(text="", icon="GROUP_VERTEX")

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        col = layout.column(align=True)

        ob = context.active_object
        box = col.box()
        box.label(
            text=f"对象：{ob.name}" if ob and ob.type == "MESH" else "对象：请选一个网格",
            icon="OBJECT_DATA",
        )
        if ob and ob.type == "MESH":
            arm = _armature_of(ob)
            box.label(
                text=f"骨架：{arm.name}" if arm else "骨架：没有找到 Armature",
                icon="ARMATURE_DATA",
            )

        col.separator()
        box = col.box()
        box.label(text="检测判据", icon="SETTINGS")
        c = box.column(align=True)
        c.prop(scene, "ws_max_infl", text="最大影响数")
        c.prop(scene, "ws_far_ratio", text="远距倍数")
        c.prop(scene, "ws_far_margin", text="容差余量")

        col.separator()
        r = col.row(align=True)
        r.scale_y = 1.45
        r.operator("ws.detect", icon="VIEWZOOM")

        if scene.ws_stats:
            box = col.box()
            box.label(text=scene.ws_stats, icon="INFO")

        n = len(scene.ws_issues)
        if n:
            col.separator()
            col.template_list("WS_UL_issues", "", scene, "ws_issues", scene, "ws_issues_idx", rows=4)

        # ---- 修复区 ----
        col.separator()
        box = col.box()
        box.label(text="重刷（先检测）", icon="MOD_VERTEX_WEIGHT")
        box.scale_y = 1.25
        box.operator("ws.clean", icon="BRUSH_DATA")
        box.operator("ws.rebuild_rigid", icon="BONE_DATA")
        r = box.row(align=True)
        r.prop(scene, "ws_keep_infl", text="影响数")
        r.prop(scene, "ws_sigma", text="衰减 σ")
        box.operator("ws.rebuild_smooth", icon="SMOOTH")

        col.separator()
        r = col.row(align=True)
        r.operator("ws.restore", text="还原权重", icon="LOOP_BACK")
        r.operator("ws.clear_markers", text="清标记", icon="X")
        col.prop(scene, "ws_show_markers", toggle=True, text="修复后自动重扫并出标记")


class WS_PT_help(Panel):
    bl_label = "怎么读 / 怎么修"
    bl_idname = "WS_PT_help"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = _CATEGORY
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        col = layout.column(align=True)
        col.scale_y = 0.85
        col.label(text="红 远距污染   最常导致“被带着飞”", icon="ERROR")
        col.label(text="黄 影响超限   一个点被太多骨头拉")
        col.label(text="蓝 权重和≠1   塌陷 / 膨胀")
        col.label(text="紫 零权重     摆姿势它不动")
        col.separator()
        col.label(text="清理远端  最保守，保留原权重只砍远端", icon="BRUSH_DATA")
        col.label(text="重刷刚性  每点只认最近骨头，适合分块", icon="BONE_DATA")
        col.label(text="重刷平滑  最近 K 根按距离衰减，适合连续网格", icon="SMOOTH")
        col.separator()
        col.label(text="每次重刷前都会快照，[还原权重] 可回退", icon="LOOP_BACK")
        col.label(text="在 Pose Mode 摆个姿势验收最直观", icon="ARMATURE_DATA")


# ---------------------------------------------------------------------------
# 注册
# ---------------------------------------------------------------------------

_classes = (
    WS_IssueItem,
    WS_UL_issues,
    WS_OT_detect,
    WS_OT_clean,
    WS_OT_rebuild_rigid,
    WS_OT_rebuild_smooth,
    WS_OT_restore,
    WS_OT_clear_markers,
    WS_PT_main,
    WS_PT_help,
)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)

    s = bpy.types.Scene
    s.ws_max_infl = IntProperty(
        name="最大影响数", default=4, min=1, max=32,
        description="一个顶点允许被几根骨骼影响，超了就报「影响超限」",
    )
    s.ws_far_ratio = FloatProperty(
        name="远距倍数", default=2.5, min=1.0, max=50.0,
        description="顶点到某骨骼的距离，超过「到最近骨骼距离的这么多倍」就算远距污染",
    )
    s.ws_far_margin = FloatProperty(
        name="容差余量", default=0.02, min=0.0, precision=4, subtype="DISTANCE",
        description="给远距判据加一个绝对余量，防止近距离处误判",
    )
    s.ws_keep_infl = IntProperty(
        name="影响数", default=4, min=1, max=16,
        description="重刷时每个顶点保留几根骨骼",
    )
    s.ws_sigma = FloatProperty(
        name="衰减 σ", default=0.0, min=0.0, precision=4, subtype="DISTANCE",
        description="平滑重刷的高斯半径。0 = 自动按模型尺寸推算",
    )
    s.ws_show_markers = BoolProperty(
        name="自动标记", default=True,
        description="检测/修复后自动生成问题点云",
    )
    s.ws_stats = StringProperty(name="统计", default="")
    s.ws_issues = CollectionProperty(type=WS_IssueItem)
    s.ws_issues_idx = IntProperty(name="当前项", default=-1)

    _log(f"registered v{'.'.join(map(str, bl_info['version']))}")


def unregister():
    global _REPORT
    _REPORT = {}
    s = bpy.types.Scene
    for prop in (
        "ws_max_infl", "ws_far_ratio", "ws_far_margin", "ws_keep_infl",
        "ws_sigma", "ws_show_markers", "ws_stats", "ws_issues", "ws_issues_idx",
    ):
        if hasattr(s, prop):
            delattr(s, prop)
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
    _log("unregistered")


if __name__ == "__main__":
    register()
