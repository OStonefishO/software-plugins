# SPDX-License-Identifier: GPL-3.0-or-later
"""
Topo Doctor / 拓扑医生
======================

把"拓扑有问题但看不出来"变成"一眼看到红黄蓝"。

检查 9 类问题，每类一个颜色，直接画在模型上：

    红    非流形边     （三段以上面共用，导出/布尔后最常见）
    橙    破洞边界     （开放边，法线计算会错）
    黄    三角面       （细分后会出褶皱）
    紫    N-gon        （>4 边面，形变会扭曲）
    青    极点         （连接边数 ≠ 4，细分后会凹/鼓）
    粉    零面积面     （退化面，法线是坏的）
    绿    松散点/边    （不属于任何面）
    蓝    重叠面       （顶点集合完全相同的面）
    白    扭转面       （法线朝向与邻居相反）

一键修复：合并重点 / 填洞 / 三角化 / 反转法线 / 删松散 / 删退化面

安装：Edit > Preferences > Add-ons > Install from Disk...
"""

bl_info = {
    "name": "Topo Doctor (拓扑医生)",
    "author": "Xs",
    "version": (1, 0, 0),
    "blender": (4, 0, 0),
    "location": "View3D > Sidebar(N) > 拓扑医生",
    "description": "9 类拓扑问题可视化检查 + 分项修复（非流形/破洞/三角/ngon/极点/退化面等）",
    "category": "Mesh",
}

import bpy
import bmesh
import math
from collections import defaultdict
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty
from bpy.types import Operator, Panel, PropertyGroup

# 问题类型 -> (标签, 颜色 RGBA, 图标)
ISSUES = [
    ("non_manifold", "非流形边", (1.00, 0.15, 0.15, 1), "ERROR"),
    ("boundary",     "破洞边界", (1.00, 0.50, 0.10, 1), "MESH_CIRCLE"),
    ("tri",          "三角面",   (1.00, 0.90, 0.15, 1), "MESH_TRIANGLE"),
    ("ngon",         "N-gon",    (0.65, 0.25, 0.95, 1), "MESH_GRID"),
    ("pole",         "极点",     (0.20, 0.90, 0.95, 1), "VERTEXSEL"),
    ("zero_area",    "零面积面", (0.98, 0.35, 0.75, 1), "SNAP_FACE"),
    ("loose",        "松散点边", (0.25, 0.85, 0.35, 1), "DOT"),
    ("dup_face",     "重叠面",   (0.25, 0.45, 1.00, 1), "FACESEL"),
    ("flipped",      "扭转面",   (1.00, 1.00, 1.00, 1), "NORMALS_FACE"),
]
ISSUE_KEYS = [i[0] for i in ISSUES]
ISSUE_MAP = {i[0]: i for i in ISSUES}

COLOR_LAYER = "TopoDoctor"


# ---------------------------------------------------------------------------
# 分析
# ---------------------------------------------------------------------------

def analyze_mesh(me):
    """返回 {类型: 数量} 和 详细索引"""
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    res = {k: [] for k in ISSUE_KEYS}

    # --- 边类问题 ---
    for e in bm.edges:
        if len(e.link_faces) > 2:
            res["non_manifold"].append(e.index)
        elif e.is_boundary:
            res["boundary"].append(e.index)

    # --- 面类问题 ---
    for f in bm.faces:
        n = len(f.verts)
        if n == 3:
            res["tri"].append(f.index)
        elif n > 4:
            res["ngon"].append(f.index)
        if f.calc_area() < 1e-9:
            res["zero_area"].append(f.index)
        # 扭转：与邻居法线点积 < 0
        for e in f.edges:
            for nf in e.link_faces:
                if nf.index != f.index and f.normal.dot(nf.normal) < -0.05:
                    res["flipped"].append(f.index)
                    break

    # --- 重叠面（顶点集合相同）---
    seen = {}
    for f in bm.faces:
        key = tuple(sorted(v.index for v in f.verts))
        if key in seen:
            res["dup_face"].append(f.index)
            res["dup_face"].append(seen[key])
        else:
            seen[key] = f.index

    # --- 极点（非 4 连接，且不是边界点）---
    for v in bm.verts:
        if v.is_boundary:
            continue
        n = len(v.link_edges)
        if n != 4:
            res["pole"].append(v.index)

    # --- 松散 ---
    for v in bm.verts:
        if not v.link_faces:
            res["loose"].append(v.index)
    for e in bm.edges:
        if not e.link_faces:
            res["loose"].append(e.index)

    # 去重
    for k in res:
        res[k] = sorted(set(res[k]))

    counts = {k: len(v) for k, v in res.items()}
    bm.free()
    return counts, res


def face_issue_map(me, detail):
    """面索引 -> 问题类型（用于上色）"""
    m = {}
    for f in detail.get("tri", []):
        m[f] = "tri"
    for f in detail.get("ngon", []):
        m[f] = "ngon"
    for f in detail.get("zero_area", []):
        m[f] = "zero_area"
    for f in detail.get("dup_face", []):
        m[f] = "dup_face"
    for f in detail.get("flipped", []):
        m[f] = "flipped"
    # 边类：把边连的面标上
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.faces.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    for ei in detail.get("non_manifold", []):
        if ei < len(bm.edges):
            for f in bm.edges[ei].link_faces:
                m.setdefault(f.index, "non_manifold")
    for ei in detail.get("boundary", []):
        if ei < len(bm.edges):
            for f in bm.edges[ei].link_faces:
                m.setdefault(f.index, "boundary")
    bm.free()
    return m


def apply_color_marks(obj, detail, enabled):
    """把问题画成顶点色"""
    me = obj.data
    if COLOR_LAYER in me.color_attributes:
        me.color_attributes.remove(me.color_attributes[COLOR_LAYER])

    attr = me.color_attributes.new(COLOR_LAYER, "BYTE_COLOR", "CORNER")
    default = (0.55, 0.55, 0.58, 1.0)
    colors = [default] * (len(me.loops))

    fmap = face_issue_map(me, detail)
    for poly in me.polygons:
        kind = fmap.get(poly.index)
        if kind and kind in enabled:
            col = ISSUE_MAP[kind][2]
        else:
            col = default
        for li in range(poly.loop_start, poly.loop_start + poly.loop_total):
            colors[li] = col

    flat = []
    for c in colors:
        flat.extend(c)
    attr.data.foreach_set("color", flat)
    me.update()


# ---------------------------------------------------------------------------
# 修复
# ---------------------------------------------------------------------------

def fix_merge(obj, dist=0.0001):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    before = len(bm.verts)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=dist)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return before - len(obj.data.vertices)


def fix_holes(obj, rounds=6):
    """多轮填洞：一次 holes_fill 往往填不完，边填边出新边界"""
    total = 0
    for _ in range(rounds):
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        edges = [e for e in bm.edges if e.is_boundary]
        if not edges:
            bm.free()
            break
        before = len(edges)
        try:
            bmesh.ops.holes_fill(bm, edges=edges, sides=0)
        except Exception:
            try:
                bmesh.ops.triangle_fill(bm, use_beauty=True, edges=edges)
            except Exception:
                bm.free()
                break
        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()
        after = len([e for e in _bm_edges(obj) if e])
        total += 1
        # 再数一遍边界，没减少就停
        bm2 = bmesh.new()
        bm2.from_mesh(obj.data)
        left = len([e for e in bm2.edges if e.is_boundary])
        bm2.free()
        if left >= before:
            break
    return total


def _bm_edges(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    r = list(bm.edges)
    bm.free()
    return r


def fix_nonmanifold(obj):
    """删掉共用 >2 面的边上"多余"的面（保留面积最大的两个）"""
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    n = 0
    for _ in range(8):
        bad = [e for e in bm.edges if len(e.link_faces) > 2]
        if not bad:
            break
        drop = []
        for e in bad:
            fs = sorted(e.link_faces, key=lambda f: f.calc_area(), reverse=True)
            drop.extend(fs[2:])        # 只留最大的两个
        drop = list({f for f in drop if f.is_valid})
        if not drop:
            break
        n += len(drop)
        bmesh.ops.delete(bm, geom=drop, context="FACES")
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return n


def fix_merge(obj, dist=0.0001):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    before = len(bm.verts)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=dist)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return before - len(obj.data.vertices)


def fix_holes(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    edges = [e for e in bm.edges if e.is_boundary]
    n = len(edges) // 4
    if edges:
        try:
            bmesh.ops.holes_fill(bm, edges=edges, sides=0)
        except Exception:
            bmesh.ops.triangle_fill(bm, use_beauty=True, edges=edges)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return n


def fix_triangulate(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    ngons = [f for f in bm.faces if len(f.verts) > 4]
    if ngons:
        bmesh.ops.triangulate(bm, faces=ngons, quad_method="BEAUTY", ngon_method="BEAUTY")
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return len(ngons)


def fix_normals(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return 1


def fix_loose(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    loose_v = [v for v in bm.verts if not v.link_faces]
    loose_e = [e for e in bm.edges if not e.link_faces]
    n = len(loose_v) + len(loose_e)
    if loose_e:
        bmesh.ops.delete(bm, geom=loose_e, context="EDGES")
    if loose_v:
        bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return n


def fix_degenerate(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    deg = [f for f in bm.faces if f.calc_area() < 1e-9]
    n = len(deg)
    if deg:
        bmesh.ops.delete(bm, geom=deg, context="FACES")
    bmesh.ops.dissolve_degenerate(bm, dist=1e-6, edges=bm.edges[:])
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return n


def fix_dup_faces(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    seen = {}
    drop = []
    for f in bm.faces:
        key = tuple(sorted(v.index for v in f.verts))
        if key in seen:
            drop.append(f)
        else:
            seen[key] = f
    n = len(drop)
    if drop:
        bmesh.ops.delete(bm, geom=drop, context="FACES")
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return n


FIXERS = [
    ("merge",        "合并重复顶点", fix_merge),
    ("nonmanifold",  "修非流形边",   fix_nonmanifold),
    ("holes",        "填补破洞",     fix_holes),
    ("tri",          "三角化 N-gon", fix_triangulate),
    ("normals",      "重算法线",     fix_normals),
    ("loose",        "删除松散几何", fix_loose),
    ("degenerate",   "删除退化面",   fix_degenerate),
    ("dup",          "删除重叠面",   fix_dup_faces),
]


# ---------------------------------------------------------------------------
# 属性
# ---------------------------------------------------------------------------

def _issue_prop(key):
    return BoolProperty(
        name=ISSUE_MAP[key][1], default=True,
        description=f"是否检查「{ISSUE_MAP[key][1]}」",
    )


# ---------------------------------------------------------------------------
# Operator
# ---------------------------------------------------------------------------

def _targets(context):
    obs = [o for o in context.selected_objects if o.type == "MESH"]
    if not obs and context.active_object and context.active_object.type == "MESH":
        obs = [context.active_object]
    return obs


class TD_OT_check(Operator):
    """体检：检查所有拓扑问题并上色标记"""

    bl_idname = "td.check"
    bl_label = "拓扑体检"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        sc = context.scene
        obs = _targets(context)
        if not obs:
            self.report({"WARNING"}, "先选一个网格物体")
            return {"CANCELLED"}

        enabled = {k for k in ISSUE_KEYS if getattr(sc, "td_on_" + k, True)}
        total = defaultdict(int)
        for ob in obs:
            counts, detail = analyze_mesh(ob.data)
            active_detail = {k: v for k, v in detail.items() if k in enabled}
            apply_color_marks(ob, active_detail, enabled)
            for k, c in counts.items():
                if k in enabled:
                    total[k] += c

        # 存统计
        sc.td_counts_json = str(dict(total))
        sc.td_total = sum(total.values())

        msg = "  ".join(f"{ISSUE_MAP[k][1]}:{total[k]}" for k in ISSUE_KEYS if total[k])
        self.report({"INFO"}, f"共 {sc.td_total} 处问题" + (f" | {msg}" if msg else ""))
        return {"FINISHED"}


class TD_OT_clear_marks(Operator):
    """清除颜色标记"""

    bl_idname = "td.clear_marks"
    bl_label = "清除标记"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        for ob in _targets(context):
            if COLOR_LAYER in ob.data.color_attributes:
                ob.data.color_attributes.remove(ob.data.color_attributes[COLOR_LAYER])
        return {"FINISHED"}


class TD_OT_fix(Operator):
    """修复指定的某一类问题"""

    bl_idname = "td.fix"
    bl_label = "修复"
    bl_options = {"REGISTER", "UNDO"}

    kind: EnumProperty(
        name="类型",
        items=[(k, label, label) for k, label, _fn in FIXERS],
    )

    def execute(self, context):
        obs = _targets(context)
        if not obs:
            self.report({"WARNING"}, "先选一个网格")
            return {"CANCELLED"}
        fn = dict((k, f) for k, _l, f in FIXERS)[self.kind]
        n = 0
        for ob in obs:
            try:
                n += fn(ob)
            except Exception as exc:
                self.report({"ERROR"}, f"{ob.name}: {exc}")
        self.report({"INFO"}, f"修复完成（约 {n} 处）")
        return {"FINISHED"}


class TD_OT_fix_all(Operator):
    """一键修复：按安全顺序跑全部修复"""

    bl_idname = "td.fix_all"
    bl_label = "一键全修"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obs = _targets(context)
        if not obs:
            self.report({"WARNING"}, "先选一个网格")
            return {"CANCELLED"}
        order = ["merge", "degenerate", "dup", "loose", "nonmanifold", "holes", "normals", "tri"]
        table = dict((k, f) for k, _l, f in FIXERS)
        rounds = 0
        for ob in obs:
            for key in order:
                try:
                    rounds += table[key](ob)
                except Exception as exc:
                    print(f"[TD] {key} on {ob.name}: {exc}")
        self.report({"INFO"}, f"全修完成（约 {rounds} 处），建议再体检一次")
        return {"FINISHED"}


class TD_OT_select_issues(Operator):
    """把有问题的面/点选中（方便手动处理）"""

    bl_idname = "td.select_issues"
    bl_label = "选中问题元素"
    bl_options = {"REGISTER", "UNDO"}

    kind: EnumProperty(
        name="类型",
        items=[(k, ISSUE_MAP[k][1], ISSUE_MAP[k][1]) for k in ISSUE_KEYS],
    )

    def execute(self, context):
        obs = _targets(context)
        if not obs:
            return {"CANCELLED"}
        ob = obs[0]
        counts, detail = analyze_mesh(ob.data)
        me = ob.data
        for v in me.vertices:
            v.select = False
        for e in me.edges:
            e.select = False
        for p in me.polygons:
            p.select = False

        k = self.kind
        idx = set(detail.get(k, []))
        if k in ("non_manifold", "boundary"):
            for ei in idx:
                if ei < len(me.edges):
                    me.edges[ei].select = True
        elif k == "pole":
            for vi in idx:
                if vi < len(me.vertices):
                    me.vertices[vi].select = True
        else:
            for fi in idx:
                if fi < len(me.polygons):
                    me.polygons[fi].select = True
        me.update()
        self.report({"INFO"}, f"已选中 {len(idx)} 个「{ISSUE_MAP[k][1]}」")
        return {"FINISHED"}


class TD_OT_report(Operator):
    """输出详细报告到信息面板"""

    bl_idname = "td.report"
    bl_label = "查看报告"

    def execute(self, context):
        obs = _targets(context)
        lines = []
        for ob in obs:
            counts, _d = analyze_mesh(ob.data)
            bad = {k: v for k, v in counts.items() if v}
            lines.append(f"{ob.name}: " + (", ".join(f"{ISSUE_MAP[k][1]}={v}" for k, v in bad.items()) or "干净"))
        print("\n===== 拓扑医生报告 =====")
        for ln in lines:
            print(" ", ln)
        print("========================\n")
        self.report({"INFO"}, f"报告已打印（{len(obs)} 个物体）")
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# 面板
# ---------------------------------------------------------------------------

class TD_PT_main(Panel):
    bl_label = "拓扑医生"
    bl_idname = "TD_PT_main"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "拓扑医生"

    def draw_header(self, context):
        self.layout.label(text="", icon="MOD_EDGESPLIT")

    def draw(self, context):
        layout = self.layout
        sc = context.scene

        col = layout.column(align=True)
        col.scale_y = 1.3
        col.operator("td.check", icon="VIEWZOOM", text="拓扑体检 (标记上色)")
        col.operator("td.fix_all", icon="SHADERFX", text="一键全修")
        col.operator("td.clear_marks", icon="X", text="清除标记")

        # 计数
        box = layout.box()
        box.label(text=f"问题总数：{sc.td_total}", icon="INFO")
        try:
            import json
            data = json.loads(sc.td_counts_json) if sc.td_counts_json else {}
        except Exception:
            data = {}
        col2 = box.column(align=True)
        col2.scale_y = 0.85
        for k in ISSUE_KEYS:
            label, colr, icon = ISSUE_MAP[k][1], ISSUE_MAP[k][2], ISSUE_MAP[k][3]
            r = col2.row(align=True)
            r.label(text=f"  {label}", icon=icon)
            r.label(text=str(data.get(k, 0)))

        layout.separator()
        box2 = layout.box()
        box2.label(text="修复（分项）", icon="TOOL_SETTINGS")
        g = box2.column(align=True)
        for key, label, _fn in FIXERS:
            op = g.operator("td.fix", text=label)
            op.kind = key

        layout.separator()
        box3 = layout.box()
        box3.label(text="选中问题元素", icon="RESTRICT_SELECT_OFF")
        gg = box3.column(align=True)
        for k in ISSUE_KEYS:
            op = gg.operator("td.select_issues", text=ISSUE_MAP[k][1])
            op.kind = k

        layout.separator()
        layout.operator("td.report", icon="TEXT", text="打印报告")


class TD_PT_settings(Panel):
    bl_label = "检查项"
    bl_idname = "TD_PT_settings"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "拓扑医生"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        sc = context.scene
        col = layout.column(align=True)
        for k in ISSUE_KEYS:
            label = ISSUE_MAP[k][1]
            col.prop(sc, "td_on_" + k, text=label)


# ---------------------------------------------------------------------------
# 注册
# ---------------------------------------------------------------------------

_classes = (
    TD_OT_check,
    TD_OT_clear_marks,
    TD_OT_fix,
    TD_OT_fix_all,
    TD_OT_select_issues,
    TD_OT_report,
    TD_PT_main,
    TD_PT_settings,
)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)

    for k in ISSUE_KEYS:
        setattr(bpy.types.Scene, "td_on_" + k, _issue_prop(k))

    bpy.types.Scene.td_counts_json = bpy.props.StringProperty(default="")
    bpy.types.Scene.td_total = bpy.props.IntProperty(default=0)
    print("[TD] 拓扑医生 registered")


def unregister():
    for k in ISSUE_KEYS:
        p = "td_on_" + k
        if hasattr(bpy.types.Scene, p):
            delattr(bpy.types.Scene, p)
    for p in ("td_counts_json", "td_total"):
        if hasattr(bpy.types.Scene, p):
            delattr(bpy.types.Scene, p)
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
    print("[TD] unregistered")


if __name__ == "__main__":
    register()
