# Blender

Blender 插件，一个目录一个插件。都是单文件 addon，装完就在 3D 视图的 `N` 侧栏里。

| 目录 | 插件 | 面板标签 | 解决什么 |
|---|---|---|---|
| `vertex_overlap_inspector/` | 顶点重合排查 | 顶点重合 | 模型里到处是重复顶点，法线断、着色出硬边、导出体积虚高 |
| `bone_seam_linker/` | 骨骼接缝连接 | 接缝连接 | 分块身体刚性绑骨，一摆姿势就裂开散架 |
| `weight_sanitizer/` | 权重净化器 | 权重净化 | 顶点权重混入远处骨骼，摆姿势时不相干部位被带着飞 |
| `selection_sets/` | 选区储存 | 选区 | 想反复用的对象 / 顶点 / 边 / 面选区，每次重选太费劲；多物体编辑也能一起存 |

插件互不依赖，可以单独装。

## 公共约定

- 参数都挂在 **Scene** 上，跟着 `.blend` 走
- 分析结果只存在内存，不写进文件，重开要重新扫
- 所有会改动网格或修改器栈的操作都走 `UNDO`，`Ctrl+Z` 能退
- 都提供面板开关，关掉等于没装

## 测试

每个插件目录下的 `test/` 都能独立跑：

```bash
# 顶点重合排查
blender -b --factory-startup blender/vertex_overlap_inspector/test/test_project.blend \
    --python blender/vertex_overlap_inspector/test/run_tests.py

# 接缝连接
blender -b --factory-startup blender/bone_seam_linker/test/test_project.blend \
    --python blender/bone_seam_linker/test/run_tests.py

# 权重净化器
blender -b --factory-startup blender/weight_sanitizer/test/test_project.blend \
    --python blender/weight_sanitizer/test/run_tests.py

# 选区储存
blender -b --factory-startup --python blender/selection_sets/test_headless.py
```

测试项目都是脚本生成的（`make_test_scene.py`），几何参数和预期值写在文件头注释里，
不是"跑一下看着差不多"。
