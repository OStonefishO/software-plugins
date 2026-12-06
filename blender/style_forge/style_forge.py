# SPDX-License-Identifier: GPL-3.0-or-later
"""
StyleForge / 风格工坊
=====================

一键把物体变成 47 种风格化材质。按《3D建模渲染风格》清单实现。

入口三种：
  1. N 面板 → 风格工坊（分类树 + 按钮网格）
  2. Shift+A → 风格材质（3D 视图和着色器编辑器都能用）
  3. Alt+Shift+S → 弹出风格选择器（最快）

所有材质都是纯程序化节点，不依赖贴图文件。
需要 EEVEE（卡通/NPR 用到 Shader to RGB）。

安装：Edit > Preferences > Add-ons > Install from Disk...
"""

bl_info = {
    "name": "StyleForge (风格工坊)",
    "author": "Xs",
    "version": (1, 0, 0),
    "blender": (4, 0, 0),
    "location": "View3D > Sidebar(N) > 风格工坊 ｜ Shift+A > 风格材质 ｜ Alt+Shift+S",
    "description": "47 种程序化风格化材质一键生成（Toon/手绘/印刷/国风/材质/色彩/特殊/题材）",
    "category": "Material",
}

import bpy
import math
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty,
                       FloatProperty, IntProperty, StringProperty)
from bpy.types import Operator, Panel, Menu, PropertyGroup, UIList

try:
    import numpy as np
except Exception:
    np = None

# 节点连接槽位（ShaderNodeMix 按 data_type 变索引，必须用数字）
MIX_F, MIX_A, MIX_B = 0, 6, 7


# ---------------------------------------------------------------------------
# 节点工具
# ---------------------------------------------------------------------------

def _nt(mat):
    mat.use_nodes = True
    return mat.node_tree


def _clear(nt):
    nt.nodes.clear()


def _add(nt, t, loc=(0, 0)):
    n = nt.nodes.new(t)
    n.location = loc
    return n


def _set(n, name, val):
    try:
        if name in n.inputs:
            n.inputs[name].default_value = val
            return True
    except Exception:
        pass
    return False


def _link(nt, a, b):
    try:
        nt.links.new(a, b)
    except Exception as exc:
        print(f"[SF] link fail: {exc}")


def _out(nt, loc=(900, 0)):
    return _add(nt, "ShaderNodeOutputMaterial", loc)


def _principled(nt, loc=(500, 0)):
    return _add(nt, "ShaderNodeBsdfPrincipled", loc)


def _emission(nt, loc=(500, 0), color=(1, 1, 1, 1), strength=1.0):
    n = _add(nt, "ShaderNodeEmission", loc)
    _set(n, "Color", color)
    _set(n, "Strength", strength)
    return n


def _diffuse(nt, loc=(100, 0), color=(0.8, 0.8, 0.8, 1)):
    n = _add(nt, "ShaderNodeBsdfDiffuse", loc)
    _set(n, "Color", color)
    return n


def _s2rgb(nt, loc=(250, 0)):
    return _add(nt, "ShaderNodeShaderToRGB", loc)


def _ramp(nt, loc=(0, 0), stops=None, interp="CONSTANT"):
    n = _add(nt, "ShaderNodeValToRGB", loc)
    cr = n.color_ramp
    cr.interpolation = interp
    stops = stops or [(0.0, (0.1, 0.1, 0.1, 1)), (1.0, (0.9, 0.9, 0.9, 1))]
    while len(cr.elements) > 1:
        cr.elements.remove(cr.elements[-1])
    cr.elements[0].position = stops[0][0]
    cr.elements[0].color = stops[0][1]
    for pos, col in stops[1:]:
        e = cr.elements.new(pos)
        e.color = col
    return n


def _noise(nt, loc=(-400, 0), scale=5.0, detail=2.0, rough=0.5):
    n = _add(nt, "ShaderNodeTexNoise", loc)
    _set(n, "Scale", scale)
    _set(n, "Detail", detail)
    _set(n, "Roughness", rough)
    return n


def _voronoi(nt, loc=(-400, 0), scale=8.0, feature="F1"):
    n = _add(nt, "ShaderNodeTexVoronoi", loc)
    n.feature = feature
    _set(n, "Scale", scale)
    return n


def _wave(nt, loc=(-400, 0), scale=6.0, kind="BANDS"):
    n = _add(nt, "ShaderNodeTexWave", loc)
    n.wave_type = kind
    _set(n, "Scale", scale)
    return n


def _bump(nt, loc=(300, -250), strength=0.2, dist=0.05):
    n = _add(nt, "ShaderNodeBump", loc)
    _set(n, "Strength", strength)
    _set(n, "Distance", dist)
    return n


def _mix(nt, loc=(0, 0), blend="MULTIPLY", fac=0.5):
    n = _add(nt, "ShaderNodeMix", loc)
    n.data_type = "RGBA"
    n.blend_type = blend
    n.inputs[MIX_F].default_value = fac
    return n


def _mixs(nt, loc=(600, 0), fac=0.5):
    n = _add(nt, "ShaderNodeMixShader", loc)
    _set(n, "Fac", fac)
    return n


def _tc(nt, loc=(-700, 0)):
    return _add(nt, "ShaderNodeTexCoord", loc)


def _geo(nt, loc=(0, -400)):
    return _add(nt, "ShaderNodeNewGeometry", loc)


def _fresnel(nt, loc=(0, -200), ior=1.45):
    n = _add(nt, "ShaderNodeFresnel", loc)
    _set(n, "IOR", ior)
    return n


def _wire(nt, loc=(0, -300), size=0.01):
    n = _add(nt, "ShaderNodeWireframe", loc)
    _set(n, "Size", size)
    return n


def _hs(nt, loc=(200, 0), hue=0.5, sat=1.0, val=1.0):
    n = _add(nt, "ShaderNodeHueSaturation", loc)
    _set(n, "Hue", hue)
    _set(n, "Saturation", sat)
    _set(n, "Value", val)
    return n


def _hsv_shift(nt, loc, hue, sat, val):
    return _hs(nt, loc, hue, sat, val)


def _objinfo(nt, loc=(-400, -200)):
    return _add(nt, "ShaderNodeObjectInfo", loc)


def _math(nt, loc, op="MULTIPLY", v1=1.0, v2=1.0):
    n = _add(nt, "ShaderNodeMath", loc)
    n.operation = op
    _set(n, "Value", v1)
    if len(n.inputs) > 1:
        n.inputs[1].default_value = v2
    return n


# ---------------------------------------------------------------------------
# 通用骨架
# ---------------------------------------------------------------------------

def _flat(nt, color=(1, 1, 1, 1), strength=1.0):
    """纯色自发光（不受光的扁平色）"""
    out = _out(nt)
    em = _emission(nt, (500, 0), color, strength)
    _link(nt, em.outputs[0], out.inputs["Surface"])
    return out


def _pbr(nt, base=(0.8, 0.8, 0.8, 1), rough=0.5, metal=0.0, **kw):
    out = _out(nt, (900, 0))
    bsdf = _principled(nt, (500, 0))
    _set(bsdf, "Base Color", base)
    _set(bsdf, "Roughness", rough)
    _set(bsdf, "Metallic", metal)
    for k, v in kw.items():
        _set(bsdf, k, v)
    _link(nt, bsdf.outputs[0], out.inputs["Surface"])
    return out, bsdf


def _toon(nt, stops, color=(0.85, 0.55, 0.6, 1), interp="CONSTANT"):
    """卡通阶梯：Diffuse -> Shader to RGB -> ColorRamp -> Emission"""
    out = _out(nt, (1100, 0))
    dif = _diffuse(nt, (-100, 100), color)
    s2 = _s2rgb(nt, (150, 100))
    rp = _ramp(nt, (400, 100), stops, interp)
    em = _emission(nt, (750, 100))
    _link(nt, dif.outputs[0], s2.inputs[0])
    _link(nt, s2.outputs[0], rp.inputs["Fac"])
    _link(nt, rp.outputs["Color"], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])
    return out


# ---------------------------------------------------------------------------
# 47 个风格 builder
# ---------------------------------------------------------------------------

def _flat_shaded(nt, base, edge=0.45, noise_amt=0.06, noise_scale=12.0,
                 out_loc=(1600, 0)):
    """带边缘压暗 + 微噪声的平色

    保留"扁平色"的观感，但不再是一块死板的纯色：
      Layer Weight(Facing) -> ColorRamp   边缘压暗（模拟厚度/纸张边）
      Noise -> ColorRamp                  ±noise_amt 的明度呼吸
      两者相乘再乘 base
    """
    out = _out(nt, out_loc)
    lw = _add(nt, "ShaderNodeLayerWeight", (-700, 60))
    _set(lw, "Blend", 0.42)
    edge_rp = _ramp(nt, (-460, 60),
                    [(0.0, (1.0, 1.0, 1.0, 1)),
                     (1.0, (edge, edge, edge, 1))], interp="EASE")
    _link(nt, lw.outputs["Facing"], edge_rp.inputs["Fac"])

    nz = _noise(nt, (-700, -320), noise_scale, 3.0, 0.55)
    lo = max(0.0, 1.0 - noise_amt)
    hi = 1.0 + noise_amt
    nz_rp = _ramp(nt, (-460, -320),
                  [(0.25, (lo, lo, lo, 1)), (0.75, (hi, hi, hi, 1))], interp="EASE")
    _link(nt, nz.outputs["Fac"], nz_rp.inputs["Fac"])

    m1 = _mix(nt, (-150, -100), "MULTIPLY", 1.0)
    _link(nt, edge_rp.outputs["Color"], m1.inputs[MIX_A])
    _link(nt, nz_rp.outputs["Color"], m1.inputs[MIX_B])

    m2 = _mix(nt, (120, -100), "MULTIPLY", 1.0)
    _link(nt, m1.outputs[2], m2.inputs[MIX_A])
    m2.inputs[MIX_B].default_value = base

    em = _emission(nt, (520, 0))
    _link(nt, m2.outputs[2], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])
    return out


def _obj_random_color(nt, stops, loc=(-900, 0)):
    """一个物体一个颜色：Object Info 的 Random -> ColorRamp

    多物体摆一起时自动分色，比单一纯色更容易看出风格差异。
    """
    oi = _objinfo(nt, (loc[0] - 260, loc[1]))
    rp = _ramp(nt, loc, stops, interp="CONSTANT")
    _link(nt, oi.outputs["Random"], rp.inputs["Fac"])
    return rp


def b_toon_ink(mat, p):
    _toon(_nt(mat), [
        (0.0, (0.10, 0.07, 0.12, 1)),
        (0.42, (0.75, 0.35, 0.45, 1)),
        (0.72, (1.00, 0.92, 0.86, 1)),
    ])


def b_toon_soft(mat, p):
    _toon(_nt(mat), [
        (0.0, (0.45, 0.42, 0.55, 1)),
        (0.35, (0.75, 0.70, 0.85, 1)),
        (0.75, (1.00, 0.98, 0.95, 1)),
    ], interp="EASE")


def b_toon_paint(mat, p):
    nt = _nt(mat)
    out = _out(nt, (1100, 0))
    dif = _diffuse(nt, (-100, 0), (0.9, 0.6, 0.55, 1))
    s2 = _s2rgb(nt, (150, 0))
    nz = _noise(nt, (-400, -250), 12.0, 4.0, 0.6)
    rp = _ramp(nt, (400, 0), [
        (0.0, (0.35, 0.18, 0.22, 1)),
        (0.45, (0.85, 0.45, 0.42, 1)),
        (0.8, (1.0, 0.88, 0.78, 1)),
    ], interp="EASE")
    mix = _mix(nt, (650, 0), "MULTIPLY", 0.35)
    em = _emission(nt, (900, 0))
    _link(nt, dif.outputs[0], s2.inputs[0])
    _link(nt, s2.outputs[0], rp.inputs["Fac"])
    _link(nt, nz.outputs["Fac"], mix.inputs[MIX_F])
    _link(nt, rp.outputs["Color"], mix.inputs[MIX_A])
    _link(nt, nz.outputs["Color"], mix.inputs[MIX_B])
    _link(nt, mix.outputs[2], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


def b_toon_hard(mat, p):
    _toon(_nt(mat), [
        (0.0, (0.06, 0.06, 0.09, 1)),
        (0.5, (0.95, 0.85, 0.30, 1)),
    ])


def b_sketch(mat, p):
    """素描排线：规整平行线 + 噪声扰动 + 明暗决定线的密度

    Object 坐标 -> Mapping(沿 Z 压 55 倍) -> 加噪声扰动 -> Fraction -> 取分量
    -> Less Than 得线 -> 与亮度相乘（暗处线密，亮处留白）
    """
    nt = _nt(mat)
    _clear(nt)
    out = _out(nt, (1500, 0))

    tc = _add(nt, "ShaderNodeTexCoord", (-1300, 0))
    nz = _noise(nt, (-1150, -260), 3.5, 3.0, 0.55)
    jitter = _add(nt, "ShaderNodeVectorMath", (-950, -260))
    jitter.operation = "MULTIPLY"
    jitter.inputs[1].default_value = (0.10, 0.10, 0.10)
    _link(nt, nz.outputs["Color"], jitter.inputs[0])

    coord = _add(nt, "ShaderNodeVectorMath", (-750, 0))
    coord.operation = "ADD"
    _link(nt, tc.outputs["Object"], coord.inputs[0])
    _link(nt, jitter.outputs["Vector"], coord.inputs[1])

    mp = _add(nt, "ShaderNodeMapping", (-560, 0))
    mp.inputs["Scale"].default_value = (1.0, 1.0, 42.0)
    _link(nt, coord.outputs["Vector"], mp.inputs["Vector"])

    frac = _add(nt, "ShaderNodeVectorMath", (-370, 0))
    frac.operation = "FRACTION"
    _link(nt, mp.outputs["Vector"], frac.inputs[0])

    sep = _add(nt, "ShaderNodeSeparateXYZ", (-190, 0))
    _link(nt, frac.outputs["Vector"], sep.inputs["Vector"])

    line = _add(nt, "ShaderNodeMath", (0, 0))
    line.operation = "LESS_THAN"
    line.inputs[1].default_value = 0.38
    _link(nt, sep.outputs["Z"], line.inputs[0])

    # 亮度 -> 决定线是否出现（暗处有线，亮处留白）
    dif = _diffuse(nt, (-900, 380), (0.9, 0.9, 0.9, 1))
    s2 = _s2rgb(nt, (-700, 380))
    bw = _add(nt, "ShaderNodeRGBToBW", (-500, 380))
    _link(nt, dif.outputs[0], s2.inputs[0])
    _link(nt, s2.outputs["Color"], bw.inputs["Color"])

    dark = _ramp(nt, (-300, 380), [(0.20, (1.0, 1.0, 1.0, 1)),
                                   (0.92, (0.0, 0.0, 0.0, 1))], interp="EASE")
    _link(nt, bw.outputs["Val"], dark.inputs["Fac"])

    mul = _add(nt, "ShaderNodeMath", (200, 200))
    mul.operation = "MULTIPLY"
    _link(nt, line.outputs[0], mul.inputs[0])
    _link(nt, dark.outputs["Color"], mul.inputs[1])

    rp = _ramp(nt, (400, 120), [(0.0, (0.94, 0.93, 0.90, 1)),
                                (0.35, (0.10, 0.10, 0.12, 1))], interp="LINEAR")
    _link(nt, mul.outputs[0], rp.inputs["Fac"])

    em = _emission(nt, (700, 0))
    _link(nt, rp.outputs["Color"], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


def b_oil(mat, p):
    nt = _nt(mat)
    out = _out(nt, (1100, 0))
    tc = _tc(nt, (-900, 0))
    v = _voronoi(nt, (-600, 100), 30.0, "DISTANCE_TO_EDGE")
    n1 = _noise(nt, (-600, -150), 6.0, 6.0, 0.7)
    dif = _diffuse(nt, (-200, 200), (0.85, 0.5, 0.35, 1))
    s2 = _s2rgb(nt, (0, 200))
    mix = _mix(nt, (250, 150), "MIX", 0.45)
    rp = _ramp(nt, (500, 100), [
        (0.2, (0.30, 0.14, 0.10, 1)),
        (0.5, (0.80, 0.42, 0.25, 1)),
        (0.8, (1.0, 0.86, 0.60, 1)),
    ], interp="EASE")
    em = _emission(nt, (800, 100))
    _link(nt, dif.outputs[0], s2.inputs[0])
    _link(nt, s2.outputs[0], mix.inputs[MIX_F])
    _link(nt, rp.outputs["Color"], mix.inputs[MIX_A])
    _link(nt, n1.outputs["Color"], mix.inputs[MIX_B])
    _link(nt, mix.outputs[2], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])
    bmp = _bump(nt, (200, -250), 0.35, 0.02)
    _link(nt, v.outputs["Distance"], bmp.inputs["Height"])


def b_watercolor(mat, p):
    nt = _nt(mat)
    out = _out(nt, (1100, 0))
    n1 = _noise(nt, (-700, 0), 2.2, 3.0, 0.55)
    dif = _diffuse(nt, (-300, 200), (0.55, 0.75, 0.95, 1))
    s2 = _s2rgb(nt, (-100, 200))
    mix = _mix(nt, (150, 100), "SCREEN", 0.35)
    rp = _ramp(nt, (450, 100), [
        (0.0, (0.72, 0.85, 0.98, 1)),
        (0.5, (0.35, 0.55, 0.88, 1)),
        (1.0, (0.15, 0.25, 0.55, 1)),
    ], interp="EASE")
    em = _emission(nt, (750, 100), strength=1.0)
    _link(nt, dif.outputs[0], s2.inputs[0])
    _link(nt, s2.outputs[0], mix.inputs[MIX_F])
    _link(nt, rp.outputs["Color"], mix.inputs[MIX_A])
    _link(nt, n1.outputs["Color"], mix.inputs[MIX_B])
    _link(nt, mix.outputs[2], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


def b_crayon(mat, p):
    nt = _nt(mat)
    out = _out(nt, (1100, 0))
    n1 = _noise(nt, (-700, 0), 45.0, 8.0, 0.8)
    rp = _ramp(nt, (-400, 0), [(0.35, (0.95, 0.85, 0.55, 1)), (0.6, (0.85, 0.35, 0.30, 1))],
               interp="CONSTANT")
    dif = _diffuse(nt, (-200, 200), (0.9, 0.9, 0.9, 1))
    s2 = _s2rgb(nt, (0, 200))
    mix = _mix(nt, (250, 100), "MULTIPLY", 0.7)
    em = _emission(nt, (600, 100))
    _link(nt, n1.outputs["Fac"], rp.inputs["Fac"])
    _link(nt, dif.outputs[0], s2.inputs[0])
    _link(nt, s2.outputs[0], mix.inputs[MIX_F])
    _link(nt, rp.outputs["Color"], mix.inputs[MIX_A])
    _link(nt, s2.outputs["Color"], mix.inputs[MIX_B])
    _link(nt, mix.outputs[2], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


def b_halftone(mat, p):
    """标准半调网点

    Object 坐标 -> Mapping(密度) -> Fraction -> Subtract .5 -> Length = 到格心距离 D
    Diffuse -> ShaderToRGB -> BW -> ColorRamp(压对比) = 亮度 L
    半径 R = (1 - L) * 0.72 + 0.03        留一点基础点径，最亮处也有小点
    D < R -> 黑点
    """
    nt = _nt(mat)
    _clear(nt)
    out = _out(nt, (1600, 0))

    tc = _add(nt, "ShaderNodeTexCoord", (-1300, 0))
    mp = _add(nt, "ShaderNodeMapping", (-1100, 0))
    mp.inputs["Scale"].default_value = (20.0, 20.0, 20.0)
    frac = _add(nt, "ShaderNodeVectorMath", (-900, 0))
    frac.operation = "FRACTION"
    sub = _add(nt, "ShaderNodeVectorMath", (-700, 0))
    sub.operation = "SUBTRACT"
    sub.inputs[1].default_value = (0.5, 0.5, 0.5)
    ln = _add(nt, "ShaderNodeVectorMath", (-500, 0))
    ln.operation = "LENGTH"
    _link(nt, tc.outputs["Object"], mp.inputs["Vector"])
    _link(nt, mp.outputs["Vector"], frac.inputs[0])
    _link(nt, frac.outputs["Vector"], sub.inputs[0])
    _link(nt, sub.outputs["Vector"], ln.inputs[0])

    dif = _diffuse(nt, (-1100, 340), (0.92, 0.92, 0.92, 1))
    s2 = _s2rgb(nt, (-900, 340))
    bw = _add(nt, "ShaderNodeRGBToBW", (-700, 340))
    _link(nt, dif.outputs[0], s2.inputs[0])
    _link(nt, s2.outputs["Color"], bw.inputs["Color"])

    cr = _ramp(nt, (-480, 340), [(0.15, (0.0, 0.0, 0.0, 1)),
                                 (0.95, (1.0, 1.0, 1.0, 1))], interp="EASE")
    _link(nt, bw.outputs["Val"], cr.inputs["Fac"])

    inv = _add(nt, "ShaderNodeMath", (-260, 340))
    inv.operation = "SUBTRACT"
    inv.inputs[0].default_value = 1.0
    _link(nt, cr.outputs["Color"], inv.inputs[1])

    rad = _add(nt, "ShaderNodeMath", (-60, 340))
    rad.operation = "MULTIPLY"
    rad.inputs[1].default_value = 0.72
    _link(nt, inv.outputs[0], rad.inputs[0])

    rad2 = _add(nt, "ShaderNodeMath", (100, 340))
    rad2.operation = "ADD"
    rad2.inputs[1].default_value = 0.03
    _link(nt, rad.outputs[0], rad2.inputs[0])

    lt = _add(nt, "ShaderNodeMath", (280, 40))
    lt.operation = "LESS_THAN"
    _link(nt, ln.outputs["Value"], lt.inputs[0])
    _link(nt, rad2.outputs[0], lt.inputs[1])

    rp = _ramp(nt, (500, 40), [(0.0, (0.97, 0.97, 0.95, 1)),
                               (0.5, (0.04, 0.04, 0.05, 1))], interp="CONSTANT")
    _link(nt, lt.outputs[0], rp.inputs["Fac"])

    em = _emission(nt, (800, 0))
    _link(nt, rp.outputs["Color"], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


def b_woodcut(mat, p):
    nt = _nt(mat)
    out = _out(nt, (1100, 0))
    tc = _tc(nt, (-800, 0))
    nz = _noise(nt, (-550, 0), 8.0, 6.0, 0.75)
    rp = _ramp(nt, (-300, 0), [(0.45, (0.9, 0.85, 0.7, 1)), (0.52, (0.08, 0.06, 0.06, 1))],
               interp="CONSTANT")
    em = _emission(nt, (100, 0))
    _link(nt, nz.outputs["Fac"], rp.inputs["Fac"])
    _link(nt, rp.outputs["Color"], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


def b_silkscreen(mat, p):
    """丝网印刷：两套错位网点叠色（红 + 蓝），像套色印刷"""
    nt = _nt(mat)
    _clear(nt)
    out = _out(nt, (1700, 0))

    def dot_layer(offset, scale, thresh, loc):
        tc = _add(nt, "ShaderNodeTexCoord", (loc[0] - 700, loc[1]))
        mp = _add(nt, "ShaderNodeMapping", (loc[0] - 520, loc[1]))
        mp.inputs["Scale"].default_value = (scale, scale, scale)
        mp.inputs["Location"].default_value = offset
        frac = _add(nt, "ShaderNodeVectorMath", (loc[0] - 340, loc[1]))
        frac.operation = "FRACTION"
        sub = _add(nt, "ShaderNodeVectorMath", (loc[0] - 160, loc[1]))
        sub.operation = "SUBTRACT"
        sub.inputs[1].default_value = (0.5, 0.5, 0.5)
        ln = _add(nt, "ShaderNodeVectorMath", (loc[0] + 20, loc[1]))
        ln.operation = "LENGTH"
        lt = _add(nt, "ShaderNodeMath", (loc[0] + 200, loc[1]))
        lt.operation = "LESS_THAN"
        lt.inputs[1].default_value = thresh
        _link(nt, tc.outputs["Object"], mp.inputs["Vector"])
        _link(nt, mp.outputs["Vector"], frac.inputs[0])
        _link(nt, frac.outputs["Vector"], sub.inputs[0])
        _link(nt, sub.outputs["Vector"], ln.inputs[0])
        _link(nt, ln.outputs["Value"], lt.inputs[0])
        return lt

    d1 = dot_layer((0.0, 0.0, 0.0), 16.0, 0.30, (0, 0))
    d2 = dot_layer((0.031, 0.017, 0.0), 16.0, 0.22, (0, -700))

    c1 = _ramp(nt, (700, 100), [(0.0, (0.97, 0.96, 0.92, 1)), (0.5, (0.78, 0.18, 0.15, 1))],
               interp="CONSTANT")
    _link(nt, d1.outputs[0], c1.inputs["Fac"])
    e1 = _emission(nt, (950, 100))
    _link(nt, c1.outputs["Color"], e1.inputs["Color"])

    c2 = _ramp(nt, (700, -600), [(0.0, (0.97, 0.96, 0.92, 1)), (0.5, (0.10, 0.28, 0.62, 1))],
               interp="CONSTANT")
    _link(nt, d2.outputs[0], c2.inputs["Fac"])
    e2 = _emission(nt, (950, -600))
    _link(nt, c2.outputs["Color"], e2.inputs["Color"])

    # 两层网点叠加（Add），红点蓝点重叠处变深 —— 丝网印刷的套色逻辑
    add = _add(nt, "ShaderNodeAddShader", (1200, -200))
    _link(nt, e1.outputs[0], add.inputs[0])
    _link(nt, e2.outputs[0], add.inputs[1])
    _link(nt, add.outputs[0], out.inputs["Surface"])


def b_inkwash(mat, p):
    nt = _nt(mat)
    out = _out(nt, (1200, 0))
    n1 = _noise(nt, (-700, 100), 2.5, 4.0, 0.6)
    n2 = _noise(nt, (-700, -200), 9.0, 3.0, 0.5)
    dif = _diffuse(nt, (-400, 300), (0.9, 0.9, 0.9, 1))
    s2 = _s2rgb(nt, (-200, 300))
    mix = _mix(nt, (100, 150), "MULTIPLY", 0.45)
    rp = _ramp(nt, (400, 100), [
        (0.0, (0.02, 0.02, 0.03, 1)),
        (0.35, (0.30, 0.30, 0.32, 1)),
        (0.65, (0.80, 0.80, 0.78, 1)),
        (0.9, (0.98, 0.98, 0.96, 1)),
    ], interp="EASE")
    em = _emission(nt, (750, 100))
    _link(nt, dif.outputs[0], s2.inputs[0])
    _link(nt, s2.outputs[0], mix.inputs[MIX_F])
    _link(nt, n1.outputs["Fac"], mix.inputs[MIX_A])
    _link(nt, n2.outputs["Fac"], mix.inputs[MIX_B])
    _link(nt, mix.outputs[2], rp.inputs["Fac"])
    _link(nt, rp.outputs["Color"], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


def b_qinglv(mat, p):
    nt = _nt(mat)
    out = _out(nt, (1100, 0))
    n1 = _noise(nt, (-700, 0), 3.0, 3.0, 0.5)
    rp = _ramp(nt, (-350, 0), [
        (0.2, (0.10, 0.35, 0.30, 1)),
        (0.5, (0.25, 0.55, 0.48, 1)),
        (0.75, (0.70, 0.80, 0.55, 1)),
        (0.92, (0.35, 0.30, 0.20, 1)),
    ], interp="EASE")
    em = _emission(nt, (100, 0))
    _link(nt, n1.outputs["Fac"], rp.inputs["Fac"])
    _link(nt, rp.outputs["Color"], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


def b_gongbi(mat, p):
    """工笔重彩：大块平滑色（红/绿/金）+ 细描边

    不用高频噪声（会碎成三角），用低频噪声驱动三色渐变
    """
    nt = _nt(mat)
    _clear(nt)
    out = _out(nt, (1500, 0))

    nz = _noise(nt, (-1000, 100), 1.4, 2.0, 0.45)
    rp = _ramp(nt, (-750, 100), [
        (0.28, (0.88, 0.18, 0.12, 1)),
        (0.50, (0.08, 0.48, 0.34, 1)),
        (0.72, (0.95, 0.72, 0.08, 1)),
    ], interp="CONSTANT")
    _link(nt, nz.outputs["Fac"], rp.inputs["Fac"])

    em = _emission(nt, (-450, 100))
    _link(nt, rp.outputs["Color"], em.inputs["Color"])

    wire = _wire(nt, (-450, -300), 0.0025)
    ink = _emission(nt, (-200, -300), (0.16, 0.10, 0.08, 1), 1.0)

    mx = _mixs(nt, (150, 0), 0.0)
    _link(nt, wire.outputs["Fac"], mx.inputs["Fac"])
    _link(nt, em.outputs[0], mx.inputs[1])
    _link(nt, ink.outputs[0], mx.inputs[2])
    _link(nt, mx.outputs[0], out.inputs["Surface"])


def b_uscomic(mat, p):
    _toon(_nt(mat), [
        (0.0, (0.05, 0.05, 0.30, 1)),
        (0.48, (0.95, 0.25, 0.20, 1)),
        (0.6, (1.0, 0.85, 0.20, 1)),
    ])


def b_jpcomic(mat, p):
    _toon(_nt(mat), [
        (0.0, (0.35, 0.30, 0.45, 1)),
        (0.35, (0.75, 0.60, 0.70, 1)),
        (0.62, (1.0, 0.95, 0.92, 1)),
        (0.85, (1.0, 1.0, 1.0, 1)),
    ])


def b_clay(mat, p):
    nt = _nt(mat)
    out, bsdf = _pbr(nt, (0.85, 0.62, 0.55, 1), 0.85, 0.0)
    nz = _noise(nt, (-500, -300), 22.0, 3.0, 0.6)
    bmp = _bump(nt, (150, -300), 0.25, 0.012)
    _link(nt, nz.outputs["Fac"], bmp.inputs["Height"])
    _link(nt, bmp.outputs["Normal"], bsdf.inputs["Normal"])
    _set(bsdf, "Subsurface Weight", 0.08)
    _set(bsdf, "Specular IOR Level", 0.3)


def b_gk(mat, p):
    nt = _nt(mat)
    out, bsdf = _pbr(nt, (0.92, 0.85, 0.82, 1), 0.18, 0.0)
    _set(bsdf, "Coat Weight", 0.85)
    _set(bsdf, "Coat Roughness", 0.06)
    _set(bsdf, "Specular IOR Level", 0.7)
    _set(bsdf, "Subsurface Weight", 0.05)


def b_plaster(mat, p):
    nt = _nt(mat)
    out, bsdf = _pbr(nt, (0.92, 0.92, 0.90, 1), 0.95, 0.0)
    nz = _noise(nt, (-500, -300), 35.0, 4.0, 0.55)
    bmp = _bump(nt, (150, -300), 0.15, 0.006)
    _link(nt, nz.outputs["Fac"], bmp.inputs["Height"])
    _link(nt, bmp.outputs["Normal"], bsdf.inputs["Normal"])
    _set(bsdf, "Specular IOR Level", 0.2)


def b_pottery(mat, p):
    nt = _nt(mat)
    out, bsdf = _pbr(nt, (0.55, 0.35, 0.24, 1), 0.78, 0.0)
    nz = _noise(nt, (-500, -300), 14.0, 5.0, 0.7)
    rp = _ramp(nt, (-200, -300), [(0.35, (0.0, 0.0, 0.0, 1)), (0.65, (1, 1, 1, 1))],
               interp="LINEAR")
    bmp = _bump(nt, (150, -300), 0.45, 0.02)
    _link(nt, nz.outputs["Fac"], rp.inputs["Fac"])
    _link(nt, rp.outputs["Color"], bmp.inputs["Height"])
    _link(nt, bmp.outputs["Normal"], bsdf.inputs["Normal"])


def b_ceramic(mat, p):
    nt = _nt(mat)
    out, bsdf = _pbr(nt, (0.20, 0.45, 0.75, 1), 0.12, 0.0)
    _set(bsdf, "Coat Weight", 1.0)
    _set(bsdf, "Coat Roughness", 0.03)
    _set(bsdf, "Specular IOR Level", 0.9)


def b_felt(mat, p):
    nt = _nt(mat)
    out, bsdf = _pbr(nt, (0.70, 0.35, 0.40, 1), 0.95, 0.0)
    nz = _noise(nt, (-500, -300), 90.0, 6.0, 0.85)
    bmp = _bump(nt, (150, -300), 0.7, 0.008)
    _link(nt, nz.outputs["Fac"], bmp.inputs["Height"])
    _link(nt, bmp.outputs["Normal"], bsdf.inputs["Normal"])
    _set(bsdf, "Sheen Weight", 0.6)


def b_knit(mat, p):
    nt = _nt(mat)
    out, bsdf = _pbr(nt, (0.85, 0.80, 0.70, 1), 0.92, 0.0)
    tc = _tc(nt, (-900, -300))
    v = _voronoi(nt, (-650, -300), 45.0, "F1")
    bmp = _bump(nt, (150, -300), 0.9, 0.01)
    _link(nt, v.outputs["Distance"], bmp.inputs["Height"])
    _link(nt, bmp.outputs["Normal"], bsdf.inputs["Normal"])
    _set(bsdf, "Sheen Weight", 0.4)


def b_cardboard(mat, p):
    nt = _nt(mat)
    out, bsdf = _pbr(nt, (0.78, 0.66, 0.48, 1), 0.9, 0.0)
    v = _voronoi(nt, (-500, -300), 60.0, "DISTANCE_TO_EDGE")
    bmp = _bump(nt, (150, -300), 0.3, 0.005)
    _link(nt, v.outputs["Distance"], bmp.inputs["Height"])
    _link(nt, bmp.outputs["Normal"], bsdf.inputs["Normal"])


def b_jelly(mat, p):
    nt = _nt(mat)
    out, bsdf = _pbr(nt, (0.95, 0.45, 0.55, 1), 0.15, 0.0)
    _set(bsdf, "Transmission Weight", 0.72)
    _set(bsdf, "IOR", 1.42)
    _set(bsdf, "Subsurface Weight", 0.35)
    _set(bsdf, "Subsurface Scale", 0.05)
    _set(bsdf, "Coat Weight", 0.4)


def b_acrylic(mat, p):
    nt = _nt(mat)
    out, bsdf = _pbr(nt, (0.85, 0.88, 0.92, 1), 0.55, 0.0)
    _set(bsdf, "Transmission Weight", 0.45)
    _set(bsdf, "IOR", 1.49)
    nz = _noise(nt, (-500, -300), 40.0, 2.0, 0.5)
    rp = _ramp(nt, (-200, -300), [(0.0, (0.45, 0.45, 0.45, 1)), (1.0, (0.9, 0.9, 0.9, 1))])
    _link(nt, nz.outputs["Fac"], rp.inputs["Fac"])
    _link(nt, rp.outputs["Color"], bsdf.inputs["Roughness"])


def b_metal_matte(mat, p):
    nt = _nt(mat)
    out, bsdf = _pbr(nt, (0.62, 0.63, 0.66, 1), 0.62, 1.0)
    nz = _noise(nt, (-500, -300), 60.0, 3.0, 0.6)
    bmp = _bump(nt, (150, -300), 0.12, 0.004)
    _link(nt, nz.outputs["Fac"], bmp.inputs["Height"])
    _link(nt, bmp.outputs["Normal"], bsdf.inputs["Normal"])


def b_metal_rust(mat, p):
    nt = _nt(mat)
    out = _out(nt, (1000, 0))
    nz = _noise(nt, (-700, 0), 9.0, 6.0, 0.75)
    rp = _ramp(nt, (-400, 0), [
        (0.35, (0.42, 0.44, 0.46, 1)),
        (0.55, (0.55, 0.30, 0.15, 1)),
        (0.8, (0.30, 0.16, 0.08, 1)),
    ], interp="EASE")
    bsdf = _principled(nt, (300, 0))
    _set(bsdf, "Roughness", 0.75)
    _set(bsdf, "Metallic", 0.85)
    _link(nt, rp.outputs["Color"], bsdf.inputs["Base Color"])
    _link(nt, bsdf.outputs[0], out.inputs["Surface"])
    bmp = _bump(nt, (0, -300), 0.4, 0.01)
    _link(nt, nz.outputs["Fac"], bmp.inputs["Height"])
    _link(nt, bmp.outputs["Normal"], bsdf.inputs["Normal"])


def b_lowpoly(mat, p):
    """Low Poly：平直着色 + 每个面微不同的色（法线驱动）"""
    nt = _nt(mat)
    _clear(nt)
    out = _out(nt, (1500, 0))
    geo = _geo(nt, (-800, 0))
    sep = _add(nt, "ShaderNodeSeparateXYZ", (-600, 0))
    _link(nt, geo.outputs["Normal"], sep.inputs["Vector"])
    nz = _add(nt, "ShaderNodeTexNoise", (-600, -260))
    _set(nz, "Scale", 1.0)
    _link(nt, geo.outputs["Normal"], nz.inputs["Vector"])
    rp = _ramp(nt, (-350, -260),
               [(0.35, (0.72, 0.80, 0.92, 1)),
                (0.65, (0.92, 0.90, 0.84, 1))], interp="CONSTANT")
    _link(nt, nz.outputs["Fac"], rp.inputs["Fac"])
    em = _emission(nt, (200, 0))
    _link(nt, rp.outputs["Color"], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


def b_ps1(mat, p):
    nt = _nt(mat)
    out = _out(nt, (1100, 0))
    tc = _tc(nt, (-900, 0))
    mp = _add(nt, "ShaderNodeMapping", (-700, 0))
    mp.inputs["Scale"].default_value = (1, 1, 1)
    nz = _noise(nt, (-450, 0), 6.0, 1.0, 0.4)
    rp = _ramp(nt, (-200, 0), [
        (0.3, (0.30, 0.22, 0.40, 1)),
        (0.5, (0.55, 0.42, 0.65, 1)),
        (0.7, (0.80, 0.70, 0.55, 1)),
    ], interp="CONSTANT")
    em = _emission(nt, (200, 0))
    _link(nt, nz.outputs["Fac"], rp.inputs["Fac"])
    _link(nt, rp.outputs["Color"], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


def b_paper(mat, p):
    """超扁平纸片：纸色随机 + 边缘压暗（厚度感）+ 纸纤维噪声"""
    nt = _nt(mat)
    _clear(nt)
    paper = _obj_random_color(nt, [
        (0.15, (0.95, 0.93, 0.87, 1)),
        (0.45, (0.99, 0.97, 0.90, 1)),
        (0.72, (0.88, 0.91, 0.86, 1)),
        (0.90, (0.96, 0.90, 0.84, 1)),
    ], (-980, 120))
    out = _out(nt, (1500, 0))
    lw = _add(nt, "ShaderNodeLayerWeight", (-700, 60))
    _set(lw, "Blend", 0.5)
    edge_rp = _ramp(nt, (-460, 60),
                    [(0.0, (1.0, 1.0, 1.0, 1)),
                     (0.85, (0.62, 0.58, 0.52, 1))], interp="EASE")
    _link(nt, lw.outputs["Facing"], edge_rp.inputs["Fac"])

    fib = _noise(nt, (-700, -320), 85.0, 6.0, 0.75)
    fib_rp = _ramp(nt, (-460, -320),
                   [(0.35, (0.93, 0.93, 0.93, 1)), (0.7, (1.03, 1.03, 1.03, 1))],
                   interp="EASE")
    _link(nt, fib.outputs["Fac"], fib_rp.inputs["Fac"])

    m1 = _mix(nt, (-150, 0), "MULTIPLY", 1.0)
    _link(nt, paper.outputs["Color"], m1.inputs[MIX_A])
    _link(nt, edge_rp.outputs["Color"], m1.inputs[MIX_B])
    m2 = _mix(nt, (150, 0), "MULTIPLY", 1.0)
    _link(nt, m1.outputs[2], m2.inputs[MIX_A])
    _link(nt, fib_rp.outputs["Color"], m2.inputs[MIX_B])

    em = _emission(nt, (480, 0))
    _link(nt, m2.outputs[2], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


def b_macaron(mat, p):
    """马卡龙：高饱和糖果随机色 + 柔和边缘提亮（糖霜感）"""
    nt = _nt(mat)
    _clear(nt)
    base = _obj_random_color(nt, [
        (0.12, (1.00, 0.62, 0.80, 1)),   # 草莓
        (0.34, (0.62, 0.90, 0.78, 1)),   # 薄荷
        (0.56, (1.00, 0.88, 0.45, 1)),   # 柠檬
        (0.76, (0.72, 0.70, 0.98, 1)),   # 薰衣草
        (0.92, (1.00, 0.74, 0.56, 1)),   # 蜜桃
    ], (-980, 120))

    out = _out(nt, (1500, 0))
    lw = _add(nt, "ShaderNodeLayerWeight", (-700, -260))
    _set(lw, "Blend", 0.35)
    glow = _ramp(nt, (-460, -260),
                 [(0.55, (0.85, 0.85, 0.85, 1)),
                  (1.0, (1.32, 1.28, 1.30, 1))], interp="EASE")
    _link(nt, lw.outputs["Facing"], glow.inputs["Fac"])

    nz = _noise(nt, (-700, -520), 6.0, 2.0, 0.5)
    var = _ramp(nt, (-460, -520),
                [(0.3, (0.94, 0.94, 0.94, 1)), (0.7, (1.06, 1.06, 1.06, 1))])
    _link(nt, nz.outputs["Fac"], var.inputs["Fac"])

    m1 = _mix(nt, (-150, 0), "MULTIPLY", 1.0)
    _link(nt, base.outputs["Color"], m1.inputs[MIX_A])
    _link(nt, glow.outputs["Color"], m1.inputs[MIX_B])
    m2 = _mix(nt, (150, 0), "MULTIPLY", 1.0)
    _link(nt, m1.outputs[2], m2.inputs[MIX_A])
    _link(nt, var.outputs["Color"], m2.inputs[MIX_B])

    em = _emission(nt, (480, 0))
    _link(nt, m2.outputs[2], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


def b_morandi(mat, p):
    """莫兰迪：低饱和随机色 + 明显但柔和的明度层次（灰调层次感）"""
    nt = _nt(mat)
    _clear(nt)
    base = _obj_random_color(nt, [
        (0.12, (0.74, 0.72, 0.68, 1)),
        (0.34, (0.66, 0.70, 0.68, 1)),
        (0.56, (0.78, 0.74, 0.70, 1)),
        (0.76, (0.70, 0.68, 0.74, 1)),
        (0.92, (0.75, 0.77, 0.72, 1)),
    ], (-980, 120))

    out = _out(nt, (1500, 0))
    # 低频大块明暗：莫兰迪的"灰调层次"靠这个
    big = _noise(nt, (-760, -260), 2.2, 3.0, 0.55)
    big_rp = _ramp(nt, (-500, -260),
                   [(0.25, (0.72, 0.72, 0.72, 1)),
                    (0.75, (1.14, 1.14, 1.14, 1))], interp="EASE")
    _link(nt, big.outputs["Fac"], big_rp.inputs["Fac"])

    fine = _noise(nt, (-760, -520), 30.0, 4.0, 0.6)
    fine_rp = _ramp(nt, (-500, -520),
                    [(0.35, (0.96, 0.96, 0.96, 1)), (0.7, (1.03, 1.03, 1.03, 1))])
    _link(nt, fine.outputs["Fac"], fine_rp.inputs["Fac"])

    m1 = _mix(nt, (-180, 0), "MULTIPLY", 1.0)
    _link(nt, base.outputs["Color"], m1.inputs[MIX_A])
    _link(nt, big_rp.outputs["Color"], m1.inputs[MIX_B])
    m2 = _mix(nt, (120, 0), "MULTIPLY", 1.0)
    _link(nt, m1.outputs[2], m2.inputs[MIX_A])
    _link(nt, fine_rp.outputs["Color"], m2.inputs[MIX_B])

    em = _emission(nt, (450, 0))
    _link(nt, m2.outputs[2], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


def b_mono(mat, p):
    """单色双色：暗部/亮部两个色，用光照亮度做分界（真正的 duotone）"""
    nt = _nt(mat)
    _clear(nt)
    out = _out(nt, (1400, 0))

    dif = _diffuse(nt, (-900, 200), (0.85, 0.85, 0.85, 1))
    s2 = _s2rgb(nt, (-700, 200))
    bw = _add(nt, "ShaderNodeRGBToBW", (-500, 200))
    _link(nt, dif.outputs[0], s2.inputs[0])
    _link(nt, s2.outputs["Color"], bw.inputs["Color"])

    rp = _ramp(nt, (-260, 200), [
        (0.10, (0.06, 0.07, 0.14, 1)),   # 暗部：深靛
        (0.55, (0.30, 0.36, 0.58, 1)),
        (0.88, (0.92, 0.90, 0.84, 1)),   # 亮部：暖白
    ], interp="EASE")
    _link(nt, bw.outputs["Val"], rp.inputs["Fac"])

    em = _emission(nt, (200, 100))
    _link(nt, rp.outputs["Color"], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


def b_retro90(mat, p):
    """复古 90s：紫/青/橙三色渐变 + 轻微网点颗粒"""
    nt = _nt(mat)
    _clear(nt)
    out = _out(nt, (1500, 0))

    tc = _tc(nt, (-1100, 0))
    mp = _add(nt, "ShaderNodeMapping", (-900, 0))
    mp.inputs["Scale"].default_value = (1.4, 1.4, 1.4)
    _link(nt, tc.outputs["Object"], mp.inputs["Vector"])

    wave = _noise(nt, (-680, 0), 1.8, 2.0, 0.5)
    _link(nt, mp.outputs["Vector"], wave.inputs["Vector"])

    rp = _ramp(nt, (-420, 0), [
        (0.20, (0.28, 0.14, 0.46, 1)),   # 葡萄紫
        (0.45, (0.16, 0.58, 0.62, 1)),   # 湖水青
        (0.72, (0.95, 0.55, 0.24, 1)),   # 夕阳橙
        (0.90, (0.98, 0.82, 0.42, 1)),   # 奶黄
    ], interp="EASE")
    _link(nt, wave.outputs["Fac"], rp.inputs["Fac"])

    # 复古颗粒
    wn = _add(nt, "ShaderNodeTexWhiteNoise", (-680, -340))
    wn.noise_dimensions = "3D"
    _link(nt, tc.outputs["Object"], wn.inputs["Vector"])
    grain = _ramp(nt, (-420, -340),
                  [(0.35, (0.93, 0.93, 0.93, 1)), (0.65, (1.05, 1.05, 1.05, 1))])
    _link(nt, wn.outputs["Value"], grain.inputs["Fac"])

    m1 = _mix(nt, (-120, 0), "MULTIPLY", 1.0)
    _link(nt, rp.outputs["Color"], m1.inputs[MIX_A])
    _link(nt, grain.outputs["Color"], m1.inputs[MIX_B])

    em = _emission(nt, (300, 0))
    _link(nt, m1.outputs[2], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


def b_warmcool(mat, p):
    nt = _nt(mat)
    out = _out(nt, (1100, 0))
    fr = _fresnel(nt, (-300, -100))
    rp = _ramp(nt, (0, 0), [(0.35, (0.15, 0.30, 0.75, 1)), (0.75, (0.95, 0.45, 0.15, 1))],
               interp="EASE")
    em = _emission(nt, (400, 0))
    _link(nt, fr.outputs["Fac"], rp.inputs["Fac"])
    _link(nt, rp.outputs["Color"], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


def b_wire(mat, p):
    nt = _nt(mat)
    out = _out(nt, (900, 0))
    w = _wire(nt, (-100, 0), 0.01)
    rp = _ramp(nt, (150, 0), [(0.5, (0.05, 0.05, 0.05, 1)), (0.5, (0.9, 0.9, 0.9, 1))],
               interp="CONSTANT")
    em = _emission(nt, (500, 0))
    _link(nt, w.outputs["Fac"], rp.inputs["Fac"])
    _link(nt, rp.outputs["Color"], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


def b_wire_solid(mat, p):
    nt = _nt(mat)
    out = _out(nt, (1200, 0))
    w = _wire(nt, (-400, -200), 0.008)
    base = _emission(nt, (0, 200), (0.35, 0.55, 0.75, 1), 1.0)
    line = _emission(nt, (0, -200), (0.03, 0.05, 0.08, 1), 1.0)
    mx = _mixs(nt, (600, 0), 0.0)
    _link(nt, w.outputs["Fac"], mx.inputs["Fac"])
    _link(nt, base.outputs[0], mx.inputs[1])
    _link(nt, line.outputs[0], mx.inputs[2])
    _link(nt, mx.outputs[0], out.inputs["Surface"])


def b_rim(mat, p):
    nt = _nt(mat)
    out = _out(nt, (1100, 0))
    lw = _add(nt, "ShaderNodeLayerWeight", (-400, -100))
    _set(lw, "Blend", 0.35)
    rp = _ramp(nt, (-100, 0), [(0.55, (0, 0, 0, 1)), (0.72, (1.0, 0.45, 0.15, 1))],
               interp="EASE")
    em = _emission(nt, (300, 0), strength=3.0)
    _link(nt, lw.outputs["Facing"], rp.inputs["Fac"])
    _link(nt, rp.outputs["Color"], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


def b_film_grain(mat, p):
    """胶片颗粒：White Noise 做像素级噪点，叠在漫反射上"""
    nt = _nt(mat)
    _clear(nt)
    out = _out(nt, (1300, 0))

    tc = _add(nt, "ShaderNodeTexCoord", (-1000, -200))
    wn = _add(nt, "ShaderNodeTexWhiteNoise", (-800, -200))
    wn.noise_dimensions = "3D"
    _link(nt, tc.outputs["Object"], wn.inputs["Vector"])

    grain = _ramp(nt, (-600, -200), [(0.35, (0.55, 0.55, 0.55, 1)),
                                     (0.65, (1.35, 1.35, 1.35, 1))], interp="LINEAR")
    _link(nt, wn.outputs["Value"], grain.inputs["Fac"])

    dif = _diffuse(nt, (-400, 250), (0.82, 0.78, 0.72, 1))
    s2 = _s2rgb(nt, (-200, 250))
    _link(nt, dif.outputs[0], s2.inputs[0])

    mul = _mix(nt, (150, 100), "MULTIPLY", 0.55)
    _link(nt, s2.outputs["Color"], mul.inputs[MIX_A])
    _link(nt, grain.outputs["Color"], mul.inputs[MIX_B])

    em = _emission(nt, (500, 0))
    _link(nt, mul.outputs[2], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


def b_glow(mat, p):
    nt = _nt(mat)
    out = _out(nt, (1200, 0))
    lw = _add(nt, "ShaderNodeLayerWeight", (-500, -100))
    _set(lw, "Blend", 0.5)
    rp = _ramp(nt, (-200, 0), [
        (0.0, (0.05, 0.10, 0.35, 1)),
        (0.55, (0.25, 0.55, 1.0, 1)),
        (0.8, (1.0, 0.35, 0.85, 1)),
    ], interp="EASE")
    em = _emission(nt, (250, 0), strength=2.5)
    _link(nt, lw.outputs["Facing"], rp.inputs["Fac"])
    _link(nt, rp.outputs["Color"], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


def b_gothic(mat, p):
    nt = _nt(mat)
    out, bsdf = _pbr(nt, (0.10, 0.08, 0.12, 1), 0.55, 0.1)
    lw = _add(nt, "ShaderNodeLayerWeight", (-500, -200))
    rp = _ramp(nt, (-200, -200), [(0.6, (0.0, 0.0, 0.0, 1)), (0.85, (0.55, 0.10, 0.15, 1))])
    em = _emission(nt, (150, -200), strength=1.5)
    _link(nt, lw.outputs["Facing"], rp.inputs["Fac"])
    _link(nt, rp.outputs["Color"], em.inputs["Color"])
    mx = _mixs(nt, (600, 0), 0.25)
    _link(nt, bsdf.outputs[0], mx.inputs[1])
    _link(nt, em.outputs[0], mx.inputs[2])
    _link(nt, mx.outputs[0], out.inputs["Surface"])


def b_steampunk(mat, p):
    nt = _nt(mat)
    out, bsdf = _pbr(nt, (0.45, 0.28, 0.14, 1), 0.45, 0.9)
    nz = _noise(nt, (-500, -300), 20.0, 5.0, 0.65)
    bmp = _bump(nt, (150, -300), 0.25, 0.008)
    _link(nt, nz.outputs["Fac"], bmp.inputs["Height"])
    _link(nt, bmp.outputs["Normal"], bsdf.inputs["Normal"])
    _set(bsdf, "Coat Weight", 0.3)


def b_cyberpunk(mat, p):
    nt = _nt(mat)
    out = _out(nt, (1200, 0))
    lw = _add(nt, "ShaderNodeLayerWeight", (-500, -100))
    rp = _ramp(nt, (-200, 0), [
        (0.0, (0.03, 0.02, 0.10, 1)),
        (0.45, (0.00, 0.85, 1.00, 1)),
        (0.7, (1.00, 0.10, 0.75, 1)),
    ], interp="EASE")
    em = _emission(nt, (250, 0), strength=2.2)
    _link(nt, lw.outputs["Facing"], rp.inputs["Fac"])
    _link(nt, rp.outputs["Color"], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


def b_zen(mat, p):
    """禅意极简：灰绿/米白随机 + 极缓慢的明度过渡（空灵感）"""
    nt = _nt(mat)
    _clear(nt)
    base = _obj_random_color(nt, [
        (0.20, (0.62, 0.64, 0.58, 1)),
        (0.55, (0.70, 0.70, 0.64, 1)),
        (0.85, (0.56, 0.58, 0.56, 1)),
    ], (-1000, 120))

    out = _out(nt, (1500, 0))
    slow = _noise(nt, (-760, -260), 0.9, 2.0, 0.4)
    slow_rp = _ramp(nt, (-500, -260),
                    [(0.2, (0.80, 0.80, 0.80, 1)), (0.8, (1.12, 1.12, 1.12, 1))],
                    interp="EASE")
    _link(nt, slow.outputs["Fac"], slow_rp.inputs["Fac"])

    lw = _add(nt, "ShaderNodeLayerWeight", (-760, -560))
    _set(lw, "Blend", 0.5)
    edge = _ramp(nt, (-500, -560),
                 [(0.0, (1.0, 1.0, 1.0, 1)), (1.0, (0.70, 0.70, 0.70, 1))], interp="EASE")
    _link(nt, lw.outputs["Facing"], edge.inputs["Fac"])

    m1 = _mix(nt, (-180, 0), "MULTIPLY", 1.0)
    _link(nt, base.outputs["Color"], m1.inputs[MIX_A])
    _link(nt, slow_rp.outputs["Color"], m1.inputs[MIX_B])
    m2 = _mix(nt, (120, 0), "MULTIPLY", 1.0)
    _link(nt, m1.outputs[2], m2.inputs[MIX_A])
    _link(nt, edge.outputs["Color"], m2.inputs[MIX_B])

    em = _emission(nt, (450, 0))
    _link(nt, m2.outputs[2], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


def b_fairy(mat, p):
    nt = _nt(mat)
    out = _out(nt, (1200, 0))
    lw = _add(nt, "ShaderNodeLayerWeight", (-500, -100))
    _set(lw, "Blend", 0.4)
    rp = _ramp(nt, (-200, 0), [
        (0.0, (0.55, 0.75, 0.95, 1)),
        (0.6, (1.00, 0.85, 0.95, 1)),
        (0.9, (1.00, 0.98, 0.85, 1)),
    ], interp="EASE")
    em = _emission(nt, (250, 0), strength=1.4)
    _link(nt, lw.outputs["Facing"], rp.inputs["Fac"])
    _link(nt, rp.outputs["Color"], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


def b_wasteland(mat, p):
    nt = _nt(mat)
    out = _out(nt, (1000, 0))
    nz = _noise(nt, (-700, 0), 10.0, 6.0, 0.7)
    rp = _ramp(nt, (-400, 0), [
        (0.3, (0.28, 0.25, 0.20, 1)),
        (0.55, (0.55, 0.45, 0.32, 1)),
        (0.8, (0.40, 0.30, 0.22, 1)),
    ], interp="EASE")
    bsdf = _principled(nt, (250, 0))
    _set(bsdf, "Roughness", 0.88)
    _link(nt, rp.outputs["Color"], bsdf.inputs["Base Color"])
    _link(nt, bsdf.outputs[0], out.inputs["Surface"])


# ---------------------------------------------------------------------------
# 风格注册表
# ---------------------------------------------------------------------------

# (id, 分类, 名称, builder, 是否需要描边)
STYLES = [
    ("toon_ink", "NPR·Toon", "粗勾线日系", b_toon_ink, True),
    ("toon_soft", "NPR·Toon", "柔和无描边", b_toon_soft, False),
    ("toon_paint", "NPR·Toon", "美式厚涂", b_toon_paint, False),
    ("toon_hard", "NPR·Toon", "硬阴影双色", b_toon_hard, True),
    ("sketch", "NPR·手绘", "素描排线", b_sketch, False),
    ("oil", "NPR·手绘", "油画笔触", b_oil, False),
    ("watercolor", "NPR·手绘", "水彩通透", b_watercolor, False),
    ("crayon", "NPR·手绘", "彩铅蜡笔", b_crayon, False),
    ("halftone", "NPR·印刷", "半调网点", b_halftone, False),
    ("woodcut", "NPR·印刷", "木刻版画", b_woodcut, True),
    ("silkscreen", "NPR·印刷", "丝网印刷", b_silkscreen, False),
    ("inkwash", "NPR·国风", "水墨写意", b_inkwash, False),
    ("qinglv", "NPR·国风", "青绿山水", b_qinglv, False),
    ("gongbi", "NPR·国风", "工笔重彩", b_gongbi, True),
    ("uscomic", "NPR·漫画", "美漫硬阴影", b_uscomic, True),
    ("jpcomic", "NPR·漫画", "日系分层", b_jpcomic, False),
    ("clay", "材质", "黏土", b_clay, False),
    ("gk", "材质", "手办涂装", b_gk, False),
    ("plaster", "材质", "石膏白模", b_plaster, False),
    ("pottery", "材质", "粗陶", b_pottery, False),
    ("ceramic", "材质", "釉面陶瓷", b_ceramic, False),
    ("felt", "材质", "毛毡", b_felt, False),
    ("knit", "材质", "针织", b_knit, False),
    ("cardboard", "材质", "卡纸纸艺", b_cardboard, False),
    ("jelly", "材质", "糖块果冻", b_jelly, False),
    ("acrylic", "材质", "磨砂亚克力", b_acrylic, False),
    ("metal_matte", "材质", "磨砂金属", b_metal_matte, False),
    ("metal_rust", "材质", "锈蚀金属", b_metal_rust, False),
    ("lowpoly", "形体", "Low Poly", b_lowpoly, False),
    ("ps1", "形体", "PS1 复古", b_ps1, False),
    ("paper", "形体", "超扁平纸片", b_paper, False),
    ("macaron", "色彩", "马卡龙", b_macaron, False),
    ("morandi", "色彩", "莫兰迪", b_morandi, False),
    ("mono", "色彩", "单色双色", b_mono, False),
    ("retro90", "色彩", "复古 90s", b_retro90, False),
    ("warmcool", "色彩", "极限冷暖", b_warmcool, False),
    ("wire", "特殊", "纯线框", b_wire, False),
    ("wire_solid", "特殊", "线框+实体", b_wire_solid, False),
    ("rim", "特殊", "自发光轮廓", b_rim, False),
    ("film_grain", "特殊", "胶片颗粒", b_film_grain, False),
    ("glow", "特殊", "色散辉光", b_glow, False),
    ("gothic", "题材", "哥特暗黑", b_gothic, False),
    ("steampunk", "题材", "蒸汽朋克", b_steampunk, False),
    ("cyberpunk", "题材", "赛博朋克", b_cyberpunk, False),
    ("zen", "题材", "禅意极简", b_zen, False),
    ("fairy", "题材", "童话奇幻", b_fairy, False),
    ("wasteland", "题材", "艺术化废土", b_wasteland, False),
]

STYLE_INDEX = {s[0]: s for s in STYLES}
CATEGORIES = []
for _s in STYLES:
    if _s[1] not in CATEGORIES:
        CATEGORIES.append(_s[1])

ENUM_ITEMS = [(s[0], s[2], f"{s[1]} · {s[2]}") for s in STYLES]


# ---------------------------------------------------------------------------
# 应用逻辑
# ---------------------------------------------------------------------------

def _targets(context):
    obs = [o for o in context.selected_objects if o.type == "MESH"]
    if not obs and context.active_object and context.active_object.type == "MESH":
        obs = [context.active_object]
    return obs


def _apply_to_object(ob, style_id, make_new=True):
    info = STYLE_INDEX.get(style_id)
    if info is None:
        return None
    _sid, _cat, label, builder, need_outline = info

    if not ob.data.materials:
        ob.data.materials.append(None)

    slot = 0
    mat = ob.data.materials[slot]
    if mat is None or make_new:
        mat = bpy.data.materials.new(f"{label}_{ob.name}")
        mat.use_nodes = True
        if ob.data.materials:
            ob.data.materials[slot] = mat
        else:
            ob.data.materials.append(mat)

    mat.use_nodes = True
    _clear(mat.node_tree)          # 关键：先清空，否则节点会越叠越多
    try:
        builder(mat, {})
    except Exception as exc:
        print(f"[SF] build {style_id} failed: {exc}")
        return None

    nt = mat.node_tree

    # EEVEE 提示
    if bpy.context.scene.render.engine not in {"BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"}:
        try:
            bpy.context.scene.render.engine = "BLENDER_EEVEE"
        except Exception:
            pass

    # 描边：加 Solidify 反向壳
    for m in list(ob.modifiers):
        if m.name.startswith("SF_Outline"):
            ob.modifiers.remove(m)
    if need_outline:
        m = ob.modifiers.new("SF_Outline", "SOLIDIFY")
        m.thickness = -0.012
        m.offset = 1.0
        m.use_flip_normals = True
        m.use_rim = False
    return mat


class SF_OT_apply(Operator):
    """把选中的风格应用到选中物体"""

    bl_idname = "sf.apply"
    bl_label = "应用风格"
    bl_options = {"REGISTER", "UNDO"}

    style: StringProperty(default="toon_ink")
    new_material: BoolProperty(default=True)

    def execute(self, context):
        obs = _targets(context)
        if not obs:
            self.report({"WARNING"}, "先选一个网格物体")
            return {"CANCELLED"}
        ok = 0
        for ob in obs:
            if _apply_to_object(ob, self.style, self.new_material):
                ok += 1
        info = STYLE_INDEX.get(self.style)
        name = info[2] if info else self.style
        self.report({"INFO"}, f"{name} 已应用到 {ok} 个物体")
        return {"FINISHED"}


class SF_OT_pick(Operator):
    """弹出风格选择器（Alt+Shift+S）"""

    bl_idname = "sf.pick"
    bl_label = "选择风格"
    bl_options = {"REGISTER", "UNDO"}

    style: EnumProperty(name="风格", items=ENUM_ITEMS)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_popup(self, event)

    def execute(self, context):
        return bpy.ops.sf.apply(style=self.style)


class SF_OT_cycle(Operator):
    """在选中物体上循环切换风格"""

    bl_idname = "sf.cycle"
    bl_label = "下一个风格"
    bl_options = {"REGISTER", "UNDO"}

    direction: bpy.props.IntProperty(default=1)
    _idx = 0

    def execute(self, context):
        obs = _targets(context)
        if not obs:
            self.report({"WARNING"}, "先选一个物体")
            return {"CANCELLED"}
        mat = obs[0].data.materials[0] if obs[0].data.materials else None
        cur = None
        if mat:
            for sid, _c, label, _b, _o in STYLES:
                if mat.name.startswith(label):
                    cur = sid
                    break
        ids = [s[0] for s in STYLES]
        i = ids.index(cur) if cur in ids else -1
        nxt = ids[(i + self.direction) % len(ids)]
        return bpy.ops.sf.apply(style=nxt)


class SF_OT_reset(Operator):
    """把材质恢复成素坯（去掉风格节点）"""

    bl_idname = "sf.reset"
    bl_label = "恢复素坯"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obs = _targets(context)
        for ob in obs:
            for m in list(ob.modifiers):
                if m.name.startswith("SF_"):
                    ob.modifiers.remove(m)
            mat = ob.data.materials[0] if ob.data.materials else None
            if mat:
                nt = _nt(mat)
                _clear(nt)
                out = _out(nt, (300, 0))
                bsdf = _principled(nt, (0, 0))
                _link(nt, bsdf.outputs[0], out.inputs["Surface"])
        self.report({"INFO"}, f"已恢复 {len(obs)} 个物体")
        return {"FINISHED"}


class SF_OT_lib(Operator):
    """一次生成全部风格的示例材质（放进材质库）"""

    bl_idname = "sf.lib"
    bl_label = "生成全部风格材质"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        made = 0
        for sid, cat, label, builder, _o in STYLES:
            name = f"SF_{sid}"
            mat = bpy.data.materials.get(name)
            if mat is None:
                mat = bpy.data.materials.new(name)
            mat.use_nodes = True
            _clear(_nt(mat))
            try:
                builder(mat, {})
                made += 1
            except Exception as exc:
                print(f"[SF] {sid}: {exc}")
        self.report({"INFO"}, f"生成 {made} 个风格材质（SF_*）")
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# 菜单
# ---------------------------------------------------------------------------

class SF_MT_styles(Menu):
    bl_idname = "SF_MT_styles"
    bl_label = "风格材质"

    def draw(self, context):
        layout = self.layout
        cur_cat = None
        for sid, cat, label, _b, _o in STYLES:
            if cat != cur_cat:
                cur_cat = cat
                layout.separator()
                layout.label(text=cat)
            op = layout.operator("sf.apply", text=label)
            op.style = sid


def _menu_func(self, context):
    self.layout.separator()
    self.layout.menu("SF_MT_styles", icon="MATERIAL")


# ---------------------------------------------------------------------------
# 面板
# ---------------------------------------------------------------------------



# ===========================================================================
# 世界环境支持
# ===========================================================================
#
# 物体材质是"贴在被观察的东西上"，World 是"包住整个场景的壳"。
# 同一套风格名，World 这边要用完全不同的节点结构：
#   - 输出是 ShaderNodeOutputWorld（不是 OutputMaterial）
#   - 用 Background 节点（不是 Emission/Principled）
#   - 坐标用 Generated（在 World 里它表示"视线方向"，-1~1）
#
# 所以这里单独写一套 _w_* 生成器，只在名字上和 47 种风格对齐。

def _w_out(nt, loc=(900, 0)):
    return _add(nt, "ShaderNodeOutputWorld", loc)


def _w_bg(nt, loc=(600, 0), strength=1.0):
    n = _add(nt, "ShaderNodeBackground", loc)
    _set(n, "Strength", strength)
    return n


def _w_vgrad(nt, bg, stops, interp="EASE", from_min=-1.0, from_max=1.0):
    """上下渐变天空：Generated.Z 作为竖直方向"""
    tc = _add(nt, "ShaderNodeTexCoord", (-1100, 0))
    sep = _add(nt, "ShaderNodeSeparateXYZ", (-900, 0))
    _link(nt, tc.outputs["Generated"], sep.inputs["Vector"])

    mr = _add(nt, "ShaderNodeMapRange", (-700, 0))
    _set(mr, "From Min", from_min)
    _set(mr, "From Max", from_max)
    _link(nt, sep.outputs["Z"], mr.inputs["Value"])

    rp = _ramp(nt, (-450, 0), stops, interp)
    _link(nt, mr.outputs["Result"], rp.inputs["Fac"])
    _link(nt, rp.outputs["Color"], bg.inputs["Color"])
    return rp


def _w_cloud(nt, bg, sky_stops, cloud_stops, scale=2.6, cover=0.5):
    """渐变天空 + 噪波云层"""
    rp = _w_vgrad(nt, bg, sky_stops)
    tc = _add(nt, "ShaderNodeTexCoord", (-1100, -400))
    nz = _noise(nt, (-880, -400), scale, 5.0, 0.62)
    _link(nt, tc.outputs["Generated"], nz.inputs["Vector"])
    cr = _ramp(nt, (-640, -400), cloud_stops, "EASE")
    _link(nt, nz.outputs["Fac"], cr.inputs["Fac"])

    mx = _mix(nt, (-180, -120), "MIX", cover)
    _link(nt, rp.outputs["Color"], mx.inputs[MIX_A])
    _link(nt, cr.outputs["Color"], mx.inputs[MIX_B])
    _link(nt, mx.outputs[2], bg.inputs["Color"])
    return rp


def _w_stars(nt, bg, sky_stops, star_color=(1, 1, 1, 1), density=0.985):
    """暗色天幕 + 星点"""
    rp = _w_vgrad(nt, bg, sky_stops)
    tc = _add(nt, "ShaderNodeTexCoord", (-1100, -400))
    wn = _add(nt, "ShaderNodeTexWhiteNoise", (-880, -400))
    wn.noise_dimensions = "3D"
    _link(nt, tc.outputs["Generated"], wn.inputs["Vector"])
    cr = _ramp(nt, (-640, -400),
               [(density, (0, 0, 0, 1)), (0.9995, star_color)], "CONSTANT")
    _link(nt, wn.outputs["Value"], cr.inputs["Fac"])

    add = _add(nt, "ShaderNodeMix", (-180, -120))
    add.data_type = "RGBA"
    add.blend_type = "ADD"
    add.inputs[MIX_F].default_value = 1.0
    _link(nt, rp.outputs["Color"], add.inputs[MIX_A])
    _link(nt, cr.outputs["Color"], add.inputs[MIX_B])
    _link(nt, add.outputs[2], bg.inputs["Color"])
    return rp


def _w_solid(nt, bg, color, strength=1.0):
    bg.inputs["Color"].default_value = color
    _set(bg, "Strength", strength)


# --- World 风格表：名字对齐 47 种里适合当天空的那些 ---

def w_soft(nt, bg):
    _w_vgrad(nt, bg, [(0.0, (0.42, 0.62, 0.88, 1)),
                      (0.55, (0.75, 0.87, 0.97, 1)),
                      (1.0, (0.98, 0.99, 1.0, 1))])


def w_toon_ink(nt, bg):
    _w_vgrad(nt, bg, [(0.0, (0.30, 0.42, 0.72, 1)),
                      (0.48, (0.55, 0.72, 0.92, 1)),
                      (0.52, (0.90, 0.94, 1.0, 1))], "CONSTANT")


def w_watercolor(nt, bg):
    _w_cloud(nt, bg,
             [(0.0, (0.55, 0.72, 0.95, 1)), (1.0, (0.97, 0.98, 1.0, 1))],
             [(0.35, (0.80, 0.88, 0.97, 1)), (0.7, (1.0, 1.0, 1.0, 1))],
             scale=1.8, cover=0.55)


def w_inkwash(nt, bg):
    _w_cloud(nt, bg,
             [(0.0, (0.72, 0.73, 0.70, 1)), (1.0, (0.95, 0.95, 0.93, 1))],
             [(0.28, (0.55, 0.56, 0.54, 1)), (0.72, (1.0, 1.0, 1.0, 1))],
             scale=2.2, cover=0.6)


def w_qinglv(nt, bg):
    # 青绿山水：整片天都是青绿调，只在下方更深，加一层云雾
    _w_cloud(nt, bg,
             [(0.0, (0.34, 0.52, 0.42, 1)),
              (0.5, (0.50, 0.68, 0.56, 1)),
              (1.0, (0.76, 0.86, 0.74, 1))],
             [(0.32, (0.26, 0.44, 0.36, 1)), (0.74, (0.88, 0.94, 0.86, 1))],
             scale=2.0, cover=0.45)


def w_cyberpunk(nt, bg):
    _w_stars(nt, bg, [(0.0, (0.10, 0.02, 0.28, 1)),
                      (0.45, (0.30, 0.02, 0.42, 1)),
                      (1.0, (0.02, 0.20, 0.38, 1))],
             star_color=(1.0, 0.35, 0.85, 1), density=0.975)


def w_gothic(nt, bg):
    _w_cloud(nt, bg,
             [(0.0, (0.03, 0.02, 0.05, 1)), (1.0, (0.14, 0.10, 0.18, 1))],
             [(0.4, (0.02, 0.01, 0.03, 1)), (0.75, (0.20, 0.12, 0.22, 1))],
             scale=3.2, cover=0.42)


def w_fairy(nt, bg):
    _w_cloud(nt, bg,
             [(0.0, (0.62, 0.55, 0.90, 1)), (1.0, (1.0, 0.88, 0.95, 1))],
             [(0.35, (0.80, 0.72, 0.98, 1)), (0.7, (1.0, 1.0, 0.96, 1))],
             scale=1.6, cover=0.5)


def w_glow(nt, bg):
    _w_vgrad(nt, bg, [(0.0, (0.05, 0.08, 0.32, 1)),
                      (0.5, (0.18, 0.30, 0.72, 1)),
                      (1.0, (0.55, 0.35, 0.85, 1))])


def w_warmcool(nt, bg):
    _w_vgrad(nt, bg, [(0.0, (0.10, 0.25, 0.72, 1)),
                      (0.5, (0.55, 0.55, 0.72, 1)),
                      (1.0, (0.95, 0.52, 0.18, 1))])


def w_retro90(nt, bg):
    _w_vgrad(nt, bg, [(0.0, (0.28, 0.12, 0.46, 1)),
                      (0.5, (0.85, 0.42, 0.32, 1)),
                      (1.0, (0.98, 0.80, 0.36, 1))])


def w_macaron(nt, bg):
    _w_vgrad(nt, bg, [(0.0, (0.72, 0.62, 0.95, 1)),
                      (0.55, (1.0, 0.78, 0.88, 1)),
                      (1.0, (0.98, 0.95, 0.85, 1))])


def w_morandi(nt, bg):
    _w_vgrad(nt, bg, [(0.0, (0.52, 0.55, 0.54, 1)),
                      (1.0, (0.78, 0.78, 0.74, 1))])


def w_mono(nt, bg):
    _w_vgrad(nt, bg, [(0.0, (0.06, 0.07, 0.12, 1)),
                      (1.0, (0.82, 0.82, 0.80, 1))])


def w_zen(nt, bg):
    _w_vgrad(nt, bg, [(0.0, (0.58, 0.60, 0.56, 1)),
                      (1.0, (0.80, 0.80, 0.76, 1))])


def w_paper(nt, bg):
    _w_solid(nt, bg, (0.93, 0.91, 0.86, 1), 1.0)


def w_wasteland(nt, bg):
    _w_cloud(nt, bg,
             [(0.0, (0.62, 0.48, 0.30, 1)), (1.0, (0.86, 0.74, 0.52, 1))],
             [(0.4, (0.48, 0.36, 0.24, 1)), (0.78, (0.92, 0.82, 0.62, 1))],
             scale=2.4, cover=0.45)


def w_sketch(nt, bg):
    _w_solid(nt, bg, (0.94, 0.93, 0.90, 1), 1.0)


# style_id -> World 生成函数
WORLD_BUILDERS = {
    "toon_soft":  w_soft,
    "toon_ink":   w_toon_ink,
    "toon_paint": w_watercolor,
    "watercolor": w_watercolor,
    "inkwash":    w_inkwash,
    "qinglv":     w_qinglv,
    "cyberpunk":  w_cyberpunk,
    "gothic":     w_gothic,
    "fairy":      w_fairy,
    "glow":       w_glow,
    "warmcool":   w_warmcool,
    "retro90":    w_retro90,
    "macaron":    w_macaron,
    "morandi":    w_morandi,
    "mono":       w_mono,
    "zen":        w_zen,
    "paper":      w_paper,
    "wasteland":  w_wasteland,
    "sketch":     w_sketch,
}

# 面板里 World 下拉用的清单（顺序按场景常见度）
WORLD_ORDER = ["toon_soft", "toon_ink", "watercolor", "inkwash", "qinglv",
               "cyberpunk", "gothic", "fairy", "glow", "warmcool",
               "retro90", "macaron", "morandi", "mono", "zen", "paper",
               "wasteland", "sketch"]


def apply_world_style(style_id, strength=1.0, ambient=0.08, split=True):
    """把风格套到当前场景的 World

    关键：World 的 Background 同时是"背景色"和"环境光"。
    浅色天空会让环境光变得极强，把卡通材质（Emission）整片推成纯白。

    所以默认用 Light Path 拆成两路：
        摄像机射线看到 -> 风格化的天空（亮、好看）
        其它射线（漫反射反弹）-> 一个很暗的环境 Background（弱环境光）

    这样天空亮但不污染物体颜色。split=False 时退回单路（旧行为）。
    """
    sc = bpy.context.scene
    if sc.world is None:
        sc.world = bpy.data.worlds.new("StyleForge_World")
    w = sc.world
    w.use_nodes = True
    nt = w.node_tree
    _clear(nt)

    out = _w_out(nt, (1400, 0))
    bg_sky = _w_bg(nt, (600, 120), strength=strength)

    fn = WORLD_BUILDERS.get(style_id)
    if fn is None:
        _w_solid(nt, bg_sky, (0.05, 0.05, 0.06, 1), strength)
    else:
        try:
            fn(nt, bg_sky)
        except Exception as exc:
            print(f"[SF] world {style_id} failed: {exc}")
            _w_solid(nt, bg_sky, (0.6, 0.65, 0.7, 1), strength)
    _set(bg_sky, "Strength", strength)

    if not split:
        _link(nt, bg_sky.outputs[0], out.inputs["Surface"])
        return w

    # 环境光那一路：暗、不参与看到
    bg_amb = _w_bg(nt, (600, -260), strength=ambient)
    bg_amb.inputs["Color"].default_value = (0.55, 0.62, 0.72, 1)

    lp = _add(nt, "ShaderNodeLightPath", (350, -520))
    mx = _mixs(nt, (1050, 0), 0.0)
    _link(nt, lp.outputs["Is Camera Ray"], mx.inputs["Fac"])
    _link(nt, bg_amb.outputs[0], mx.inputs[1])   # Fac=0：非相机射线 -> 弱环境
    _link(nt, bg_sky.outputs[0], mx.inputs[2])   # Fac=1：相机射线 -> 天空
    _link(nt, mx.outputs[0], out.inputs["Surface"])
    return w


def _all_scene_meshes(context):
    """场景里所有可见可渲染的网格（排除相机/灯光/空物体）"""
    return [o for o in context.scene.objects
            if o.type == "MESH" and not o.hide_render]


# ---------------------------------------------------------------------------
# 世界环境 Operator
# ---------------------------------------------------------------------------

class SF_OT_apply_world(Operator):
    """把风格套到 World（天空/环境背景）"""

    bl_idname = "sf.apply_world"
    bl_label = "应用到世界"
    bl_options = {"REGISTER", "UNDO"}

    style: StringProperty(default="toon_soft")

    def execute(self, context):
        sc = context.scene
        self.report({"INFO"}, f"世界已切换到 {self.style}（强度 {sc.sf_world_strength:.2f}）")
        apply_world_style(self.style, sc.sf_world_strength,
                          sc.sf_world_ambient, sc.sf_world_split)
        return {"FINISHED"}


class SF_OT_apply_scene(Operator):
    """把风格套到场景里所有网格物体"""

    bl_idname = "sf.apply_scene"
    bl_label = "应用到整个场景"
    bl_options = {"REGISTER", "UNDO"}

    style: StringProperty(default="toon_ink")
    include_world: BoolProperty(default=True, name="同时套用世界")

    def execute(self, context):
        obs = _all_scene_meshes(context)
        if not obs:
            self.report({"WARNING"}, "场景里没有网格物体")
            return {"CANCELLED"}
        ok = 0
        for ob in obs:
            if _apply_to_object(ob, self.style, make_new=False):
                ok += 1
        msg = f"{ok} 个物体 -> {self.style}"
        if self.include_world and self.style in WORLD_BUILDERS:
            apply_world_style(self.style, context.scene.sf_world_strength,
                              context.scene.sf_world_ambient,
                              context.scene.sf_world_split)
            msg += "（含世界）"
        self.report({"INFO"}, msg)
        return {"FINISHED"}


class SF_OT_scene_preset(Operator):
    """一键场景预设：物体材质 + 世界 + 灯光强度 + 渲染设置"""

    bl_idname = "sf.scene_preset"
    bl_label = "场景预设一键套用"
    bl_options = {"REGISTER", "UNDO"}

    style: StringProperty(default="toon_ink")

    def execute(self, context):
        sc = context.scene
        obs = _all_scene_meshes(context)
        n = 0
        for ob in obs:
            if _apply_to_object(ob, self.style, make_new=False):
                n += 1
        apply_world_style(self.style, sc.sf_world_strength,
                          sc.sf_world_ambient, sc.sf_world_split)

        # 卡通类关掉环境光遮蔽/泛光会把色阶搞脏，这里统一成干净的设置
        toon_like = {"toon_ink", "toon_soft", "toon_paint", "toon_hard",
                     "uscomic", "jpcomic", "halftone", "woodcut", "silkscreen",
                     "paper", "mono", "macaron", "morandi", "zen", "lowpoly"}
        try:
            ee = sc.eevee
            if hasattr(ee, "use_gtao"):
                ee.use_gtao = self.style not in toon_like
            if hasattr(ee, "use_bloom"):
                ee.use_bloom = self.style in {"glow", "cyberpunk", "rim", "warmcool"}
        except Exception:
            pass

        try:
            sc.view_settings.view_transform = "Standard" if self.style in toon_like else "AgX"
        except Exception:
            pass

        # 卡通类材质是 Emission，强光会把它整片推到纯白（ColorRamp 顶到最亮那一档）。
        # 所以套卡通风格时把灯压下来，让色阶有层次。
        clamped = 0
        if self.style in toon_like:
            for ob in sc.objects:
                if ob.type != "LIGHT":
                    continue
                try:
                    if ob.data.energy > 2.0:
                        ob.data.energy = 2.0
                        clamped += 1
                except Exception:
                    pass

        self.report({"INFO"},
                    f"{n} 个物体 + 世界 -> {self.style}"
                    + (f"（压了 {clamped} 盏灯）" if clamped else ""))
        return {"FINISHED"}


class SF_OT_world_reset(Operator):
    """世界恢复默认（灰色环境光）"""

    bl_idname = "sf.world_reset"
    bl_label = "世界恢复默认"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        sc = context.scene
        if sc.world is None:
            return {"CANCELLED"}
        nt = sc.world.node_tree
        _clear(nt)
        out = _w_out(nt)
        bg = _w_bg(nt, strength=1.0)
        _w_solid(nt, bg, (0.05, 0.05, 0.05, 1), 1.0)
        _link(nt, bg.outputs[0], out.inputs["Surface"])
        self.report({"INFO"}, "世界已恢复默认")
        return {"FINISHED"}



class SF_PT_main(Panel):
    bl_label = "风格工坊"
    bl_idname = "SF_PT_main"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "风格工坊"

    def draw_header(self, context):
        self.layout.label(text="", icon="MATERIAL")

    def draw(self, context):
        layout = self.layout
        sc = context.scene

        col = layout.column(align=True)
        col.scale_y = 1.25
        col.operator("sf.pick", icon="WINDOW", text="选择风格（Alt+Shift+S）")

        row = col.row(align=True)
        row.operator("sf.cycle", text="◀", icon="TRIA_LEFT").direction = -1
        row.operator("sf.cycle", text="▶", icon="TRIA_RIGHT").direction = 1
        col.operator("sf.reset", icon="LOOP_BACK")

        col.separator()
        col.prop(sc, "sf_category", text="分类")
        cat = sc.sf_category

        box = col.box()
        box.label(text=cat, icon="MATERIAL")
        grid = box.column(align=True)
        items = [s for s in STYLES if cat == "全部" or s[1] == cat]
        for i in range(0, len(items), 2):
            r = grid.row(align=True)
            for s in items[i:i + 2]:
                r.scale_y = 1.15
                r.operator("sf.apply", text=s[2]).style = s[0]

        col.separator()
        col.operator("sf.lib", icon="MATERIAL", text="生成全部风格材质库")

        # ---- 世界环境 ----
        col.separator()
        wbox = col.box()
        wbox.label(text="世界环境", icon="WORLD")
        wbox.prop(sc, "sf_world_strength", text="天空亮度")
        wbox.prop(sc, "sf_world_ambient", text="环境光强")
        wbox.prop(sc, "sf_world_split", text="天空/环境分离")

        wg = wbox.column(align=True)
        items_w = [s for s in STYLES if s[0] in WORLD_ORDER]
        for i in range(0, len(items_w), 2):
            r = wg.row(align=True)
            for s2 in items_w[i:i + 2]:
                op = r.operator("sf.apply_world", text=s2[2])
                op.style = s2[0]
        wbox.operator("sf.world_reset", icon="LOOP_BACK", text="世界恢复默认")

        sep = col.box()
        sep.label(text="整个场景", icon="SCENE_DATA")
        sep.operator("sf.apply_scene", icon="MATERIAL", text="全部物体套这个风格")
        sep.operator("sf.scene_preset", icon="SHADERFX", text="场景预设一键套用")

        # ---- 自定义组合 ----
        col.separator()
        box = col.box()
        box.label(text="自定义组合", icon="NODETREE")
        box.operator("sf.combo_save", icon="ADD",
                     text="保存选中节点为组合")
        if sc.sf_combos:
            box.template_list("SF_UL_combos", "", sc, "sf_combos",
                              sc, "sf_combo_index", rows=4)
            r = box.row(align=True)
            r.operator("sf.combo_apply", icon="MATERIAL", text="应用")
            r.operator("sf.combo_update", icon="FILE_REFRESH", text="覆盖")
            r = box.row(align=True)
            r.operator("sf.combo_rename", icon="OUTLINER_DATA_FONT", text="改名")
            r.operator("sf.combo_delete", icon="X", text="")
            r = box.row(align=True)
            r.operator("sf.combo_move", text="▲").direction = -1
            r.operator("sf.combo_move", text="▼").direction = 1
        r = box.row(align=True)
        r.operator("sf.combo_export", icon="EXPORT", text="导出")
        r.operator("sf.combo_import", icon="IMPORT", text="导入")


class SF_PT_help(Panel):
    bl_label = "47 种风格一览"
    bl_idname = "SF_PT_help"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "风格工坊"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        col = layout.column(align=True)
        col.scale_y = 0.8
        last = None
        for sid, cat, label, _b, _o in STYLES:
            if cat != last:
                last = cat
                col.separator()
                col.label(text=cat, icon="DOT")
            col.label(text=f"   {label}")
        col.separator()
        col.label(text="Alt+Shift+S 弹出选择器", icon="WINDOW")
        col.label(text="Shift+A → 风格材质", icon="ADD")


# ---------------------------------------------------------------------------
# 注册
# ---------------------------------------------------------------------------



# ===========================================================================
# 自定义组合系统
# ===========================================================================

import json
import os

_COMBO_PROPS = (
    "data_type", "blend_type", "operation", "wave_type", "bands_direction",
    "feature", "vector_type", "interpolation", "noise_dimensions",
    "voronoi_dimensions", "distance", "clamp_type", "extension",
)


def _combo_path():
    try:
        return bpy.utils.user_resource("CONFIG", path="style_forge_combos.json")
    except Exception:
        return os.path.join(os.path.expanduser("~"), "style_forge_combos.json")


def _serialize_nodes(nt, nodes):
    nodes = [n for n in nodes if n.type != "OUTPUT_MATERIAL"]
    if not nodes:
        return None
    idx = {n.name: i for i, n in enumerate(nodes)}
    data = {"version": 1, "nodes": [], "links": [], "terminal": None}

    for n in nodes:
        item = {"idname": n.bl_idname, "name": n.name,
                "loc": [round(float(v), 1) for v in n.location],
                "props": {}, "inputs": {}, "ramp": None}
        for p in _COMBO_PROPS:
            if hasattr(n, p):
                try:
                    item["props"][p] = getattr(n, p)
                except Exception:
                    pass
        if n.type == "VALTORGB":
            cr = n.color_ramp
            item["ramp"] = {"interp": cr.interpolation,
                            "elements": [[round(float(e.position), 4), list(e.color)]
                                         for e in cr.elements]}
        if n.type == "TEX_IMAGE" and n.image:
            item["image"] = n.image.name
        for i, sock in enumerate(n.inputs):
            if sock.is_linked:
                continue
            try:
                v = sock.default_value
                if hasattr(v, "__len__"):
                    item["inputs"][str(i)] = [round(float(x), 5) for x in v]
                else:
                    item["inputs"][str(i)] = round(float(v), 5)
            except Exception:
                pass
        data["nodes"].append(item)

    for l in nt.links:
        if l.from_node.name in idx and l.to_node.name in idx:
            try:
                data["links"].append({
                    "from": idx[l.from_node.name],
                    "from_socket": list(l.from_node.outputs).index(l.from_socket),
                    "to": idx[l.to_node.name],
                    "to_socket": list(l.to_node.inputs).index(l.to_socket),
                })
            except ValueError:
                pass

    out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
    if out and out.inputs["Surface"].is_linked:
        lk = out.inputs["Surface"].links[0]
        if lk.from_node.name in idx:
            data["terminal"] = {"node": idx[lk.from_node.name],
                                "socket": list(lk.from_node.outputs).index(lk.from_socket)}
    if data["terminal"] is None:
        cand = None
        for i, n in enumerate(nodes):
            if any(x.type == "SHADER" for x in n.outputs):
                if cand is None or n.location.x > nodes[cand].location.x:
                    cand = i
        if cand is not None:
            sock = next(j for j, x in enumerate(nodes[cand].outputs) if x.type == "SHADER")
            data["terminal"] = {"node": cand, "socket": sock}
    return data


def _deserialize_nodes(nt, data):
    created = []
    for item in data.get("nodes", []):
        try:
            n = nt.nodes.new(item["idname"])
        except Exception:
            created.append(None)
            continue
        n.location = item.get("loc", [0, 0])
        for k, v in item.get("props", {}).items():
            try:
                setattr(n, k, v)
            except Exception:
                pass
        rp = item.get("ramp")
        if rp:
            cr = n.color_ramp
            cr.interpolation = rp.get("interp", "LINEAR")
            els = rp.get("elements") or []
            while len(cr.elements) > 1:
                cr.elements.remove(cr.elements[-1])
            if els:
                cr.elements[0].position = els[0][0]
                cr.elements[0].color = els[0][1]
                for pos, col in els[1:]:
                    e = cr.elements.new(pos)
                    e.color = col
        img = item.get("image")
        if img:
            try:
                n.image = bpy.data.images.get(img)
            except Exception:
                pass
        for k, v in item.get("inputs", {}).items():
            try:
                n.inputs[int(k)].default_value = tuple(v) if isinstance(v, list) else v
            except Exception:
                pass
        created.append(n)

    for l in data.get("links", []):
        try:
            a, b = created[l["from"]], created[l["to"]]
            if a is None or b is None:
                continue
            nt.links.new(a.outputs[l["from_socket"]], b.inputs[l["to_socket"]])
        except Exception:
            pass

    term = data.get("terminal")
    if term and term["node"] < len(created) and created[term["node"]] is not None:
        try:
            return created, created[term["node"]].outputs[term["socket"]]
        except Exception:
            pass
    return created, None


def _save_combo_lib(scene):
    items = []
    for c in scene.sf_combos:
        try:
            items.append({"name": c.name, "order": c.order, "note": c.note,
                          "payload": json.loads(c.payload) if c.payload else None})
        except Exception:
            continue
    items.sort(key=lambda x: (x["order"], x["name"]))
    try:
        with open(_combo_path(), "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=1)
    except Exception as exc:
        print(f"[SF] save combos: {exc}")


def _load_combo_lib(scene):
    p = _combo_path()
    if not os.path.isfile(p):
        return 0
    try:
        with open(p, "r", encoding="utf-8") as f:
            items = json.load(f)
    except Exception:
        return 0
    scene.sf_combos.clear()
    for i, it in enumerate(items):
        c = scene.sf_combos.add()
        c.name = it.get("name", f"combo{i}")
        c.order = it.get("order", i)
        c.note = it.get("note", "")
        c.payload = json.dumps(it.get("payload"), ensure_ascii=False)
    return len(items)


def _shader_tree(context):
    screen = getattr(context, "screen", None)
    if screen:
        for area in screen.areas:
            if area.type != "NODE_EDITOR":
                continue
            sp = area.spaces.active
            if getattr(sp, "tree_type", "") == "ShaderNodeTree" and sp.id:
                return sp.id, sp.id.node_tree
    ob = context.active_object
    if ob and ob.type == "MESH" and ob.data.materials:
        m = ob.data.materials[0]
        if m and m.use_nodes:
            return m, m.node_tree
    return None, None


class SF_ComboItem(PropertyGroup):
    name: StringProperty(name="名称")
    order: IntProperty(name="排序", default=0)
    note: StringProperty(name="备注")
    payload: StringProperty(name="数据")


class SF_UL_combos(UIList):
    def draw_item(self, context, layout, data, item, icon, active_data,
                  active_propname, index):
        row = layout.row(align=True)
        row.label(text=item.name, icon="NODETREE")
        try:
            n = len(json.loads(item.payload).get("nodes", []))
        except Exception:
            n = 0
        row.label(text=f"{n} 节点")


class SF_OT_combo_save(Operator):
    """把当前材质里选中的节点保存成可复用组合"""

    bl_idname = "sf.combo_save"
    bl_label = "保存选中节点为组合"
    bl_options = {"REGISTER", "UNDO"}

    combo_name: StringProperty(name="组合名", default="我的组合")

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=340)

    def execute(self, context):
        mat, nt = _shader_tree(context)
        if nt is None:
            self.report({"WARNING"}, "先在着色器编辑器里打开一个材质")
            return {"CANCELLED"}
        sel = [n for n in nt.nodes if n.select]
        if not sel:
            sel = [n for n in nt.nodes if n.type != "OUTPUT_MATERIAL"]
        data = _serialize_nodes(nt, sel)
        if not data:
            self.report({"WARNING"}, "没有可保存的节点")
            return {"CANCELLED"}
        sc = context.scene
        item = sc.sf_combos.add()
        item.name = self.combo_name
        item.order = max([c.order for c in sc.sf_combos] + [0]) + 1
        item.payload = json.dumps(data, ensure_ascii=False)
        sc.sf_combo_index = len(sc.sf_combos) - 1
        _save_combo_lib(sc)
        self.report({"INFO"}, f"已保存「{self.combo_name}」{len(data['nodes'])} 个节点")
        return {"FINISHED"}


class SF_OT_combo_apply(Operator):
    """把组合应用到选中物体"""

    bl_idname = "sf.combo_apply"
    bl_label = "应用组合"
    bl_options = {"REGISTER", "UNDO"}

    index: IntProperty(default=-1)

    def execute(self, context):
        sc = context.scene
        i = self.index if self.index >= 0 else sc.sf_combo_index
        if not (0 <= i < len(sc.sf_combos)):
            self.report({"WARNING"}, "先选一个组合")
            return {"CANCELLED"}
        combo = sc.sf_combos[i]
        try:
            data = json.loads(combo.payload or "{}")
        except Exception:
            return {"CANCELLED"}
        obs = _targets(context)
        if not obs:
            self.report({"WARNING"}, "先选一个网格物体")
            return {"CANCELLED"}
        n = 0
        for ob in obs:
            mat = bpy.data.materials.new(f"SF_{combo.name}_{ob.name}")
            mat.use_nodes = True
            _clear(mat.node_tree)
            nodes, term = _deserialize_nodes(mat.node_tree, data)
            out = _out(mat.node_tree, (900, 0))
            if term is not None:
                _link(mat.node_tree, term, out.inputs["Surface"])
            else:
                em = _emission(mat.node_tree, (500, 0))
                _link(mat.node_tree, em.outputs[0], out.inputs["Surface"])
            if not ob.data.materials:
                ob.data.materials.append(mat)
            else:
                ob.data.materials[0] = mat
            n += 1
        if bpy.context.scene.render.engine not in {"BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"}:
            try:
                bpy.context.scene.render.engine = "BLENDER_EEVEE"
            except Exception:
                pass
        self.report({"INFO"}, f"「{combo.name}」应用到 {n} 个物体")
        return {"FINISHED"}


class SF_OT_combo_update(Operator):
    """用当前选中的节点覆盖这个组合"""

    bl_idname = "sf.combo_update"
    bl_label = "用选中节点覆盖"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        sc = context.scene
        i = sc.sf_combo_index
        if not (0 <= i < len(sc.sf_combos)):
            self.report({"WARNING"}, "先选一个组合")
            return {"CANCELLED"}
        mat, nt = _shader_tree(context)
        if nt is None:
            self.report({"WARNING"}, "先打开一个材质")
            return {"CANCELLED"}
        sel = [n for n in nt.nodes if n.select] or \
              [n for n in nt.nodes if n.type != "OUTPUT_MATERIAL"]
        data = _serialize_nodes(nt, sel)
        if not data:
            return {"CANCELLED"}
        sc.sf_combos[i].payload = json.dumps(data, ensure_ascii=False)
        _save_combo_lib(sc)
        self.report({"INFO"}, f"已更新「{sc.sf_combos[i].name}」")
        return {"FINISHED"}


class SF_OT_combo_rename(Operator):
    """给这个组合改名"""

    bl_idname = "sf.combo_rename"
    bl_label = "重命名组合"
    bl_options = {"REGISTER", "UNDO"}

    combo_name: StringProperty(name="新名字")

    def invoke(self, context, event):
        sc = context.scene
        if 0 <= sc.sf_combo_index < len(sc.sf_combos):
            self.combo_name = sc.sf_combos[sc.sf_combo_index].name
        return context.window_manager.invoke_props_dialog(self, width=340)

    def execute(self, context):
        sc = context.scene
        i = sc.sf_combo_index
        if not (0 <= i < len(sc.sf_combos)) or not self.combo_name.strip():
            return {"CANCELLED"}
        sc.sf_combos[i].name = self.combo_name.strip()
        _save_combo_lib(sc)
        return {"FINISHED"}


class SF_OT_combo_delete(Operator):
    """删除这个组合"""

    bl_idname = "sf.combo_delete"
    bl_label = "删除组合"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        sc = context.scene
        i = sc.sf_combo_index
        if not (0 <= i < len(sc.sf_combos)):
            return {"CANCELLED"}
        sc.sf_combos.remove(i)
        sc.sf_combo_index = max(0, min(i, len(sc.sf_combos) - 1))
        _save_combo_lib(sc)
        return {"FINISHED"}


class SF_OT_combo_move(Operator):
    """调整组合顺序"""

    bl_idname = "sf.combo_move"
    bl_label = "移动组合"
    bl_options = {"REGISTER", "UNDO"}

    direction: IntProperty(default=1)

    def execute(self, context):
        sc = context.scene
        i = sc.sf_combo_index
        j = i + self.direction
        if not (0 <= i < len(sc.sf_combos)) or not (0 <= j < len(sc.sf_combos)):
            return {"CANCELLED"}
        # 交换 order 再按 order 重排
        a, b = sc.sf_combos[i], sc.sf_combos[j]
        a.order, b.order = b.order, a.order
        if a.order == b.order:
            a.order = b.order + self.direction
        sc.sf_combo_index = j
        _save_combo_lib(sc)
        return {"FINISHED"}


class SF_OT_combo_export(Operator):
    """把整个组合库导出成 JSON 文件"""

    bl_idname = "sf.combo_export"
    bl_label = "导出组合库"
    bl_options = {"REGISTER"}

    filepath: StringProperty(subtype="FILE_PATH")
    filter_glob: StringProperty(default="*.json", options={"HIDDEN"})

    def invoke(self, context, event):
        if not self.filepath:
            self.filepath = os.path.join(os.path.expanduser("~"),
                                         "style_forge_combos.json")
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        items = []
        for c in context.scene.sf_combos:
            try:
                items.append({"name": c.name, "order": c.order, "note": c.note,
                              "payload": json.loads(c.payload)})
            except Exception:
                pass
        try:
            with open(self.filepath, "w", encoding="utf-8") as f:
                json.dump(items, f, ensure_ascii=False, indent=1)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, f"导出 {len(items)} 个组合")
        return {"FINISHED"}


class SF_OT_combo_import(Operator):
    """从 JSON 文件导入组合库（追加）"""

    bl_idname = "sf.combo_import"
    bl_label = "导入组合库"
    bl_options = {"REGISTER", "UNDO"}

    filepath: StringProperty(subtype="FILE_PATH")
    filter_glob: StringProperty(default="*.json", options={"HIDDEN"})

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        try:
            with open(self.filepath, "r", encoding="utf-8") as f:
                items = json.load(f)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        sc = context.scene
        base = max([c.order for c in sc.sf_combos] + [0])
        for i, it in enumerate(items):
            c = sc.sf_combos.add()
            c.name = it.get("name", f"imported{i}")
            c.order = base + i + 1
            c.note = it.get("note", "")
            c.payload = json.dumps(it.get("payload"), ensure_ascii=False)
        _save_combo_lib(sc)
        self.report({"INFO"}, f"导入 {len(items)} 个组合")
        return {"FINISHED"}


def _on_load_combo_lib(dummy=None):
    try:
        sc = bpy.context.scene
        if sc:
            _load_combo_lib(sc)
    except Exception:
        pass


_classes = (
    SF_OT_apply,
    SF_OT_pick,
    SF_OT_cycle,
    SF_OT_reset,
    SF_OT_lib,
    SF_MT_styles,
    SF_OT_apply_world,
    SF_OT_apply_scene,
    SF_OT_scene_preset,
    SF_OT_world_reset,
    SF_ComboItem,
    SF_UL_combos,
    SF_OT_combo_save,
    SF_OT_combo_apply,
    SF_OT_combo_update,
    SF_OT_combo_rename,
    SF_OT_combo_delete,
    SF_OT_combo_move,
    SF_OT_combo_export,
    SF_OT_combo_import,
    SF_PT_main,
    SF_PT_help,
)

_cat_items = [("全部", "全部", "所有风格")] + [(c, c, c) for c in CATEGORIES]

_addon_keymaps = []


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)

    bpy.types.Scene.sf_category = EnumProperty(
        name="分类", items=_cat_items, default="全部"
    )
    bpy.types.Scene.sf_world_strength = FloatProperty(
        name="环境强度", default=1.0, min=0.0, max=5.0)
    bpy.types.Scene.sf_world_style = StringProperty(default="toon_soft")
    bpy.types.Scene.sf_world_ambient = FloatProperty(
        name="环境光强", default=0.08, min=0.0, max=2.0,
        description="天空作为光源的强度。卡通风格要压很低，否则物体被推成纯白")
    bpy.types.Scene.sf_world_split = BoolProperty(
        name="天空/环境分离", default=True,
        description="看到的是亮天空，参与照明的是暗环境（Light Path 分离）")
    bpy.types.Scene.sf_combos = bpy.props.CollectionProperty(type=SF_ComboItem)
    bpy.types.Scene.sf_combo_index = bpy.props.IntProperty(name="当前组合", default=0)

    bpy.app.handlers.load_post.append(_on_load_combo_lib)

    bpy.types.VIEW3D_MT_add.append(_menu_func)
    bpy.types.NODE_MT_add.append(_menu_func)

    wm = bpy.context.window_manager
    if wm:
        kc = wm.keyconfigs.addon
        if kc:
            km = kc.keymaps.new(name="3D View", space_type="VIEW_3D")
            kmi = km.keymap_items.new("sf.pick", "S", "PRESS", alt=True, shift=True)
            _addon_keymaps.append((km, kmi))
            km2 = kc.keymaps.new(name="Node Editor", space_type="NODE_EDITOR")
            kmi2 = km2.keymap_items.new("sf.pick", "S", "PRESS", alt=True, shift=True)
            _addon_keymaps.append((km2, kmi2))
    print(f"[SF] registered {len(STYLES)} styles")


def unregister():
    for km, kmi in _addon_keymaps:
        try:
            km.keymap_items.remove(kmi)
        except Exception:
            pass
    _addon_keymaps.clear()

    try:
        bpy.types.VIEW3D_MT_add.remove(_menu_func)
        bpy.types.NODE_MT_add.remove(_menu_func)
    except Exception:
        pass

    try:
        bpy.app.handlers.load_post.remove(_on_load_combo_lib)
    except Exception:
        pass
    for _p in ("sf_category", "sf_combos", "sf_combo_index", "sf_world_strength", "sf_world_style", "sf_world_ambient", "sf_world_split"):
        if hasattr(bpy.types.Scene, _p):
            delattr(bpy.types.Scene, _p)

    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
    print("[SF] unregistered")


if __name__ == "__main__":
    register()
