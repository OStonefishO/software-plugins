# StyleForge · 风格工坊

47 种程序化风格化材质，一键切换。

## 三个入口

| 入口 | 位置 |
|---|---|
| N 面板 | 3D 视图 `N` → 风格工坊 |
| Shift+A | 3D 视图 / 着色器编辑器 → 风格材质 |
| **Alt+Shift+S** | 弹出风格选择器 |

## 47 种风格

NPR·Toon 4 / NPR·手绘 4 / NPR·印刷 3 / NPR·国风 3 / NPR·漫画 2
材质质感 12 / 形体 3 / 色彩 5 / 特殊渲染 5 / 题材 6

完整清单和节点原理见 `dev-mentor/001-材质风格化工坊/README.md`。

## 自定义组合

选中着色器编辑器里的节点 → 「保存选中节点为组合」→ 换物体 → 「应用」。
支持改名 / 排序 / 覆盖 / 删除 / 导出导入，存在
`%APPDATA%\Blender Foundation\Blender\5.3\config\style_forge_combos.json`。

## 环境

Blender 4.0+，卡通类需要 EEVEE。纯程序化，不带贴图。