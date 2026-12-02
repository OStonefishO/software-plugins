# SPDX-License-Identifier: GPL-3.0-or-later
"""
Weight Sanitizer / 权重净化器
==============================

解决什么问题
------------
绑骨之后摆姿势，发现"不相干的部位被带着飞"：

    * 抬左手，右边肩膀也跟着动
    * 弯一条腿，另一条腿被扯过去
    * 整个身体像被一张网连在一起，动哪儿都牵着别的地方

根子都在顶点权重上：一个顶点被明显不相关的骨骼影响了。
常见来源是自动权重在近邻块之间串了、权重转移贴错了源、
合并顶点后顶点组没同步、或者从别的模型套权重。

这个插件做什么
--------------
1. **体检**：算每个顶点到每根骨骼（骨段，不是骨头原点）的距离，
   对照当前权重，找四类病：
     远距污染   离这根骨头很远，却还挂着权重  <- 导致"被带着飞"
     超限影响   一个顶点被太多根骨骼影响
     权重和异常 权重加起来不等于 1（会塌陷或膨胀）
     零权重     完全没被任何骨骼影响（摆姿势它不动）
2. **可视化**：把"顶点到最近骨骼的距离"直接画出来（点云着色 + 连线），
   一眼看出哪个部位离骨架远、哪个部位被错绑。
3. **重刷**：三档修法，默认只修有问题的顶点，不动好的区域
     清理远端   保留原权重，只砍掉离得远的影响，再归一化
     刚性重刷   每个顶点只认最近的那一根骨骼，权重 1.0（分块硬表面）
     平滑重刷   最近的 K 根按距离衰减分配权重（连续网格、有机体）
4. **可回退**：重刷前自动快照原权重，一键还原

安装：Edit > Preferences > Add-ons > Install from Disk... 选本文件
入口：3D 视图右侧栏 N > 「权重净化」
"""

bl_info = {
    "name": "Weight Sanitizer (权重净化器)",
    "author": "Xs",
    "version": (1, 1, 0),
    "blender": (4, 0, 0),
    "location": "View3D > Sidebar(N) > 权重净化",
    "description": "检测权重污染并按距离重刷，附距离可视化，杜绝不相干部位被带着飞",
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
_DIST_NAME = "WS_DistanceViz"
_LINK_NAME = "WS_DistLinks"

_SNAPSHOT = {}
_REPORT = {}

NOISE = 0
FAR = 1
OVER = 2
SUM = 3
ZERO = 4
UNMAPPED = 5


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


def _bone_segments(arm):
    mw = arm.matrix_world
    out = []
    for b in arm.data.bones:
        if not b.use_deform:
            continue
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
    ab = b - a
    denom = float(ab @ ab)
    if denom < 1e-12:
        return np.linalg.norm(P - a, axis=1)
    t = np.clip(((P - a) @ ab) / denom, 0.0, 1.0)
    proj = a[None, :] + t[:, None] * ab[None, :]
    return np.linalg.norm(P - proj, axis=1)


def _dist_matrix(coords, segments):
    m = len(coords)
    b = len(segments)
    d = np.empty((m, b), dtype=np.float64)
    for i, (_name, head, tail) in enumerate(segments):
        d[:, i] = _seg_dist(coords, head, tail)
    return d


def _closest_on_segment(p, a, b):
    ab = b - a
    denom = float(ab @ ab)
    if denom < 1e-12:
        return a
    t = float(np.clip(((p - a) @ ab) / denom, 0.0, 1.0))
    return a + t * ab

# --- Rigify / 通用命名解析 + 连通块 ---

import re as _re

_SIDE_RE = _re.compile(r"\.([LR])(?:\.\d+)?$")


def _bone_side(name):
    """DEF-hand.L -> 'L' ; DEF-shin.R.001 -> 'R' ; DEF-spine.006 -> None"""
    m = _SIDE_RE.search(name)
    return m.group(1) if m else None


def _bone_base(name):
    """DEF-upper_arm.R.001 -> 'upper_arm'"""
    n = name
    for p in ("DEF-", "MCH-", "ORG-"):
        if n.startswith(p):
            n = n[len(p):]
    n = _re.sub(r"\.([LR])(?:\.\d+)?$", "", n)
    return _re.sub(r"\.\d+$", "", n)


def _is_rigify(arm):
    n = sum(1 for b in arm.data.bones if b.name.startswith("DEF-"))
    return n >= 5


def _mesh_islands(me):
    """连通块（按边连接）"""
    n = len(me.vertices)
    if n == 0:
        return []
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    if len(me.edges):
        e = np.empty(len(me.edges) * 2, dtype=np.int32)
        me.edges.foreach_get("vertices", e)
        for a, b in e.reshape(-1, 2):
            union(int(a), int(b))

    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())




# ---------------------------------------------------------------------------
# 权重读写
# ---------------------------------------------------------------------------

def _read_all_weights(ob):
    """读全部顶点组 → (组名列表, (M,G) 矩阵)"""
    names = [g.name for g in ob.vertex_groups]
    n = len(ob.data.vertices)
    W = np.zeros((n, len(names)), dtype=np.float64)
    gidx = {g.index: i for i, g in enumerate(ob.vertex_groups)}
    if not gidx:
        return names, W
    for v in ob.data.vertices:
        for g in v.groups:
            c = gidx.get(g.group)
            if c is not None:
                W[v.index, c] = g.weight
    return names, W


def _ensure_group(ob, name):
    g = ob.vertex_groups.get(name)
    if g is None:
        g = ob.vertex_groups.new(name=name)
    return g


def _write_weights(ob, bone_names, W, tol=0.01, unassign_others=True):
    n = len(ob.data.vertices)
    all_idx = list(range(n))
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


def _snapshot(ob):
    snap = {}
    for v in ob.data.vertices:
        d = {}
        for g in v.groups:
            if g.weight > 0.0:
                d[ob.vertex_groups[g.group].name] = g.weight
        if d:
            snap[v.index] = d
    _SNAPSHOT[ob.name] = snap
    return len(snap)


# ---------------------------------------------------------------------------
# 分析
# ---------------------------------------------------------------------------

def _analyze(ob, arm, scene):
    segments = _bone_segments(arm)
    if not segments:
        return None
    bone_names = [s[0] for s in segments]

    coords = _world_coords(ob)
    n = len(coords)
    if n == 0:
        return None

    dist = _dist_matrix(coords, segments)

    all_names, Wall = _read_all_weights(ob)
    pos = {nm: j for j, nm in enumerate(bone_names)}
    W = np.zeros((n, len(bone_names)), dtype=np.float64)
    mapped_cols = set()
    for gi, nm in enumerate(all_names):
        j = pos.get(nm)
        if j is not None:
            W[:, j] = Wall[:, gi]
            mapped_cols.add(nm)

    total = Wall.sum(axis=1)
    bone_sum = W.sum(axis=1)
    unmapped = total - bone_sum

    nearest = dist.min(axis=1, keepdims=True)
    ratio = max(1.0, scene.ws_far_ratio)
    margin = scene.ws_far_margin
    limit = nearest * ratio + margin

    far_mask = (W > 1e-4) & (dist > limit)
    far_count = far_mask.sum(axis=1)
    infl = (W > 1e-4).sum(axis=1)

    max_infl = scene.ws_max_infl
    flags = np.full(n, NOISE, dtype=np.int32)
    flags[infl > max_infl] = OVER
    flags[np.abs(bone_sum - 1.0) > 0.02] = SUM
    flags[infl == 0] = ZERO
    flags[far_count > 0] = FAR
    flags[(unmapped > 0.02) & (flags == NOISE)] = UNMAPPED

    orphan = [nm for nm in all_names if nm not in mapped_cols]

    return {
        "obj": ob.name,
        "arm": arm.name,
        "bones": bone_names,
        "segments": segments,
        "dist": dist,
        "W": W,
        "dmin": dist.min(axis=1),
        "flags": flags,
        "orphan_groups": orphan,
        "counts": {
            "far": int((flags == FAR).sum()),
            "over": int((flags == OVER).sum()),
            "sum": int((flags == SUM).sum()),
            "zero": int((flags == ZERO).sum()),
            "unmapped": int((flags == UNMAPPED).sum()),
            "total": int((flags != NOISE).sum()),
        },
        "worst": int(far_count.max()) if n else 0,
    }


def _fill_issue_list(scene, rep):
    scene.ws_issues.clear()
    if not rep:
        return
    c = rep["counts"]
    rows = (
        ("远距污染", c["far"], "离骨头很远却还挂着权重 —— 会被带着飞"),
        ("影响超限", c["over"], f"受影响骨骼超过 {scene.ws_max_infl} 根"),
        ("权重和异常", c["sum"], "加起来不等于 1，会塌陷或膨胀"),
        ("零权重", c["zero"], "完全不受骨骼影响，摆姿势它不动"),
        ("未映射组", c["unmapped"],
         "权重挂在非变形骨骼/非骨骼组上（换骨架或改过骨骼名会出现）"),
    )
    for kind, cnt, note in rows:
        it = scene.ws_issues.add()
        it.kind = kind
        it.count = cnt
        it.note = note


def _stats_text(rep):
    if not rep:
        return ""
    c = rep["counts"]
    txt = (
        f"{rep['obj']} / {len(rep['bones'])} 根变形骨骼："
        f"问题顶点 {c['total']} / {len(rep['flags'])}"
    )
    if c["far"]:
        txt += f"　最严重的一处被 {rep['worst']} 根多余骨骼拖着"
    if rep["orphan_groups"]:
        txt += f"　⚠ {len(rep['orphan_groups'])} 个顶点组没对上骨骼"
    return txt


# ---------------------------------------------------------------------------
# 修复
# ---------------------------------------------------------------------------

def _apply_rigid(ob, report, only_bad=True):
    dist = report["dist"]
    names = report["bones"]
    n = len(dist)
    nearest = np.argmin(dist, axis=1)

    if only_bad:
        bad = np.nonzero(report["flags"] != NOISE)[0]
        if len(bad) == 0:
            return 0, 0
        W = report["W"].copy()
        W[bad] = 0.0
        W[bad, nearest[bad]] = 1.0
        return _write_weights(ob, names, W, unassign_others=False), len(bad)

    W = np.zeros((n, len(names)), dtype=np.float64)
    W[np.arange(n), nearest] = 1.0
    return _write_weights(ob, names, W, unassign_others=False), n


def _apply_smooth(ob, report, k, sigma, only_bad=True):
    dist = report["dist"]
    names = report["bones"]
    n, b = dist.shape
    k = max(1, min(k, b))

    idx = np.argsort(dist, axis=1)[:, :k]
    dsel = np.take_along_axis(dist, idx, axis=1)
    if sigma <= 0:
        w = 1.0 / (dsel + 1e-5) ** 2
    else:
        w = np.exp(-(dsel / sigma) ** 2)
    w /= np.sum(w, axis=1, keepdims=True)

    Wnew = np.zeros((n, b), dtype=np.float64)
    rows = np.repeat(np.arange(n)[:, None], k, axis=1)
    Wnew[rows, idx] = w

    if only_bad:
        bad = np.nonzero(report["flags"] != NOISE)[0]
        if len(bad) == 0:
            return 0, 0
        W = report["W"].copy()
        W[bad] = Wnew[bad]
        return _write_weights(ob, names, W, unassign_others=False), len(bad)

    return _write_weights(ob, names, Wnew, unassign_others=False), n


def _apply_clean(ob, report, k, ratio, margin, only_bad=True):
    dist = report["dist"]
    W = report["W"].copy()
    names = report["bones"]
    n, b = W.shape
    if n == 0:
        return 0, 0

    target = np.arange(n)
    if only_bad:
        target = np.nonzero(report["flags"] != NOISE)[0]
        if len(target) == 0:
            return 0, 0

    dt = dist[target]
    Wt = W[target].copy()

    nearest = dt.min(axis=1, keepdims=True)
    limit = nearest * max(1.0, ratio) + margin
    Wt[(Wt > 1e-4) & (dt > limit)] = 0.0

    if k < b:
        order = np.argsort(dt, axis=1)
        kill = order[:, k:]
        rows = np.repeat(np.arange(len(target))[:, None], kill.shape[1], axis=1)
        Wt[rows, kill] = 0.0

    s = Wt.sum(axis=1, keepdims=True)
    dead = s[:, 0] <= 1e-6
    if dead.any():
        nidx = np.argmin(dt, axis=1)
        Wt[dead, :] = 0.0
        Wt[dead, nidx[dead]] = 1.0
        s = Wt.sum(axis=1, keepdims=True)
    Wt /= np.maximum(s, 1e-9)

    W[target] = Wt
    return _write_weights(ob, names, W, unassign_others=False), len(target)


# ---------------------------------------------------------------------------
# 可视化
# ---------------------------------------------------------------------------

def _clear_viz():
    for nm in (_MARKER_NAME, _DIST_NAME, _LINK_NAME):
        ob = bpy.data.objects.get(nm)
        if ob:
            bpy.data.objects.remove(ob, do_unlink=True)


def _vertex_color_material(name, attr="col"):
    mat = bpy.data.materials.get(name)
    if mat:
        return mat
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    vc = nt.nodes.new("ShaderNodeVertexColor")
    vc.layer_name = attr
    bsdf.inputs["Roughness"].default_value = 0.85
    nt.links.new(vc.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def _new_point_cloud(name, pts, colors, context):
    old = bpy.data.objects.get(name)
    if old:
        bpy.data.objects.remove(old, do_unlink=True)
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(p) for p in pts], [], [])
    me.update()
    ob = bpy.data.objects.new(name, me)
    context.collection.objects.link(ob)

    attr = me.color_attributes.new(name="col", type="FLOAT_COLOR", domain="POINT")
    for i, c in enumerate(colors):
        attr.data[i].color = c

    me.materials.append(_vertex_color_material("WS_VizMat"))
    ob.show_in_front = True
    ob.display_type = "WIRE"
    return ob


def _ramp(t):
    """0 -> 绿, 0.5 -> 黄, 1 -> 红"""
    t = np.clip(t, 0.0, 1.0)
    c = np.zeros((len(t), 4), dtype=np.float32)
    c[:, 3] = 1.0
    lo = t < 0.5
    hi = ~lo
    u = t[lo] / 0.5
    c[lo, 0] = 0.10 + (1.00 - 0.10) * u
    c[lo, 1] = 0.90 + (0.85 - 0.90) * u
    c[lo, 2] = 0.30 + (0.15 - 0.30) * u
    v = (t[hi] - 0.5) / 0.5
    c[hi, 0] = 1.00
    c[hi, 1] = 0.85 + (0.10 - 0.85) * v
    c[hi, 2] = 0.15 + (0.10 - 0.15) * v
    return c


def _make_distance_viz(ob, report, context, max_d=0.0):
    """每个顶点按「到最近骨骼的距离」着色"""
    coords = _world_coords(ob)
    d = report["dmin"]
    if max_d <= 0:
        max_d = float(np.percentile(d, 95)) if len(d) else 1.0
    max_d = max(max_d, 1e-6)
    t = d / max_d
    colors = _ramp(t)
    _new_point_cloud(_DIST_NAME, coords, colors, context)
    return max_d, float(d.max()) if len(d) else 0.0


def _make_links(ob, report, context, limit=400):
    """问题顶点 → 最近骨骼点的连线"""
    coords = _world_coords(ob)
    dist = report["dist"]
    segs = report["segments"]
    flags = report["flags"]

    idx = np.nonzero(flags != NOISE)[0]
    if len(idx) > limit:
        # 先按严重度排：远距优先，其次超限
        order = np.argsort(-dist[idx].min(axis=1))
        idx = idx[order][:limit]

    verts, edges, cols = [], [], []
    for vi in idx:
        j = int(np.argmin(dist[vi]))
        _nm, head, tail = segs[j]
        proj = _closest_on_segment(coords[vi], head, tail)
        base = len(verts)
        verts.append(tuple(coords[vi]))
        verts.append(tuple(proj))
        edges.append((base, base + 1))
        col = (1.0, 0.25, 0.15, 1.0) if flags[vi] == FAR else (1.0, 0.75, 0.10, 1.0)
        cols.append(col)
        cols.append(col)

    if not verts:
        return 0

    old = bpy.data.objects.get(_LINK_NAME)
    if old:
        bpy.data.objects.remove(old, do_unlink=True)
    me = bpy.data.meshes.new(_LINK_NAME)
    me.from_pydata(verts, edges, [])
    me.update()
    lob = bpy.data.objects.new(_LINK_NAME, me)
    context.collection.objects.link(lob)

    attr = me.color_attributes.new(name="col", type="FLOAT_COLOR", domain="POINT")
    for i, c in enumerate(cols):
        attr.data[i].color = c
    me.materials.append(_vertex_color_material("WS_VizMat"))
    lob.show_in_front = True
    lob.display_type = "WIRE"
    return len(idx)


def _make_markers(ob, report, context):
    old = bpy.data.objects.get(_MARKER_NAME)
    if old:
        bpy.data.objects.remove(old, do_unlink=True)

    flags = report["flags"]
    idx = np.nonzero(flags != NOISE)[0]
    if len(idx) == 0:
        return 0

    coords = _world_coords(ob)
    palette = {
        FAR: (1.0, 0.25, 0.15, 1.0),
        OVER: (1.0, 0.75, 0.10, 1.0),
        SUM: (0.20, 0.60, 1.0, 1.0),
        ZERO: (0.65, 0.15, 0.85, 1.0),
        UNMAPPED: (0.20, 0.85, 0.85, 1.0),
    }
    cols = [palette.get(int(flags[i]), (1, 1, 1, 1)) for i in idx]
    _new_point_cloud(_MARKER_NAME, coords[idx], cols, context)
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
    """体检：找出远距污染 / 超限 / 权重和异常 / 零权重 / 未映射组"""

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
        _fill_issue_list(scene, rep)
        scene.ws_stats = _stats_text(rep)

        if scene.ws_show_markers:
            _make_markers(ob, rep, context)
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
        return context.mode in {"OBJECT", "POSE"}

    def execute(self, context):
        scene = context.scene
        rep = _REPORT
        ob = bpy.data.objects.get(rep.get("obj", "")) if rep else None
        if ob is None:
            self.report({"WARNING"}, "对不上对象，重新点一次「检测权重」")
            return {"CANCELLED"}

        _snapshot(ob)
        n, affected = _apply_clean(
            ob, rep, scene.ws_keep_infl, scene.ws_far_ratio,
            scene.ws_far_margin, scene.ws_only_bad,
        )
        scene.ws_stats = f"已清理远端 {ob.name}：动到 {affected} 个顶点（已快照）"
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
        return context.mode in {"OBJECT", "POSE"}

    def execute(self, context):
        scene = context.scene
        rep = _REPORT
        ob = bpy.data.objects.get(rep.get("obj", "")) if rep else None
        if ob is None:
            self.report({"WARNING"}, "对不上对象，重新点一次「检测权重」")
            return {"CANCELLED"}

        _snapshot(ob)
        n, affected = _apply_rigid(ob, rep, scene.ws_only_bad)
        scene.ws_stats = f"已刚性重刷 {ob.name}：动到 {affected} 个顶点（已快照）"
        _after_fix(context, ob)
        self.report({"INFO"}, scene.ws_stats)
        return {"FINISHED"}

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)


class WS_OT_auto_rebuild(Operator):
    """选中一个或多个网格，一键按「部位」重刷权重。

    每个对象单独判断：
      * 主导骨骼占比 >= 刚性阈值 -> 整件 100% 绑这根（纸片/硬片，不撕）
      * 否则                        -> 最近 K 根按距离平滑（跨关节的连续几何，能弯）
    """

    bl_idname = "ws.auto_rebuild"
    bl_label = "一键重刷选中物体"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if context.mode not in {"OBJECT", "POSE"}:
            return False
        return any(
            o.type == "MESH" and _armature_of(o) is not None
            for o in context.selected_objects
        )

    def execute(self, context):
        scene = context.scene
        targets = [
            o for o in context.selected_objects
            if o.type == "MESH" and _armature_of(o) is not None
        ]
        if not targets:
            self.report({"WARNING"}, "选中的对象里没有带骨架的网格")
            return {"CANCELLED"}

        t0 = time.time()
        ratio_th = max(0.05, min(1.0, scene.ws_rigid_ratio))
        report = []
        rigify_mode = None

        for ob in targets:
            arm = _armature_of(ob)
            segs = _bone_segments(arm)
            if not segs:
                continue
            names = [x[0] for x in segs]
            coords = _world_coords(ob)
            n = len(coords)
            if n == 0:
                continue
            if rigify_mode is None:
                rigify_mode = _is_rigify(arm)

            D = _dist_matrix(coords, segs)
            islands = _mesh_islands(ob.data)

            # 每块的主导骨骼
            infos = []
            for idx in islands:
                sub = D[idx]
                near = np.argmin(sub, axis=1)
                cnt = np.bincount(near, minlength=len(segs))
                top = int(np.argmax(cnt))
                infos.append({
                    "idx": idx, "top": top,
                    "ratio": cnt[top] / len(idx),
                    "D": sub,
                })

            # 对象级主导
            all_near = np.argmin(D, axis=1)
            all_cnt = np.bincount(all_near, minlength=len(segs))
            obj_top = int(np.argmax(all_cnt))
            obj_ratio = all_cnt[obj_top] / n

            # 左右对称对：两块的主导骨骼 base 相同、side 互补
            buckets = {}
            if rigify_mode:
                for k, it in enumerate(infos):
                    sd = _bone_side(names[it["top"]])
                    if sd:
                        buckets.setdefault(_bone_base(names[it["top"]]), {})[sd] = k
            paired = set()
            pairs = []
            for base, d in buckets.items():
                if "L" in d and "R" in d:
                    paired.update((d["L"], d["R"]))
                    pairs.append(base)

            W = np.zeros((n, len(names)), dtype=np.float64)
            tags = []

            for k, it in enumerate(infos):
                idx = it["idx"]
                if k in paired:
                    # 对称对 -> 各自刚性
                    W[idx] = 0.0
                    W[idx, it["top"]] = 1.0
                    tags.append(f"{names[it['top']]}(对称)")
                elif obj_ratio >= ratio_th:
                    # 整件主导够强 -> 全对象统一刚性
                    W[idx] = 0.0
                    W[idx, obj_top] = 1.0
                elif it["ratio"] >= ratio_th:
                    W[idx] = 0.0
                    W[idx, it["top"]] = 1.0
                else:
                    # 块内按距离平滑
                    kk = max(1, min(scene.ws_keep_infl, len(names)))
                    order = np.argsort(it["D"], axis=1)[:, :kk]
                    dsel = np.take_along_axis(it["D"], order, axis=1)
                    sigma = scene.ws_sigma
                    if sigma <= 0:
                        w = 1.0 / (dsel + 1e-5) ** 2
                    else:
                        w = np.exp(-(dsel / sigma) ** 2)
                    w /= np.sum(w, axis=1, keepdims=True)
                    W[idx] = 0.0
                    for a, vi in enumerate(idx):
                        W[int(vi), order[a]] = w[a]

            _snapshot(ob)
            _write_weights(ob, names, W, unassign_others=True)

            mode = "刚性" if (paired or obj_ratio >= ratio_th or
                             all(it["ratio"] >= ratio_th for it in infos)) else "混合"
            main_bone = names[obj_top] if obj_ratio >= ratio_th else (
                "/".join(sorted({names[it["top"]] for it in infos}))[:28])
            report.append((ob.name, mode, main_bone,
                           round(obj_ratio, 2), len(islands),
                           pairs[:2]))

        if not report:
            self.report({"WARNING"}, "没有可处理的对象")
            return {"CANCELLED"}

        scene.ws_stats = (
            f"已重刷 {len(report)} 件" +
            ("（Rigify 模式：左右对称已拆分）" if rigify_mode else "") +
            "：" + "　".join(f"{nm}→{md}" for nm, md, *_ in report)
        )
        for nm, md, desc, r, nisl, prs in report:
            extra = f" 对称对={prs}" if prs else ""
            _log(f"  {nm:<14} {md}  {desc}  (主导 {r}, {nisl}块){extra}")
        _log(scene.ws_stats)
        _tag_redraw()
        self.report({"INFO"}, f"{time.time()-t0:.2f}s · {scene.ws_stats}")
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
        return context.mode in {"OBJECT", "POSE"}

    def execute(self, context):
        scene = context.scene
        rep = _REPORT
        ob = bpy.data.objects.get(rep.get("obj", "")) if rep else None
        if ob is None:
            self.report({"WARNING"}, "对不上对象，重新点一次「检测权重」")
            return {"CANCELLED"}

        _snapshot(ob)
        sigma = scene.ws_sigma
        if sigma <= 0:
            c = _world_coords(ob)
            diag = float(np.linalg.norm(c.max(axis=0) - c.min(axis=0)))
            sigma = max(diag * 0.08, 1e-4)
        n, affected = _apply_smooth(
            ob, rep, scene.ws_keep_infl, sigma, scene.ws_only_bad
        )
        scene.ws_stats = (
            f"已平滑重刷 {ob.name}：动到 {affected} 个顶点，σ={sigma:.4g}（已快照）"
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

        levels = 100
        for name, pairs in buckets.items():
            g = _ensure_group(ob, name)
            by_q = {}
            for vi, w in pairs:
                by_q.setdefault(int(round(w * levels)), []).append(vi)
            for q, idxs in by_q.items():
                g.add(idxs, q / levels, "REPLACE")

        context.scene.ws_stats = f"已还原 {ob.name} 的 {len(snap)} 个顶点权重"
        self.report({"INFO"}, context.scene.ws_stats)
        return {"FINISHED"}


class WS_OT_viz_distance(Operator):
    """把「顶点到最近骨骼的距离」画成彩色点云（绿近→红远）"""

    bl_idname = "ws.viz_distance"
    bl_label = "距离可视化"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        scene = context.scene
        rep = _REPORT
        ob = bpy.data.objects.get(rep.get("obj", "")) if rep else None
        if ob is None:
            self.report({"WARNING"}, "先点一次「检测权重」")
            return {"CANCELLED"}

        max_d, real_max = _make_distance_viz(
            ob, rep, context, scene.ws_viz_max
        )
        scene.ws_stats = (
            f"距离点云：0 → {max_d:.4g} m 映射为 绿→黄→红，"
            f"实际最远 {real_max:.4g} m"
        )
        _tag_redraw()
        self.report({"INFO"}, scene.ws_stats)
        return {"FINISHED"}


class WS_OT_viz_links(Operator):
    """把问题顶点连到它最近的骨骼点（线越长越可疑）"""

    bl_idname = "ws.viz_links"
    bl_label = "问题连线"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        scene = context.scene
        rep = _REPORT
        ob = bpy.data.objects.get(rep.get("obj", "")) if rep else None
        if ob is None:
            self.report({"WARNING"}, "先点一次「检测权重」")
            return {"CANCELLED"}

        n = _make_links(ob, rep, context, scene.ws_viz_limit)
        scene.ws_stats = f"连线：{n} 条（问题顶点 → 它最近的骨骼点）"
        _tag_redraw()
        self.report({"INFO"}, scene.ws_stats)
        return {"FINISHED"}


class WS_OT_clear_viz(Operator):
    """删掉所有可视化对象"""

    bl_idname = "ws.clear_viz"
    bl_label = "清除可视化"

    def execute(self, context):
        _clear_viz()
        return {"FINISHED"}


def _after_fix(context, ob):
    rep = _analyze(ob, _armature_of(ob), context.scene)
    global _REPORT
    _REPORT = rep
    _fill_issue_list(context.scene, rep)
    if rep:
        context.scene.ws_stats += "　→ " + _stats_text(rep)
        if context.scene.ws_show_markers:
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
        sub.scale_x = 0.75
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
        if context.mode not in {"OBJECT", "POSE"}:
            box.label(text=f"当前是 {context.mode} 模式，修复按钮需要物体会说姿态模式",
                      icon="ERROR")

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
            col.template_list("WS_UL_issues", "", scene, "ws_issues",
                              scene, "ws_issues_idx", rows=5)

        # ---- 距离可视化 ----
        col.separator()
        box = col.box()
        box.label(text="距离可视化", icon="COLOR")
        r = box.row(align=True)
        r.scale_y = 1.25
        r.operator("ws.viz_distance", icon="POINTCLOUD_DATA")
        r.operator("ws.viz_links", icon="EDGESEL")
        r = box.row(align=True)
        r.prop(scene, "ws_viz_max", text="上限")
        r.prop(scene, "ws_viz_limit", text="线数")
        box.operator("ws.clear_viz", text="清除可视化", icon="X")
        tip = box.column(align=True)
        tip.scale_y = 0.8
        tip.label(text="绿 近　黄 中　红 远（按到最近骨骼的距离）")

        # ---- 一键重刷（不需要先检测）----
        col.separator()
        big = col.box()
        big.label(text="一键重刷（不用先检测）", icon="AUTOMERGE_ON")
        r = big.row(align=True)
        r.scale_y = 1.6
        r.operator("ws.auto_rebuild", icon="MOD_VERTEX_WEIGHT")
        big.prop(scene, "ws_rigid_ratio", text="刚性阈值", slider=True)
        tip = big.column(align=True)
        tip.scale_y = 0.8
        tip.label(text="选中多个部件 → 一次刷完，每件自动判断刚性/平滑")

        # ---- 修复区 ----
        col.separator()
        box = col.box()
        box.label(text="精细修复（先检测）", icon="MOD_VERTEX_WEIGHT")
        box.prop(scene, "ws_only_bad", toggle=True,
                 text="只修有问题的顶点（推荐）")
        box.scale_y = 1.25
        box.operator("ws.clean", icon="BRUSH_DATA")
        box.operator("ws.rebuild_rigid", icon="BONE_DATA")
        r = box.row(align=True)
        r.prop(scene, "ws_keep_infl", text="影响数")
        r.prop(scene, "ws_sigma", text="衰减 σ")
        box.operator("ws.rebuild_smooth", icon="MOD_SMOOTH")

        col.separator()
        r = col.row(align=True)
        r.operator("ws.restore", text="还原权重", icon="LOOP_BACK")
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
        col.label(text="青 未映射组   顶点组名和骨骼对不上")
        col.separator()
        col.label(text="清理远端  最保守，保留原权重只砍远端", icon="BRUSH_DATA")
        col.label(text="重刷刚性  每点只认最近骨头，适合分块", icon="BONE_DATA")
        col.label(text="重刷平滑  最近 K 根按距离衰减，适合连续网格", icon="MOD_SMOOTH")
        col.separator()
        col.label(text="默认只修有问题的顶点，好区域一根手指都不碰", icon="CHECKMARK")
        col.label(text="每次重刷前都会快照，[还原权重] 可回退", icon="LOOP_BACK")
        col.label(text="距离点云看整体：红色区域＝离骨架远＝容易出事", icon="COLOR")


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
    WS_OT_auto_rebuild,
    WS_OT_restore,
    WS_OT_viz_distance,
    WS_OT_viz_links,
    WS_OT_clear_viz,
    WS_PT_main,
    WS_PT_help,
)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)

    s = bpy.types.Scene
    s.ws_max_infl = IntProperty(
        name="最大影响数", default=4, min=1, max=32,
        description="一个顶点允许被几根骨骼影响，超了报「影响超限」",
    )
    s.ws_far_ratio = FloatProperty(
        name="远距倍数", default=2.5, min=1.0, max=50.0,
        description="顶点到某骨骼的距离超过「到最近骨骼距离的这么多倍」就算远距污染",
    )
    s.ws_far_margin = FloatProperty(
        name="容差余量", default=0.02, min=0.0, precision=4, subtype="DISTANCE",
        description="给远距判据加个绝对余量，防止近距离处误判",
    )
    s.ws_keep_infl = IntProperty(
        name="影响数", default=4, min=1, max=16,
        description="重刷时每个顶点保留几根骨骼",
    )
    s.ws_sigma = FloatProperty(
        name="衰减 σ", default=0.0, min=0.0, precision=4, subtype="DISTANCE",
        description="平滑重刷的高斯半径。0 = 自动按模型尺寸推算",
    )
    s.ws_rigid_ratio = FloatProperty(
        name="刚性阈值", default=0.35, min=0.05, max=1.0,
        description="某个骨骼占了对象这么多顶点，就整件刚性绑它；低于这个值按距离平滑",
    )
    s.ws_only_bad = BoolProperty(
        name="只修问题顶点", default=True,
        description="只重写被判定有问题的顶点，其余保留原权重。关掉会重刷整个网格",
    )
    s.ws_show_markers = BoolProperty(
        name="自动标记", default=True,
        description="检测/修复后自动生成问题点云",
    )
    s.ws_viz_max = FloatProperty(
        name="距离上限", default=0.0, min=0.0, precision=4, subtype="DISTANCE",
        description="距离可视化的色标上限。0 = 自动取 95 百分位",
    )
    s.ws_viz_limit = IntProperty(
        name="连线数上限", default=400, min=1, max=20000,
        description="问题连线最多画多少条",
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
        "ws_sigma", "ws_rigid_ratio", "ws_only_bad", "ws_show_markers", "ws_viz_max",
        "ws_viz_limit", "ws_stats", "ws_issues", "ws_issues_idx",
    ):
        if hasattr(s, prop):
            delattr(s, prop)
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
    _log("unregistered")


if __name__ == "__main__":
    register()
