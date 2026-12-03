# SPDX-License-Identifier: GPL-3.0-or-later
"""
UV Live Paint / UV 实时绘画联动
==============================

在 Krita / Photoshop / 任何画图软件里画，Blender 实时看到。

工作流
------
1. 选中物体 → 「生成绘画底图」：导出 UV 布局（带线框）到 PNG/TGA
2. 自动拉起源图，用 Krita / PS 打开
3. 在 Blender 里点「开始同步」
4. 你在画图软件里画，**存盘** → Blender 自动重载纹理 → 模型上立刻变

为什么是"存盘触发"而不是逐笔实时
--------------------------------
Krita 有 Python 插件 API，能做到笔刷释放就推送（socket）。
PS 的 UXP 插件也能连 WebSocket，但两者要分别写插件、分别安装。

所以本插件走**文件监听**这条路：
  - 零插件、零端口、任何画图软件通用
  - Krita 设「自动保存」到 1 秒，体验就接近实时
  - PS 按 Ctrl+S，立刻同步

想更实时？面板里有「高频轮询」开关（0.15 秒扫一次）。
"""

bl_info = {
    "name": "UV Live Paint (UV实时绘画联动)",
    "author": "Xs",
    "version": (1, 0, 0),
    "blender": (4, 0, 0),
    "location": "View3D > Sidebar(N) > UV绘画",
    "description": "导出 UV 底图，在 Krita/PS 里画，Blender 自动重载纹理",
    "category": "Material",
}

import bpy
import os
import subprocess
import time
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy.types import Operator, Panel, PropertyGroup

# 已知的绘图软件
PAINTERS = [
    ("KRITA", "Krita", ""),
    ("PHOTOSHOP", "Photoshop", ""),
    ("CUSTOM", "自定义", ""),
]

KRITA_EXE = r"D:\软件\krita\Krita (x64)\bin\krita.exe"
PS_EXE = r"C:\Adobe Apps\Adobe-Photoshop-2025-26.7.0.15-m0nkrus\Adobe Photoshop 2025\Photoshop.exe"


def _find_exe(kind):
    if kind == "KRITA":
        for p in (KRITA_EXE, r"C:\Program Files\Krita (x64)\bin\krita.exe",
                  r"C:\Program Files\Krita\bin\krita.exe"):
            if os.path.isfile(p):
                return p
    if kind == "PHOTOSHOP":
        for p in (PS_EXE, r"C:\Program Files\Adobe\Adobe Photoshop 2025\Photoshop.exe"):
            if os.path.isfile(p):
                return p
    return None


# ---------------------------------------------------------------------------
# 状态（存在 Scene 上，随文件走）
# ---------------------------------------------------------------------------

def _default_dir():
    return bpy.utils.user_resource("DATAFILES", path="uv_live", create=True) or os.path.expanduser("~")


# ---------------------------------------------------------------------------
# 同步核心
# ---------------------------------------------------------------------------

def _draw_uv_layout(mesh, path, size, opacity):
    """自己画 UV 线框，不依赖 GPU / io_mesh_uv_layout

    Blender 的 uv.export_layout 走 GPUOffScreen，headless 会报
    "GPU functions for drawing requires the gpu module to be initialized"。
    这里用 numpy 直接往像素缓冲里画线，任何环境都能跑。
    """
    import numpy as np

    if not mesh.uv_layers:
        return False
    uv = mesh.uv_layers.active.data

    W = H = int(size)
    arr = np.zeros((H, W, 4), dtype=np.float32)
    arr[:, :, 0] = 0.12
    arr[:, :, 1] = 0.12
    arr[:, :, 2] = 0.14
    arr[:, :, 3] = 1.0

    # 线色：浅青，方便在深底上看清
    lc = (0.35, 0.85, 0.95, 1.0)

    def px(u, v):
        x = int(u * (W - 1))
        y = int(v * (H - 1))
        return max(0, min(W - 1, x)), max(0, min(H - 1, y))

    def line(x0, y0, x1, y1, width=2):
        n = int(max(abs(x1 - x0), abs(y1 - y0))) + 1
        if n <= 0:
            n = 1
        xs = np.linspace(x0, x1, n).astype(np.int32)
        ys = np.linspace(y0, y1, n).astype(np.int32)
        for dx in range(width):
            for dy in range(width):
                yy = np.clip(ys + dy, 0, H - 1)
                xx = np.clip(xs + dx, 0, W - 1)
                arr[yy, xx, 0] = lc[0] * opacity + arr[yy, xx, 0] * (1 - opacity)
                arr[yy, xx, 1] = lc[1] * opacity + arr[yy, xx, 1] * (1 - opacity)
                arr[yy, xx, 2] = lc[2] * opacity + arr[yy, xx, 2] * (1 - opacity)

    for poly in mesh.polygons:
        li = list(range(poly.loop_start, poly.loop_start + poly.loop_total))
        n = len(li)
        for i in range(n):
            a = li[i]
            b = li[(i + 1) % n]
            u1, v1 = uv[a].uv
            u2, v2 = uv[b].uv
            x1, y1 = px(u1, v1)
            x2, y2 = px(u2, v2)
            line(x1, y1, x2, y2)

    img = bpy.data.images.get("UVLive_Base")
    if img is not None:
        bpy.data.images.remove(img)
    img = bpy.data.images.new("UVLive_Base", W, H, alpha=True)
    img.pixels.foreach_set(arr.ravel())
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img.filepath_raw = path
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)
    return True


def _ensure_image(path, owner_mat=None):
    """拿到（或加载）绘画文件对应的 Blender 图像"""
    img = bpy.data.images.get(os.path.basename(path))
    if img is None:
        try:
            img = bpy.data.images.load(path, check_existing=True)
        except Exception:
            return None
    return img


def _bump_material(mat, img):
    """把图像接到材质的 Base Color（如果没有就用 UV 直接驱动）"""
    if mat is None:
        return False
    mat.use_nodes = True
    nt = mat.node_tree
    tex = None
    for n in nt.nodes:
        if n.type == "TEX_IMAGE" and getattr(n, "image", None) == img:
            tex = n
            break
    if tex is None:
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = img
        tex.location = (-600, 300)
        tex.label = "UVLivePaint"
    # 接到 Principled 的 Base Color
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.location = (0, 0)
        out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
        if out is None:
            out = nt.nodes.new("ShaderNodeOutputMaterial")
            out.location = (300, 0)
        nt.links.new(bsdf.outputs[0], out.inputs["Surface"])
    try:
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    except Exception:
        pass
    return True


def sync_tick():
    """定时器：检查文件是否变新，变了就重载"""
    try:
        sc = bpy.context.scene
        if not sc or not sc.uvl_running:
            return 1.0
        path = bpy.path.abspath(sc.uvl_path)
        if not path or not os.path.isfile(path):
            return max(0.2, sc.uvl_interval)

        mtime = os.path.getmtime(path)
        if mtime <= sc.uvl_last_mtime + 1e-6:
            return max(0.2, sc.uvl_interval)

        img = _ensure_image(path)
        if img is None:
            return max(0.2, sc.uvl_interval)

        img.reload()
        img.update()

        # 把图像接到所有选中物体的材质
        n = 0
        for ob in bpy.context.selected_objects:
            if ob.type != "MESH":
                continue
            for slot in ob.material_slots:
                if slot.material and _bump_material(slot.material, img):
                    n += 1

        # 触发视口重绘
        for area in bpy.context.screen.areas if bpy.context.screen else []:
            if area.type in {"VIEW_3D", "IMAGE_EDITOR"}:
                area.tag_redraw()

        sc.uvl_last_mtime = mtime
        sc.uvl_last_sync = time.strftime("%H:%M:%S")
        sc.uvl_sync_count += 1
        print(f"[UVL] synced {os.path.basename(path)} -> {n} material(s)")
    except Exception as exc:
        print(f"[UVL] tick error: {exc}")
    try:
        return max(0.15, bpy.context.scene.uvl_interval)
    except Exception:
        return 1.0


# ---------------------------------------------------------------------------
# Operator
# ---------------------------------------------------------------------------

class UVL_OT_make_base(Operator):
    """生成 UV 底图（带线框的空白画布），并写出到磁盘"""

    bl_idname = "uvl.make_base"
    bl_label = "生成绘画底图"
    bl_options = {"REGISTER"}

    def execute(self, context):
        sc = context.scene
        obs = [o for o in context.selected_objects if o.type == "MESH"]
        if not obs:
            self.report({"WARNING"}, "先选一个网格物体")
            return {"CANCELLED"}

        path = bpy.path.abspath(sc.uvl_path)
        if not path:
            self.report({"ERROR"}, "先设置输出文件路径")
            return {"CANCELLED"}
        os.makedirs(os.path.dirname(path), exist_ok=True)

        if not obs[0].data.uv_layers:
            self.report({"WARNING"}, "这个物体没有 UV，先展开")
            return {"CANCELLED"}

        try:
            ok = _draw_uv_layout(obs[0].data, path, sc.uvl_size, sc.uvl_opacity)
        except Exception as exc:
            self.report({"ERROR"}, f"导出失败: {exc}")
            return {"CANCELLED"}
        if not ok:
            self.report({"ERROR"}, "没有 UV 数据")
            return {"CANCELLED"}

        # 加载进 Blender 并接到材质
        img = _ensure_image(path)
        if img is None:
            self.report({"ERROR"}, "图像加载失败")
            return {"CANCELLED"}
        if img.size[0] != sc.uvl_size:
            img.scale(sc.uvl_size, sc.uvl_size)
        img.reload()

        for ob in obs:
            for slot in ob.material_slots:
                if slot.material:
                    _bump_material(slot.material, img)

        sc.uvl_last_mtime = os.path.getmtime(path) if os.path.isfile(path) else 0
        self.report({"INFO"}, f"底图已生成: {path}")
        return {"FINISHED"}


class UVL_OT_open_painter(Operator):
    """用绘图软件打开绘画文件"""

    bl_idname = "uvl.open_painter"
    bl_label = "用绘图软件打开"
    bl_options = {"REGISTER"}

    def execute(self, context):
        sc = context.scene
        path = bpy.path.abspath(sc.uvl_path)
        if not path or not os.path.isfile(path):
            self.report({"ERROR"}, "文件不存在，先生成底图")
            return {"CANCELLED"}

        exe = sc.uvl_custom_exe if sc.uvl_painter == "CUSTOM" else _find_exe(sc.uvl_painter)
        if not exe or not os.path.isfile(exe):
            # 退回到系统默认关联
            try:
                os.startfile(path)
                self.report({"INFO"}, "用系统默认程序打开了")
                return {"FINISHED"}
            except Exception as exc:
                self.report({"ERROR"}, f"找不到绘图软件，也没法用默认程序打开: {exc}")
                return {"CANCELLED"}

        try:
            subprocess.Popen([exe, path])
            self.report({"INFO"}, f"已启动 {os.path.basename(exe)}")
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class UVL_OT_start(Operator):
    """开始同步：文件一变就重载纹理"""

    bl_idname = "uvl.start"
    bl_label = "开始同步"
    bl_options = {"REGISTER"}

    def execute(self, context):
        sc = context.scene
        path = bpy.path.abspath(sc.uvl_path)
        if not path or not os.path.isfile(path):
            self.report({"ERROR"}, "先生成绘画底图")
            return {"CANCELLED"}
        sc.uvl_last_mtime = os.path.getmtime(path)
        sc.uvl_running = True
        # 注册定时器
        if not bpy.app.timers.is_registered(sync_tick):
            bpy.app.timers.register(sync_tick, first_interval=0.5, persistent=True)
        self.report({"INFO"}, f"同步已开启，每 {sc.uvl_interval:.2f}s 检查一次")
        return {"FINISHED"}


class UVL_OT_stop(Operator):
    """停止同步"""

    bl_idname = "uvl.stop"
    bl_label = "停止同步"
    bl_options = {"REGISTER"}

    def execute(self, context):
        context.scene.uvl_running = False
        if bpy.app.timers.is_registered(sync_tick):
            bpy.app.timers.unregister(sync_tick)
        self.report({"INFO"}, "同步已停止")
        return {"FINISHED"}


class UVL_OT_force_sync(Operator):
    """立刻重载一次（不用等文件变）"""

    bl_idname = "uvl.force_sync"
    bl_label = "立刻同步一次"
    bl_options = {"REGISTER"}

    def execute(self, context):
        sc = context.scene
        path = bpy.path.abspath(sc.uvl_path)
        if not path or not os.path.isfile(path):
            self.report({"ERROR"}, "文件不存在")
            return {"CANCELLED"}
        img = _ensure_image(path)
        if img is None:
            return {"CANCELLED"}
        img.reload()
        img.update()
        n = 0
        for ob in context.selected_objects:
            if ob.type == "MESH":
                for slot in ob.material_slots:
                    if slot.material and _bump_material(slot.material, img):
                        n += 1
        sc.uvl_sync_count += 1
        sc.uvl_last_sync = time.strftime("%H:%M:%S")
        self.report({"INFO"}, f"已重载，接到 {n} 个材质")
        return {"FINISHED"}


class UVL_OT_export_uv_txt(Operator):
    """把 UV 坐标导出成文本（给外部工具/自己写脚本用）"""

    bl_idname = "uvl.export_uv"
    bl_label = "导出 UV 坐标"
    bl_options = {"REGISTER"}

    def execute(self, context):
        obs = [o for o in context.selected_objects if o.type == "MESH"]
        if not obs:
            return {"CANCELLED"}
        ob = obs[0]
        me = ob.data
        if not me.uv_layers:
            self.report({"WARNING"}, "没有 UV")
            return {"CANCELLED"}
        uv = me.uv_layers.active.data
        lines = ["# obj %s  uv_layer %s" % (ob.name, me.uv_layers.active.name)]
        for poly in me.polygons:
            idx = []
            for li in range(poly.loop_start, poly.loop_start + poly.loop_total):
                u, v = uv[li].uv
                idx.append("%.5f,%.5f" % (u, v))
            lines.append(" | ".join(idx))
        txt = bpy.data.texts.get("UVLive_UV") or bpy.data.texts.new("UVLive_UV")
        txt.clear()
        txt.write("\n".join(lines))
        self.report({"INFO"}, f"已写入 Text 数据块 UVLive_UV（{len(lines)} 行）")
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# 面板
# ---------------------------------------------------------------------------

class UVL_PT_main(Panel):
    bl_label = "UV 实时绘画"
    bl_idname = "UVL_PT_main"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "UV绘画"

    def draw_header(self, context):
        self.layout.label(text="", icon="TPAINT_HLT")

    def draw(self, context):
        layout = self.layout
        sc = context.scene

        # --- 1. 文件 ---
        box = layout.box()
        box.label(text="1. 绘画文件", icon="FILE_IMAGE")
        box.prop(sc, "uvl_path", text="")

        # --- 2. 软件 ---
        box2 = layout.box()
        box2.label(text="2. 绘图软件", icon="APPICON")
        box2.prop(sc, "uvl_painter", text="")
        if sc.uvl_painter == "CUSTOM":
            box2.prop(sc, "uvl_custom_exe", text="")

        # --- 3. 底图 ---
        box3 = layout.box()
        box3.label(text="3. 生成底图", icon="UV")
        r = box3.row(align=True)
        r.prop(sc, "uvl_size", text="分辨率")
        r.prop(sc, "uvl_opacity", text="线不透明")
        col = box3.column(align=True)
        col.scale_y = 1.2
        col.operator("uvl.make_base", icon="IMAGE_DATA")
        col.operator("uvl.open_painter", icon="PLAY")

        # --- 4. 同步 ---
        box4 = layout.box()
        box4.label(text="4. 同步", icon="FILE_REFRESH")
        r2 = box4.row(align=True)
        r2.prop(sc, "uvl_interval", text="间隔(s)")
        if sc.uvl_running:
            box4.operator("uvl.stop", icon="PAUSE", text="停止同步")
        else:
            box4.operator("uvl.start", icon="PLAY", text="开始同步")
        box4.operator("uvl.force_sync", icon="FILE_REFRESH", text="立刻同步一次")

        # --- 状态 ---
        st = layout.box()
        st.label(text="状态", icon="INFO")
        col = st.column(align=True)
        col.scale_y = 0.85
        col.label(text=f"  同步中: {'是' if sc.uvl_running else '否'}")
        col.label(text=f"  上次同步: {sc.uvl_last_sync or '--'}")
        col.label(text=f"  累计次数: {sc.uvl_sync_count}")

        layout.separator()
        layout.operator("uvl.export_uv", icon="TEXT", text="导出 UV 坐标到 Text")


class UVL_PT_help(Panel):
    bl_label = "怎么用"
    bl_idname = "UVL_PT_help"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "UV绘画"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        col = layout.column(align=True)
        col.scale_y = 0.85
        for line in (
            "1. 选中模型，设好文件路径",
            "2. 点「生成绘画底图」（导出 UV 线框）",
            "3. 点「用绘图软件打开」",
            "4. 点「开始同步」",
            "5. 在画图软件里画 → 存盘 → 模型上就变了",
            "",
            "Krita 想更实时：",
            "  设置 > 配置 > 文件处理",
            "  自动保存间隔设 1 秒",
            "",
            "PS 想更实时：",
            "  Ctrl+S 一次就同步一次",
            "  或者把「间隔」调到 0.15",
            "",
            "底图导出后，那一层锁住留作参考，",
            "在上面新建图层画。",
        ):
            col.label(text=line)


# ---------------------------------------------------------------------------
# 注册
# ---------------------------------------------------------------------------

_classes = (
    UVL_OT_make_base,
    UVL_OT_open_painter,
    UVL_OT_start,
    UVL_OT_stop,
    UVL_OT_force_sync,
    UVL_OT_export_uv_txt,
    UVL_PT_main,
    UVL_PT_help,
)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)

    sc = bpy.types.Scene
    # StringProperty 的 default 只能是字面量，函数会在注册时直接报错
    _def_path = os.path.join(_default_dir(), "uv_paint.png")
    sc.uvl_path = StringProperty(
        name="绘画文件", subtype="FILE_PATH",
        default=_def_path)
    sc.uvl_painter = EnumProperty(name="软件", items=PAINTERS, default="KRITA")
    sc.uvl_custom_exe = StringProperty(name="程序路径", subtype="FILE_PATH")
    sc.uvl_size = IntProperty(name="分辨率", default=2048, min=256, max=8192)
    sc.uvl_opacity = FloatProperty(name="线不透明", default=0.25, min=0.0, max=1.0)
    sc.uvl_interval = FloatProperty(name="间隔", default=0.5, min=0.15, max=10.0)
    sc.uvl_running = BoolProperty(name="同步中", default=False)
    sc.uvl_last_mtime = FloatProperty(default=0.0)
    sc.uvl_last_sync = StringProperty(default="")
    sc.uvl_sync_count = IntProperty(default=0)

    # 文件打开时如果上次是"运行中"，自动重启定时器
    if not bpy.app.timers.is_registered(sync_tick):
        bpy.app.timers.register(sync_tick, first_interval=1.0, persistent=True)
    print("[UVL] UV Live Paint registered")


def unregister():
    if bpy.app.timers.is_registered(sync_tick):
        bpy.app.timers.unregister(sync_tick)
    for p in ("uvl_path", "uvl_painter", "uvl_custom_exe", "uvl_size", "uvl_opacity",
              "uvl_interval", "uvl_running", "uvl_last_mtime", "uvl_last_sync",
              "uvl_sync_count"):
        if hasattr(bpy.types.Scene, p):
            delattr(bpy.types.Scene, p)
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
    print("[UVL] unregistered")


if __name__ == "__main__":
    register()
