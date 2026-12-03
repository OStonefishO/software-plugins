# -*- coding: utf-8 -*-
"""微调：silkscreen 用 Add Shader 叠两层网点；gongbi 加深成浓艳重彩"""
import io

P = r"D:\AI agent 大玩家\DSH拓展内容\software-plugins\blender\style_forge\style_forge.py"
s = io.open(P, encoding="utf-8").read()

# --- gongbi 加深 ---
s = s.replace(
    '''    rp = _ramp(nt, (-750, 100), [
        (0.30, (0.86, 0.62, 0.52, 1)),
        (0.52, (0.36, 0.66, 0.56, 1)),
        (0.74, (0.88, 0.74, 0.38, 1)),
    ], interp="EASE")''',
    '''    rp = _ramp(nt, (-750, 100), [
        (0.28, (0.88, 0.18, 0.12, 1)),
        (0.50, (0.08, 0.48, 0.34, 1)),
        (0.72, (0.95, 0.72, 0.08, 1)),
    ], interp="CONSTANT")''')

# --- silkscreen 用 Add Shader ---
s = s.replace(
    '''    mx = _mixs(nt, (1200, -200), 1.0)
    _link(nt, e1.outputs[0], mx.inputs[1])
    _link(nt, e2.outputs[0], mx.inputs[2])
    _link(nt, mx.outputs[0], out.inputs["Surface"])''',
    '''    # 两层网点叠加（Add），红点蓝点重叠处变深 —— 丝网印刷的套色逻辑
    add = _add(nt, "ShaderNodeAddShader", (1200, -200))
    _link(nt, e1.outputs[0], add.inputs[0])
    _link(nt, e2.outputs[0], add.inputs[1])
    _link(nt, add.outputs[0], out.inputs["Surface"])''')

io.open(P, "w", encoding="utf-8", newline="\n").write(s)
print("tweaked")
