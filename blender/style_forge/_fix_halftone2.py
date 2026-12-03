# -*- coding: utf-8 -*-
"""第二轮：加大点径、降密度、给亮度做对比拉伸"""
import io

P = r"D:\AI agent 大玩家\DSH拓展内容\software-plugins\blender\style_forge\style_forge.py"
s = io.open(P, encoding="utf-8").read()

NEW = r'''def b_halftone(mat, p):
    """标准半调：规整格点 + 点径随亮度变化

    Object 坐标 -> Mapping(密度) -> Fraction -> Subtract 0.5 -> Length = 到格心距离 D
    Diffuse -> ShaderToRGB -> BW = 亮度 L
    L 先过一道 ColorRamp 做对比拉伸（报纸网点是硬对比，不是线性）
    半径 R = (1 - L') * 0.75     暗处点大，亮处点小甚至没有
    D < R -> 黑点
    """
    nt = _nt(mat)
    _clear(nt)
    out = _out(nt, (1600, 0))

    # --- 规整格点 ---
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

    # --- 亮度 + 对比拉伸 ---
    dif = _diffuse(nt, (-1100, 340), (0.92, 0.92, 0.92, 1))
    s2 = _s2rgb(nt, (-900, 340))
    bw = _add(nt, "ShaderNodeRGBToBW", (-700, 340))
    _link(nt, dif.outputs[0], s2.inputs[0])
    _link(nt, s2.outputs["Color"], bw.inputs["Color"])

    # 报纸网点的对比是压过的：0.35 以下全黑，0.75 以上全白
    cr = _ramp(nt, (-480, 340), [(0.30, (0.0, 0.0, 0.0, 1)),
                                 (0.78, (1.0, 1.0, 1.0, 1))], interp="EASE")
    _link(nt, bw.outputs["Val"], cr.inputs["Fac"])

    inv = _add(nt, "ShaderNodeMath", (-260, 340))
    inv.operation = "SUBTRACT"
    inv.inputs[0].default_value = 1.0
    _link(nt, cr.outputs["Color"], inv.inputs[1])

    radius = _add(nt, "ShaderNodeMath", (-60, 340))
    radius.operation = "MULTIPLY"
    radius.inputs[1].default_value = 0.75
    _link(nt, inv.outputs[0], radius.inputs[0])

    lt = _add(nt, "ShaderNodeMath", (180, 40))
    lt.operation = "LESS_THAN"
    _link(nt, ln.outputs["Value"], lt.inputs[0])
    _link(nt, radius.outputs[0], lt.inputs[1])

    rp = _ramp(nt, (430, 40), [(0.0, (0.97, 0.97, 0.95, 1)),
                               (0.5, (0.04, 0.04, 0.05, 1))],
               interp="CONSTANT")
    _link(nt, lt.outputs[0], rp.inputs["Fac"])

    em = _emission(nt, (760, 0))
    _link(nt, rp.outputs["Color"], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


'''

start = s.index("def b_halftone(mat, p):")
nxt = s.index("def b_woodcut(mat, p):")
s = s[:start] + NEW + s[nxt:]

io.open(P, "w", encoding="utf-8", newline="\n").write(s)
print("halftone v2 written")
