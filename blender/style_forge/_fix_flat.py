# -*- coding: utf-8 -*-
"""重写 7 个"纯平色"风格：
   lowpoly / paper / macaron / morandi / mono / retro90 / zen

核心改动
--------
1. 加 _flat_shaded 辅助：边缘压暗 + 微噪声，保留扁平感但不再死板
2. 色彩类用 Object Info 的 Random 做"一物一色"，多物体摆一起立刻看出区别
"""
import io

P = r"D:\AI agent 大玩家\DSH拓展内容\software-plugins\blender\style_forge\style_forge.py"
s = io.open(P, encoding="utf-8").read()

HELPER = r'''def _flat_shaded(nt, base, edge=0.45, noise_amt=0.06, noise_scale=12.0,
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


'''

NEW = {}

NEW["lowpoly"] = r'''def b_lowpoly(mat, p):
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


'''

NEW["paper"] = r'''def b_paper(mat, p):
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


'''

NEW["macaron"] = r'''def b_macaron(mat, p):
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


'''

NEW["morandi"] = r'''def b_morandi(mat, p):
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


'''

NEW["mono"] = r'''def b_mono(mat, p):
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


'''

NEW["retro90"] = r'''def b_retro90(mat, p):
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


'''

NEW["zen"] = r'''def b_zen(mat, p):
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


'''

# 1) 插入辅助函数（放在 b_toon_ink 之前）
anchor = "def b_toon_ink(mat, p):"
s = s.replace(anchor, HELPER + anchor, 1)

# 2) 逐个替换
ORDER = ["lowpoly", "ps1", "paper", "macaron", "morandi",
         "mono", "retro90", "warmcool", "wire"]
for name in NEW:
    if name == "zen":
        nxt = "fairy"          # zen 在题材组，后面是 fairy
    else:
        i = ORDER.index(name)
        nxt = ORDER[i + 1]
    a = s.index(f"def b_{name}(mat, p):")
    b = s.index(f"def b_{nxt}(mat, p):")
    s = s[:a] + NEW[name] + s[b:]

io.open(P, "w", encoding="utf-8", newline="\n").write(s)
print("7 styles rewritten")
