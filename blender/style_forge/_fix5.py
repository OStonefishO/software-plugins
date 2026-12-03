# -*- coding: utf-8 -*-
"""重写 5 个做坏的风格：halftone / sketch / film_grain / gongbi / silkscreen"""
import io

P = r"D:\AI agent 大玩家\DSH拓展内容\software-plugins\blender\style_forge\style_forge.py"
s = io.open(P, encoding="utf-8").read()


def replace_func(src, name, next_name, new_code):
    a = src.index(f"def {name}(mat, p):")
    b = src.index(f"def {next_name}(mat, p):")
    return src[:a] + new_code + src[b:]


HALFTONE = r'''def b_halftone(mat, p):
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


'''


SKETCH = r'''def b_sketch(mat, p):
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


'''


FILM = r'''def b_film_grain(mat, p):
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


'''


GONGBI = r'''def b_gongbi(mat, p):
    """工笔重彩：大块平滑色（红/绿/金）+ 细描边

    不用高频噪声（会碎成三角），用低频噪声驱动三色渐变
    """
    nt = _nt(mat)
    _clear(nt)
    out = _out(nt, (1500, 0))

    nz = _noise(nt, (-1000, 100), 1.4, 2.0, 0.45)
    rp = _ramp(nt, (-750, 100), [
        (0.30, (0.86, 0.62, 0.52, 1)),
        (0.52, (0.36, 0.66, 0.56, 1)),
        (0.74, (0.88, 0.74, 0.38, 1)),
    ], interp="EASE")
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


'''


SILK = r'''def b_silkscreen(mat, p):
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

    mx = _mixs(nt, (1200, -200), 1.0)
    _link(nt, e1.outputs[0], mx.inputs[1])
    _link(nt, e2.outputs[0], mx.inputs[2])
    _link(nt, mx.outputs[0], out.inputs["Surface"])


'''


s = replace_func(s, "b_halftone", "b_woodcut", HALFTONE)
s = replace_func(s, "b_sketch", "b_oil", SKETCH)
s = replace_func(s, "b_gongbi", "b_uscomic", GONGBI)
s = replace_func(s, "b_film_grain", "b_glow", FILM)
s = replace_func(s, "b_silkscreen", "b_inkwash", SILK)

io.open(P, "w", encoding="utf-8", newline="\n").write(s)
print("5 styles rewritten")
