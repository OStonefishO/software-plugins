# SPDX-License-Identifier: GPL-3.0-or-later
"""
Bone Seam Linker / 骨骼接缝连接
================================

解决什么问题
------------
低模角色常常由一堆独立网格块拼成：头一块、躯干一块、上臂一块、下臂一块……
每块 100% 刚性绑定到一根骨骼上。静止看着是完整的，一摆姿势就散架：
肘部裂开、肩膀脱臼、腰和胯分家，像被大卸八块。

原因：每块整体跟着自己那根骨骼做刚体变换，接缝处没有任何顶点
同时受两根骨骼影响，所以两个面片各走各的。

这个插件做什么
--------------
不动权重、不合并网格、不破坏原始资产。它做三件事：

1. 找到「贴在一起」的身体块（世界坐标下顶点距离 <= 容差）
2. 在子级块上建一个接缝顶点组，挂一个 Shrinkwrap 修改器，
   把接缝顶点吸附到父级块的表面
3. 姿势一变，接缝顶点被拉着跟过去，缝隙被"缝"上

因为用的是修改器，所以：
  * 随时可以一键关掉（视口/渲染同时开关）
  * 强度能调（顶点组权重缩放）
  * 不想用了直接清除，资产回到原样
  * 原来的顶点位置、权重、绑定关系一个都没改

方向怎么定
----------
按骨架层级：子骨骼的块吸到父骨骼的块上（前臂吸上臂、上臂吸躯干）。
这样形成一棵树，不会有 A 吸 B 的同时 B 又吸 A（循环依赖会让 Blender 求值报错）。

安装：Edit > Preferences > Add-ons > Install from Disk... 选本文件，
勾选 "Rigging: Bone Seam Linker"。
入口：3D 视图右侧栏 N > 「接缝连接」。

脚本调用：
    bpy.ops.bsl.detect()
    bpy.ops.bsl.link()
    bpy.context.scene.bsl_enabled = False     # 关掉效果
"""

bl_info = {
    "name": "Bone Seam Linker (骨骼接缝连接)",
    "author": "Xs",
    "version": (1, 0, 0),
    "blender": (4, 0, 0),
    "location": "View3D > Sidebar(N) > 接缝连接",
    "description": "绑骨后保持分块身体在接缝处相连，摆姿势不裂开；效果可一键开关",
    "category": "Rigging",
}

import time

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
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

MOD_PREFIX = "SeamLink"
GROUP_PREFIX = "SEAM_TO_"
_CATEGORY = "接缝连接"

# 运行态缓存：[(src_name, dst_name, [vert_index, ...]), ...]
_PAIRS = []


def _log(msg):
    print(f"[BSL] {msg}")


def _tag_redraw():
    wm = bpy.context.window_manager
    if not wm:
        return
    for win in wm.windows:
        for area in win.screen.areas:
            if area.type in {"VIEW_3D", "PROPERTIES"}:
                area.tag_redraw()


# ---------------------------------------------------------------------------
# 几何
# ---------------------------------------------------------------------------

def _world_coords(ob):
    """对象顶点 → (N,3) float64 世界坐标"""
    me = ob.data
    n = len(me.vertices)
    if n == 0:
        return np.empty((0, 3), dtype=np.float64)
    buf = np.empty(n * 3, dtype=np.float32)
    me.vertices.foreach_get("co", buf)
    co = buf.reshape(n, 3).astype(np.float64)
    mw = np.array(ob.matrix_world, dtype=np.float64)
    return co @ mw[:3, :3].T + mw[:3, 3]


def _bbox(coords):
    return coords.min(axis=0), coords.max(axis=0)


def _bbox_gap(a, b):
    """两个 AABB 之间的最短距离（重叠为 0）"""
    amin, amax = a
    bmin, bmax = b
    d = np.maximum(0.0, np.maximum(amin - bmax, bmin - amax))
    return float(np.linalg.norm(d))


def _seam_between(src_ob, dst_ob, tol, depsgraph):
    """src 里距离 dst **表面** <= tol 的顶点索引。

    用 closest_point_on_mesh（BVH 加速）算点到面的真实距离——
    两个块的顶点往往不重合（一个四方块的面贴另一个更宽的面），
    只查顶点间距会整片漏掉。
    """
    mw_s = src_ob.matrix_world
    mw_d_inv = dst_ob.matrix_world.inverted()
    hits = []
    for i, v in enumerate(src_ob.data.vertices):
        local_to_dst = mw_d_inv @ (mw_s @ v.co)
        ok, _loc, _nor, _idx = dst_ob.closest_point_on_mesh(
            local_to_dst, distance=tol, depsgraph=depsgraph
        )
        if ok:
            hits.append(i)
    return hits


def _seam_distance(src_ob, src_indices, dst_ob, depsgraph):
    """给定 src 的顶点索引，返回它们到 dst 表面的最大距离（用于验证）"""
    mw_s = src_ob.matrix_world
    mw_d = dst_ob.matrix_world
    mw_d_inv = mw_d.inverted()
    worst = 0.0
    for i in src_indices:
        world = mw_s @ src_ob.data.vertices[i].co
        ok, loc, _nor, _idx = dst_ob.closest_point_on_mesh(
            mw_d_inv @ world, depsgraph=depsgraph
        )
        if ok:
            worst = max(worst, (mw_d @ loc - world).length)
        else:
            worst = float("inf")
    return worst


# ---------------------------------------------------------------------------
# 骨骼归属
# ---------------------------------------------------------------------------

def _armature_of(ob):
    for m in ob.modifiers:
        if m.type == "ARMATURE" and m.object:
            return m.object
    return None


def _dominant_bone(ob, arm):
    """对象上权重总和最大的那根骨骼（且该名字确实是骨架里的骨头）"""
    if arm is None:
        return None
    bone_names = {b.name for b in arm.data.bones}
    if not bone_names:
        return None

    scores = {}
    gidx_to_name = {g.index: g.name for g in ob.vertex_groups}
    for v in ob.data.vertices:
        for g in v.groups:
            name = gidx_to_name.get(g.group)
            if name in bone_names and g.weight > 0.0:
                scores[name] = scores.get(name, 0.0) + g.weight
    if not scores:
        return None
    return max(scores.items(), key=lambda kv: kv[1])[0]


def _bone_parent(arm, bone_name):
    if arm is None or bone_name is None:
        return None
    b = arm.data.bones.get(bone_name)
    if b is None or b.parent is None:
        return None
    return b.parent.name


# ---------------------------------------------------------------------------
# 检测
# ---------------------------------------------------------------------------

def _collect_meshes(context, only_selected, include_hidden):
    out = []
    for ob in context.view_layer.objects:
        if ob.type != "MESH":
            continue
        if not include_hidden:
            if ob.hide_viewport or ob.hide_get():
                continue
            if not ob.visible_get():
                continue
        if only_selected and not ob.select_get():
            continue
        if len(ob.data.vertices) == 0:
            continue
        out.append(ob)
    return out


def _find_pairs(objs, tol, depsgraph):
    """返回 [(a, b, [a 的顶点索引])]：a 的这批顶点贴着 b"""
    if len(objs) < 2:
        return []

    coords = {}
    bboxes = {}
    for ob in objs:
        c = _world_coords(ob)
        if len(c) == 0:
            continue
        coords[ob.name] = c
        bboxes[ob.name] = _bbox(c)

    names = list(coords.keys())
    raw = []
    for i, a in enumerate(names):
        oa = objs[names.index(a)]
        for b in names[i + 1:]:
            ob_ = objs[names.index(b)]
            # 包围盒粗筛：离得远的不做逐点查询
            if _bbox_gap(bboxes[a], bboxes[b]) > tol:
                continue
            hits_ab = _seam_between(oa, ob_, tol, depsgraph)
            if hits_ab:
                raw.append((a, b, hits_ab))
            hits_ba = _seam_between(ob_, oa, tol, depsgraph)
            if hits_ba:
                raw.append((b, a, hits_ba))
    return raw


def _resolve_direction(raw_pairs, objs, tol, depsgraph):
    """把双向命中收敛成单向边：子骨骼的块吸到父骨骼的块。

    同一对里命中顶点更多的那一侧作为默认方向，再用骨骼父子关系翻正。
    """
    objs_by_name = {o.name: o for o in objs}
    candidates = {}
    for a, b, hits in raw_pairs:
        key = tuple(sorted((a, b)))
        if key not in candidates or len(hits) > candidates[key][2]:
            candidates[key] = (a, b, len(hits))

    out = []
    for (_n1, _n2), (a, b, _cnt) in candidates.items():
        oa, ob_ = objs_by_name.get(a), objs_by_name.get(b)
        if oa is None or ob_ is None:
            continue

        src, dst = a, b
        arm_a, arm_b = _armature_of(oa), _armature_of(ob_)
        if arm_a is not None and arm_a is arm_b:
            bone_a = _dominant_bone(oa, arm_a)
            bone_b = _dominant_bone(ob_, arm_b)
            pa = _bone_parent(arm_a, bone_a)
            pb = _bone_parent(arm_a, bone_b)
            if pb == bone_a:        # b 挂在 a 的骨头上 → b 吸 a
                src, dst = b, a
            elif pa == bone_b:      # a 挂在 b 的骨头上 → a 吸 b
                pass  # 默认方向就是 a 吸 b
        hits = _seam_between(objs_by_name[src], objs_by_name[dst], tol, depsgraph)
        if hits:
            out.append((src, dst, hits))
    return out


def _break_cycles(pairs):
    """兜底：如果方向图里有环，删掉成环的那条边"""
    edges = {(s, d): h for s, d, h in pairs}
    graph = {}
    for s, d in edges:
        graph.setdefault(s, set()).add(d)

    def has_path(start, target, seen=None):
        if seen is None:
            seen = set()
        if start == target:
            return True
        if start in seen:
            return False
        seen.add(start)
        return any(has_path(nxt, target, seen) for nxt in graph.get(start, ()))

    removed = []
    for (s, d) in list(edges.keys()):
        graph[s].discard(d)
        if has_path(d, s):
            removed.append((s, d))
            edges.pop((s, d), None)
        else:
            graph[s].add(d)
    if removed:
        _log(f"去掉成环的接缝：{removed}")
    return [(s, d, h) for (s, d), h in edges.items()]


# ---------------------------------------------------------------------------
# 应用 / 清除
# ---------------------------------------------------------------------------

def _apply_link(src_ob, dst_ob, hits, strength):
    gname = GROUP_PREFIX + dst_ob.name

    # 清掉同名旧组，重新建
    old = src_ob.vertex_groups.get(gname)
    if old:
        src_ob.vertex_groups.remove(old)
    vg = src_ob.vertex_groups.new(name=gname)
    vg.add(list(hits), float(strength), "REPLACE")

    # 移除同名旧修改器
    for m in list(src_ob.modifiers):
        if m.name.startswith(MOD_PREFIX):
            src_ob.modifiers.remove(m)

    mod = src_ob.modifiers.new(MOD_PREFIX, "SHRINKWRAP")
    mod.target = dst_ob
    mod.wrap_method = "NEAREST_SURFACEPOINT"
    mod.wrap_mode = "ON_SURFACE"
    mod.offset = 0.0
    mod.vertex_group = gname
    mod.show_viewport = bpy.context.scene.bsl_enabled
    mod.show_render = bpy.context.scene.bsl_enabled

    # 放到修改器栈末尾：等骨架、细分都算完再吸附
    idx = src_ob.modifiers.find(mod.name)
    if idx >= 0 and idx != len(src_ob.modifiers) - 1:
        src_ob.modifiers.move(idx, len(src_ob.modifiers) - 1)
    return mod


def _clear_all(context):
    count = 0
    for ob in bpy.data.objects:
        if ob.type != "MESH":
            continue
        for m in list(ob.modifiers):
            if m.name.startswith(MOD_PREFIX):
                ob.modifiers.remove(m)
                count += 1
        for g in list(ob.vertex_groups):
            if g.name.startswith(GROUP_PREFIX):
                ob.vertex_groups.remove(g)
    _PAIRS.clear()
    return count


# ---------------------------------------------------------------------------
# 属性
# ---------------------------------------------------------------------------

class BSL_SeamItem(PropertyGroup):
    src: StringProperty(name="子")
    dst: StringProperty(name="父")
    count: IntProperty(name="顶点数", default=0)


def _on_enabled(self, context):
    for ob in bpy.data.objects:
        if ob.type != "MESH":
            continue
        for m in ob.modifiers:
            if m.name.startswith(MOD_PREFIX):
                m.show_viewport = self.bsl_enabled
                m.show_render = self.bsl_enabled
    _tag_redraw()


def _on_strength(self, context):
    s = max(0.0, min(1.0, self.bsl_strength))
    for src, dst, hits in _PAIRS:
        ob = bpy.data.objects.get(src)
        if ob is None:
            continue
        vg = ob.vertex_groups.get(GROUP_PREFIX + dst)
        if vg is None:
            continue
        vg.remove(range(len(ob.data.vertices)))
        vg.add(list(hits), s, "REPLACE")
    _tag_redraw()


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------

class BSL_OT_detect(Operator):
    """扫描贴在一起的身体块，找出接缝"""

    bl_idname = "bsl.detect"
    bl_label = "检测接缝"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        scene = context.scene
        t0 = time.time()
        objs = _collect_meshes(
            context, scene.bsl_only_selected, scene.bsl_include_hidden
        )
        if len(objs) < 2:
            self.report({"WARNING"}, "至少要有两个网格对象")
            return {"CANCELLED"}

        # 在静止姿态下检测：用户可能正摆着姿势，那时接缝早就裂开了
        armatures = {_armature_of(o) for o in objs}
        armatures.discard(None)
        restore = {}
        if scene.bsl_detect_at_rest:
            for arm in armatures:
                restore[arm] = arm.data.pose_position
                arm.data.pose_position = "REST"
            context.view_layer.update()

        try:
            dg = context.evaluated_depsgraph_get()
            raw = _find_pairs(objs, scene.bsl_tolerance, dg)
            pairs = _break_cycles(
                _resolve_direction(raw, objs, scene.bsl_tolerance, dg)
            )
        finally:
            for arm, pos in restore.items():
                arm.data.pose_position = pos
            if restore:
                context.view_layer.update()

        global _PAIRS
        _PAIRS = pairs

        scene.bsl_pairs.clear()
        for src, dst, hits in sorted(pairs, key=lambda p: -len(p[2])):
            item = scene.bsl_pairs.add()
            item.src = src
            item.dst = dst
            item.count = len(hits)

        total_v = sum(len(h) for _, _, h in pairs)
        scene.bsl_stats = (
            f"{len(pairs)} 处接缝 / {total_v} 个接缝顶点 / "
            f"{len({s for s, _, _ in pairs} | {d for _, d, _ in pairs})} 个对象"
        )
        _tag_redraw()
        self.report(
            {"INFO"}, f"{time.time() - t0:.2f}s · {len(pairs)} 处接缝，{total_v} 个接缝顶点"
        )
        _log(scene.bsl_stats)
        return {"FINISHED"}


class BSL_OT_link(Operator):
    """给检测到的接缝生成连接（Shrinkwrap 吸附）"""

    bl_idname = "bsl.link"
    bl_label = "生成连接"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def execute(self, context):
        scene = context.scene
        if not _PAIRS:
            self.report({"WARNING"}, "先检测一次接缝")
            return {"CANCELLED"}

        made = 0
        for src, dst, hits in _PAIRS:
            so = bpy.data.objects.get(src)
            do = bpy.data.objects.get(dst)
            if so is None or do is None:
                continue
            _apply_link(so, do, hits, scene.bsl_strength)
            made += 1

        scene.bsl_enabled = True
        scene.bsl_stats = f"已连接 {made} 处接缝（可随时关掉）"
        _tag_redraw()
        self.report({"INFO"}, scene.bsl_stats)
        return {"FINISHED"}


class BSL_OT_clear(Operator):
    """清除所有连接修改器与接缝顶点组，资产回到原样"""

    bl_idname = "bsl.clear"
    bl_label = "清除连接"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        n = _clear_all(context)
        context.scene.bsl_pairs.clear()
        context.scene.bsl_stats = f"已清除 {n} 个连接修改器"
        _tag_redraw()
        self.report({"INFO"}, context.scene.bsl_stats)
        return {"FINISHED"}


class BSL_OT_toggle(Operator):
    """开关连接效果（视口 + 渲染）"""

    bl_idname = "bsl.toggle"
    bl_label = "开关连接"

    def execute(self, context):
        s = context.scene
        s.bsl_enabled = not s.bsl_enabled
        _tag_redraw()
        return {"FINISHED"}


class BSL_OT_select_pair(Operator):
    """选中这一对对象"""

    bl_idname = "bsl.select_pair"
    bl_label = "选中这对"
    bl_options = {"REGISTER", "UNDO"}

    index: IntProperty(default=-1)

    def execute(self, context):
        scene = context.scene
        idx = self.index if self.index >= 0 else scene.bsl_pairs_active
        if not (0 <= idx < len(scene.bsl_pairs)):
            return {"CANCELLED"}
        item = scene.bsl_pairs[idx]
        for ob in context.view_layer.objects:
            ob.select_set(False)
        first = None
        for name in (item.src, item.dst):
            ob = bpy.data.objects.get(name)
            if ob:
                ob.select_set(True)
                first = first or ob
        if first:
            context.view_layer.objects.active = first
        return {"FINISHED"}


class BSL_OT_isolate(Operator):
    """临时只看这一对（框选视图）"""

    bl_idname = "bsl.isolate"
    bl_label = "聚焦这对"
    bl_options = {"REGISTER", "UNDO"}

    index: IntProperty(default=-1)

    def execute(self, context):
        bpy.ops.bsl.select_pair(index=self.index)
        screen = getattr(context, "screen", None)
        if screen:
            for area in screen.areas:
                if area.type != "VIEW_3D":
                    continue
                with context.temp_override(area=area):
                    try:
                        bpy.ops.view3d.view_selected()
                    except Exception:
                        pass
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

class BSL_UL_pairs(UIList):
    def draw_item(self, context, layout, data, item, icon, active_data,
                  active_propname, index):
        row = layout.row(align=True)
        row.label(text=f"{item.src}", icon="BONE_DATA")
        row.label(text="<-", icon="FORWARD")
        row.label(text=f"{item.dst}")
        row.label(text=f"{item.count}", icon="VERTEXSEL")


class BSL_PT_main(Panel):
    bl_label = "接缝连接"
    bl_idname = "BSL_PT_main"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = _CATEGORY

    def draw_header(self, context):
        self.layout.label(text="", icon="MOD_SHRINKWRAP")

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        col = layout.column(align=True)

        box = col.box()
        box.label(text="检测设置", icon="SETTINGS")
        c = box.column(align=True)
        c.prop(scene, "bsl_tolerance", text="接缝容差")
        row = c.row(align=True)
        row.prop(scene, "bsl_only_selected", toggle=True, text="仅选中")
        row.prop(scene, "bsl_include_hidden", toggle=True, text="含隐藏")
        c.prop(scene, "bsl_detect_at_rest", toggle=True, text="静止姿态检测")

        col.separator()
        r = col.row(align=True)
        r.scale_y = 1.5
        r.operator("bsl.detect", icon="VIEWZOOM")
        col.operator("bsl.link", icon="MOD_SHRINKWRAP")

        # 总开关
        col.separator()
        box = col.box()
        row = box.row(align=True)
        row.scale_y = 1.3
        row.prop(scene, "bsl_enabled", text="连接效果", toggle=True,
                 icon="HIDE_OFF" if scene.bsl_enabled else "HIDE_ON")
        box.prop(scene, "bsl_strength", text="强度", slider=True)

        if scene.bsl_stats:
            col.separator()
            col.label(text=scene.bsl_stats, icon="INFO")

        n = len(scene.bsl_pairs)
        if n:
            col.separator()
            col.label(text=f"接缝（{n} 处）", icon="SORT_DESC")
            col.template_list(
                "BSL_UL_pairs", "",
                scene, "bsl_pairs",
                scene, "bsl_pairs_active",
                rows=5,
            )
            row = col.row(align=True)
            row.operator("bsl.select_pair", text="选中", icon="RESTRICT_SELECT_OFF")
            row.operator("bsl.isolate", text="聚焦", icon="ZOOM_IN")

        col.separator()
        col.operator("bsl.clear", icon="TRASH")


class BSL_PT_help(Panel):
    bl_label = "这是什么 / 怎么用"
    bl_idname = "BSL_PT_help"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = _CATEGORY
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        col = layout.column(align=True)
        col.scale_y = 0.85
        col.label(text="分块身体 + 刚性绑骨 = 摆姿势就散架", icon="ERROR")
        col.label(text="本插件在接缝处加 Shrinkwrap 吸附，", icon="DOT")
        col.label(text="把裂开的缝拉回去。不改权重、不合并物体。", icon="DOT")
        col.separator()
        col.label(text="1. 检测接缝 → 看列表确认配对", icon="FORWARD")
        col.label(text="2. 生成连接 → 摆姿势验证", icon="FORWARD")
        col.label(text="3. 关掉「连接效果」= 回到原始状态", icon="FORWARD")
        col.separator()
        col.label(text="方向：子骨骼的块吸到父骨骼的块（无环）", icon="BONE_DATA")
        col.label(text="容差 0.001 = 1mm（米制）", icon="DOT")
        col.label(text="强度 1.0 = 完全贴合；0.5 = 拉一半", icon="DOT")


# ---------------------------------------------------------------------------
# 注册
# ---------------------------------------------------------------------------

_classes = (
    BSL_SeamItem,
    BSL_UL_pairs,
    BSL_OT_detect,
    BSL_OT_link,
    BSL_OT_clear,
    BSL_OT_toggle,
    BSL_OT_select_pair,
    BSL_OT_isolate,
    BSL_PT_main,
    BSL_PT_help,
)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)

    s = bpy.types.Scene
    s.bsl_tolerance = FloatProperty(
        name="接缝容差",
        description="两个块的顶点在世界坐标下距离小于它就算贴在一起",
        default=0.001,
        min=0.0,
        soft_max=0.05,
        precision=4,
        step=0.001,
        subtype="DISTANCE",
    )
    s.bsl_only_selected = BoolProperty(name="仅选中", default=False)
    s.bsl_include_hidden = BoolProperty(name="含隐藏", default=False)
    s.bsl_detect_at_rest = BoolProperty(
        name="静止姿态检测",
        default=True,
        description="检测时临时切到 rest pose。摆着姿势检测会看到已经裂开的缝，抓不准",
    )
    s.bsl_enabled = BoolProperty(
        name="连接效果", default=True, update=_on_enabled
    )
    s.bsl_strength = FloatProperty(
        name="强度", default=1.0, min=0.0, max=1.0,
        subtype="FACTOR", update=_on_strength,
    )
    s.bsl_stats = StringProperty(name="统计", default="")
    s.bsl_pairs = CollectionProperty(type=BSL_SeamItem)
    s.bsl_pairs_active = IntProperty(name="当前接缝", default=-1)

    _log(f"registered v{'.'.join(map(str, bl_info['version']))}")


def unregister():
    global _PAIRS
    _PAIRS = []
    s = bpy.types.Scene
    for prop in (
        "bsl_tolerance", "bsl_only_selected", "bsl_include_hidden",
        "bsl_detect_at_rest", "bsl_enabled", "bsl_strength", "bsl_stats",
        "bsl_pairs", "bsl_pairs_active",
    ):
        if hasattr(s, prop):
            delattr(s, prop)
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
    _log("unregistered")


if __name__ == "__main__":
    register()
