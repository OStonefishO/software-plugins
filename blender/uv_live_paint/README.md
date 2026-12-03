# UV Live Paint · UV 实时绘画联动

在 Krita / Photoshop 里画，Blender 里立刻看到。

参考 [blender-krita-link-plugin](https://github.com/heisenshark/blender-krita-link-plugin)（201⭐）的做法，但**不写绘图软件插件、不开端口**——直接监听文件变化，任何画图软件都能用。

## 工作流

```
1. 选中模型 → 「生成绘画底图」
     ↓  导出 <文件>.png（UV 线框，2048×2048）
2. 「用绘图软件打开」→ Krita / PS 自动打开
     ↓
3. 「开始同步」
     ↓
4. 在画图软件里画 → 存盘 → 模型上就变了
```

## 为什么是"存盘触发"

| 方案 | 实时性 | 代价 |
|---|---|---|
| **socket 插件**（Krita 有 Python API） | 笔刷释放即推送 | 要给 Krita 装插件，PS 还得另写 UXP 插件 |
| **文件监听**（本插件） | 存盘即同步 | 零插件，任何软件通用 |

要让文件监听接近实时：

- **Krita**：`设置 > 配置 Krita > 文件处理` → 自动保存间隔 **1 秒**
- **PS**：`Ctrl+S`，或者把面板里「间隔」调到 **0.15 秒**
- **任何软件**：只要它会存盘就行

## 底图是怎么画的

Blender 自带的 `bpy.ops.uv.export_layout` 走 `GPUOffScreen`，headless（`blender -b`）会报：

```
SystemError: GPU functions for drawing requires the gpu module to be initialized
```

所以这里**自己用 numpy 往像素缓冲里画线**：遍历每个面的每条边，把 UV 坐标映射到像素，用 `np.linspace` 插值连线。

好处：
- 任何环境都能跑（headless、CI、无 GPU 服务器）
- 线色/透明度可调
- 不依赖 `io_mesh_uv_layout` 这个内置 addon

底图规格：深灰底 `(0.12, 0.12, 0.14)` + 青色线 `(0.35, 0.85, 0.95)`，默认不透明度 0.25。

## 同步机制

```python
bpy.app.timers.register(sync_tick, first_interval=0.5, persistent=True)

def sync_tick():
    mtime = os.path.getmtime(path)
    if mtime <= last_mtime:      # 没变，跳过
        return interval
    img.reload()                 # 变了，重载
    img.update()
    for ob in selected_meshes:   # 接到所有选中物体的材质
        _bump_material(mat, img)
    return interval
```

三个细节：

1. **`mtime` 比较用 `1e-6` 容差** —— 文件系统时间戳精度问题，直接 `==` 会抖动
2. **`persistent=True`** —— 切场景/撤销后定时器不丢
3. **只重载不重建节点** —— `_bump_material` 会先找已有的 `TEX_IMAGE` 节点复用，不会越点越多节点

## 材质怎么接

`_bump_material()` 做三件事：

```
1. 找材质里已有的 TEX_IMAGE 节点（image 匹配）
2. 没有就建一个，label = "UVLivePaint"
3. 把它的 Color 接到 Principled 的 Base Color
```

如果材质里根本没有 Principled，会自己建一个并接到 Output。

## 实测

```
=== 1. 生成底图 ===
  result: FINISHED | exists: True | size: 34526
  TEX_IMAGE nodes: 1 | image: uv_paint.png

=== 2. 模拟外部改图 ===
  涂色后 mtime: 1796296179.09 | 文件大小: 35232

=== 3. 触发同步 ===
  force_sync: FINISHED | 同步次数: 1

=== 4. 定时器自动检测 ===
  tick 后次数: 2 | last_sync: 19:09:39
  未变化时 tick: 2 -> 2 (无重复同步) ✓

=== 5. 绘图软件路径 ===
  KRITA: D:\软件\krita\Krita (x64)\bin\krita.exe
  PHOTOSHOP: C:\Adobe Apps\...\Photoshop.exe
```

底图长这样：深灰底 + 青色 UV 经纬线，中间的红块是"模拟在外部画了一笔"后同步过来的。

## 安装

```
Edit > Preferences > Add-ons > Install from Disk... 选 uv_live_paint.py
```

`N` → 「UV绘画」标签页。

## 面板

```
1. 绘画文件    [路径选择器]
2. 绘图软件    [Krita / Photoshop / 自定义]
3. 生成底图    分辨率 / 线不透明 → [生成] [用绘图软件打开]
4. 同步        间隔(s) → [开始/停止] [立刻同步一次]
状态           同步中 / 上次同步 / 累计次数
```

## 使用建议

- **底图那一层锁住**，在上面新建图层画，这样 UV 线永远能看到
- 画完想换分辨率，重新生成底图会覆盖，记得先备份画好的
- 多个物体共享一张 UV 图时，改一个就是改全部（材质是共享的）
- PS 里用 `存储为` 而不是 `导出`，导出不会更新原文件

## 已知限制

- **不是逐笔实时**（那是 socket 插件的能力）
- 底图只画 UV 线，不含模型的明暗/AO 参考
- 同步只接 `Base Color`，不处理 Roughness/Metallic 等通道
- 文件路径不要放中文（`os.path.getmtime` 在某些编码下会抽风）

## 文件

```
uv_live_paint/
└─ uv_live_paint.py    单文件插件（约 560 行）
```
