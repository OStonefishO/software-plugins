# Software Plugins

自己写的一些软件插件。目前都是 Blender 的。

| 插件 | 一句话 | 版本 | 面板入口 |
|---|---|---|---|
| [顶点重合排查](blender/vertex_overlap_inspector/) | 找出模型里哪些位置叠了一堆顶点 | 1.0.0 | `N` → 顶点重合 |
| [骨骼接缝连接](blender/bone_seam_linker/) | 绑骨后分块身体不散架，随时可关 | 1.0.0 | `N` → 接缝连接 |
| [权重净化器](blender/weight_sanitizer/) | 查权重污染并按距离重刷，杜绝部位被带着飞 | 1.0.0 | `N` → 权重净化 |
| [选区储存](blender/selection_sets/) | 保存多组对象 / 顶点 / 边 / 面选区（支持多物体），F8 轮盘一键调出 | 2.0.1 | `N` → 选区 |

都是单文件 addon，不动你的资产结构，随时能关、能清。

---

## 安装

**方式一：Install from Disk**

`Edit > Preferences > Add-ons > Install from Disk...` 选对应的 `.py`，
勾选面板里出现的那一项。

**方式二：直接丢进 addons 目录**

```
Windows: %APPDATA%\Blender Foundation\Blender\<版本>\scripts\addons\
macOS:   ~/Library/Application Support/Blender/<版本>/scripts/addons/
Linux:   ~/.config/blender/<版本>/scripts/addons/
```

重启 Blender，在 Preferences > Add-ons 里搜名字勾上。

## 环境

- Blender **4.0+**，开发与验证都在 **5.3.0** 上（Python 3.13 / numpy 2.3.4）
- 不依赖任何第三方 Python 包，只用内置的 `numpy` / `mathutils`

## 目录

```
blender/
├─ vertex_overlap_inspector/     顶点重合排查
│  ├─ vertex_overlap_inspector.py
│  ├─ README.md
│  └─ test/                      测试项目 + 28 条断言
├─ bone_seam_linker/             骨骼接缝连接
│  ├─ bone_seam_linker.py
│  ├─ README.md
│  └─ test/                      测试项目 + 21 条断言 + 对比渲染
├─ weight_sanitizer/             权重净化器
│  ├─ weight_sanitizer.py
│  ├─ README.md
│  └─ test/                      测试项目 + 17 条断言 + 对比渲染
└─ selection_sets/               选区储存
   ├─ selection_sets.py
   ├─ README.md
   ├─ test_headless.py           46 条断言
   └─ shots/                     GUI 验证截图
```

## 许可证

MIT，见 [LICENSE](LICENSE)。
