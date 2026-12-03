# -*- coding: utf-8 -*-
"""用正确的半调算法替换 b_halftone，并顺手强化 sketch / film_grain"""
import io, sys

P = r"D:\AI agent 大玩家\DSH拓展内容\software-plugins\blender\style_forge\style_forge.py"
s = io.open(P, encoding="utf-8").read()

NEW_HALFTONE = r'''def b_halftone(mat, p):
    """标准半调：规整格点 + 点径随亮度变化

    Object 坐标 -> Mapping(缩放) -> Fraction（每格归一到 0~1）
      -> Subtract 0.5 -> Length = 到格心距离 D (0~0.707)
    Diffuse -> ShaderToRGB -> RGB to BW = 亮度 L
    半径 R = (1 - L) * 0.52        （暗处点大，亮处点小）
    D < R -> 点在圆内 -> 黑
    """
    nt = _nt(mat)
    _clear(nt)
    out = _out(nt, (1500, 0))

    # --- 规整格点 ---
    tc = _add(nt, "ShaderNodeTexCoord", (-1250, 0))
    mp = _add(nt, "ShaderNodeMapping", (-1050, 0))
    mp.inputs["Scale"].default_value = (30.0, 30.0, 30.0)
    frac = _add(nt, "ShaderNodeVectorMath", (-850, 0))
    frac.operation = "FRACTION"
    sub = _add(nt, "ShaderNodeVectorMath", (-650, 0))
    sub.operation = "SUBTRACT"
    sub.inputs[1].default_value = (0.5, 0.5, 0.5)
    ln = _add(nt, "ShaderNodeVectorMath", (-450, 0))
    ln.operation = "LENGTH"

    _link(nt, tc.outputs["Object"], mp.inputs["Vector"])
    _link(nt, mp.outputs["Vector"], frac.inputs[0])
    _link(nt, frac.outputs["Vector"], sub.inputs[0])
    _link(nt, sub.outputs["Vector"], ln.inputs[0])

    # --- 亮度 ---
    dif = _diffuse(nt, (-950, 320), (0.92, 0.92, 0.92, 1))
    s2 = _s2rgb(nt, (-750, 320))
    bw = _add(nt, "ShaderNodeRGBToBW", (-550, 320))
    _link(nt, dif.outputs[0], s2.inputs[0])
    _link(nt, s2.outputs["Color"], bw.inputs["Color"])

    inv = _add(nt, "ShaderNodeMath", (-320, 320))
    inv.operation = "SUBTRACT"
    inv.inputs[0].default_value = 1.0
    _link(nt, bw.outputs["Val"], inv.inputs[1])

    radius = _add(nt, "ShaderNodeMath", (-120, 320))
    radius.operation = "MULTIPLY"
    radius.inputs[1].default_value = 0.52
    _link(nt, inv.outputs[0], radius.inputs[0])

    lt = _add(nt, "ShaderNodeMath", (120, 0))
    lt.operation = "LESS_THAN"
    _link(nt, ln.outputs["Value"], lt.inputs[0])
    _link(nt, radius.outputs[0], lt.inputs[1])

    rp = _ramp(nt, (380, 0), [(0.0, (0.96, 0.96, 0.94, 1)),
                              (0.5, (0.06, 0.06, 0.08, 1))],
               interp="CONSTANT")
    _link(nt, lt.outputs[0], rp.inputs["Fac"])

    em = _emission(nt, (700, 0))
    _link(nt, rp.outputs["Color"], em.inputs["Color"])
    _link(nt, em.outputs[0], out.inputs["Surface"])


'''

# 找到旧 b_halftone 到下一个 def 的区间
start = s.index("def b_halftone(mat, p):")
nxt = s.index("def b_woodcut(mat, p):")
s = s[:start] + NEW_HALFTONE + s[nxt:]

io.open(P, "w", encoding="utf-8", newline="\n").write(s)
print("halftone replaced")
