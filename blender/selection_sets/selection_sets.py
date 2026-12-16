# SPDX-License-Identifier: GPL-3.0-or-later
"""
Selection Vault / 选区储存   v2
===============================

保存、管理、一键调出多组“选区”。

* 对象模式：保存所有选中的对象以及活动对象。
* 网格编辑模式：保存**所有正在编辑的网格对象**上，当前选中的
  顶点 / 边 / 面（多物体编辑时每个对象各自的选择都会保存）。
  调出时自动恢复多物体编辑，逐个对象恢复选择。

数据独立存储在场景的自定义属性 `selection_vault_data`（JSON）里，
不依赖插件注册的 UI 属性，因此禁用 / 重载插件不会丢数据，也随 .blend 保存。
旧版（v1）存在 Scene.selection_sets 里的数据会自动迁移。

入口：
  * 3D 视图 > 侧栏 N >「选区」标签
  * 3D 视图 >「选择」菜单 > 选区储存
  * 快捷键（3D 视图区域，单键，注册时若被占用则自动跳过）：
      F8   选区轮盘（含：保存当前 / 调出前 6 组 / 全部列表）
      F7   保存当前选区为新组
      F6   选区下拉菜单
  * F3 搜索「选区」也能找到 保存 / 轮盘 / 列表菜单 等操作。

安装：Edit > Preferences > Add-ons > Install from Disk... 选本文件，
勾选 "3D View: Selection Vault (选区储存)"。
"""

bl_info = {
    "name": "Selection Vault (选区储存)",
    "author": "Xs",
    "version": (2, 0, 1),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar(N) > 选区 | 选择菜单",
    "description": "保存多组对象 / 顶点 / 边 / 面选区（支持多物体），一键调出；重命名、轮盘、下拉菜单、安全快捷键",
    "category": "3D View",
}

import base64
import json
import zlib

import bpy
import bmesh
from bpy.app.handlers import persistent
from bpy.props import (
    CollectionProperty,
    EnumProperty,
    IntProperty,
    StringProperty,
)
from bpy.types import Menu, Operator, Panel, PropertyGroup, UIList


_KIND_LABEL = {"OBJECT": "对象", "VERT": "顶点", "EDGE": "边", "FACE": "面"}
_KIND_ICON = {
    "OBJECT": "OBJECT_DATA",
    "VERT": "VERTEXSEL",
    "EDGE": "EDGESEL",
    "FACE": "FACESEL",
}
_KIND_VALUES = {"OBJECT", "VERT", "EDGE", "FACE"}
_ITEM_FIELDS = (
    "name",
    "kind",
    "targets",
    "active_name",
    "data",
    "object_name",
    "count",
    "total",
)

# 权威数据：[scene.as_pointer()] = 最近一次同步/提交的 JSON 字符串
_DATA_KEY = "selection_vault_data"
_LAST_RAW = {}
_SYNCING = False
_SYNC_TIMER_PENDING = False

_KEYMAP_ITEMS = []
_SHORTCUT_WARNINGS = []

# 单键 F 键：Blender 默认没有绑定 F6/F7/F8，也不会被中文输入法组合键抢走。
_SHORTCUT_DEFS = (
    ("F8", "selection_sets.pie_menu", "选区轮盘"),
    ("F7", "selection_sets.save_new", "保存当前选区"),
    ("F6", "selection_sets.list_menu", "选区列表菜单"),
)


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def _tag_redraw():
    wm = bpy.context.window_manager
    if wm is None:
        return
    for window in wm.windows:
        for area in window.screen.areas:
            area.tag_redraw()


def _encode(value):
    """任意 JSON 值 → 小体积字符串（json → zlib → base64）。"""
    raw = json.dumps(value, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(zlib.compress(raw, 6)).decode("ascii")


def _decode(data):
    """字符串 → 任意 JSON 值；损坏时返回 None。"""
    if not data:
        return None
    try:
        raw = zlib.decompress(base64.b64decode(data.encode("ascii")))
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return None


def _describe(item):
    if item.kind == "OBJECT":
        return f"{item.count} 个对象"
    targets = _item_targets(item)
    n = len(targets)
    return f"{item.count} 个{_KIND_LABEL.get(item.kind, item.kind)}（{n} 个对象）"


def _name_in_use(scene, name, exclude=None):
    return any(x.name == name for x in scene.selection_sets if x is not exclude and x.name)


def _default_name(scene, exclude=None):
    """自动命名：选区 1、选区 2 …"""
    n = 1
    while _name_in_use(scene, f"选区 {n}", exclude):
        n += 1
    return f"选区 {n}"


def _unique_name(scene, base, exclude=None):
    """保留 base（导入时用），重名则追加序号。"""
    base = (base or "").strip() or "选区"
    if not _name_in_use(scene, base, exclude):
        return base
    n = 2
    while _name_in_use(scene, f"{base} {n}", exclude):
        n += 1
    return f"{base} {n}"


def _item_fields(item):
    return {name: getattr(item, name) for name in _ITEM_FIELDS}


def _set_item_fields(item, values):
    for name in _ITEM_FIELDS:
        if name in values:
            setattr(item, name, values[name])


# ---------------------------------------------------------------------------
# 数据格式 v2
#
# 每个 item.targets 是压缩 JSON： [{"object": 名称, "indices": [..], "total": 总数}, ...]
#   * kind == "OBJECT" 时 indices 为空、total 为 0，列表就是所选对象
#   * kind == VERT / EDGE / FACE 时每个对象有自己的元素索引（多物体编辑）
# 同时兼容 v1（targets 为空时回退到 object_name + data + total）
# ---------------------------------------------------------------------------

def _parse_targets_raw(raw):
    if not raw:
        return []
    value = _decode(raw)
    if not isinstance(value, list):
        return []
    out = []
    for src in value:
        if not isinstance(src, dict):
            continue
        name = src.get("object")
        if not isinstance(name, str) or not name:
            continue
        raw_ids = src.get("indices")
        ids = [i for i in raw_ids if isinstance(i, int)] if isinstance(raw_ids, list) else []
        try:
            total = int(src.get("total", 0) or 0)
        except (TypeError, ValueError):
            total = 0
        out.append({"object": name, "indices": ids, "total": total})
    return out


def _item_targets_legacy(item):
    data = getattr(item, "data", "")
    value = _decode(data) if data else None
    kind = item.kind
    if kind == "OBJECT":
        if not isinstance(value, list):
            return []
        return [
            {"object": n, "indices": [], "total": 0}
            for n in value
            if isinstance(n, str) and n
        ]
    if kind in {"VERT", "EDGE", "FACE"}:
        name = getattr(item, "object_name", "")
        if not name or not isinstance(value, list):
            return []
        ids = [i for i in value if isinstance(i, int)]
        try:
            total = int(getattr(item, "total", 0) or 0)
        except (TypeError, ValueError):
            total = 0
        return [{"object": name, "indices": ids, "total": total}]
    return []


def _item_targets(item):
    raw = getattr(item, "targets", "")
    targets = _parse_targets_raw(raw) if raw else []
    if targets:
        return targets
    return _item_targets_legacy(item)


def _normalize_item(item):
    """把 v1 旧字段迁移进 targets，并同步 count/total。"""
    raw = getattr(item, "targets", "")
    targets = _parse_targets_raw(raw) if raw else []
    if not targets:
        targets = _item_targets_legacy(item)
        if not targets:
            return
        item.targets = _encode(targets)
    if item.kind == "OBJECT":
        item.count = len(targets)
        item.total = 0
    else:
        item.count = sum(len(t["indices"]) for t in targets)
        item.total = sum(int(t.get("total", 0) or 0) for t in targets)
    item.data = ""
    item.object_name = ""


def _scene_payload_from_collection(scene):
    items = []
    for item in scene.selection_sets:
        targets = _item_targets(item)
        if not targets:
            continue
        kind = item.kind if item.kind in _KIND_VALUES else "OBJECT"
        if kind == "OBJECT":
            targets = [t for t in targets if t.get("object")]
            count = len(targets)
            total = 0
        else:
            count = sum(len(t["indices"]) for t in targets)
            total = sum(int(t.get("total", 0) or 0) for t in targets)
        items.append(
            {
                "name": item.name,
                "kind": kind,
                "targets": _encode(targets),
                "active": item.active_name,
                "count": count,
                "total": total,
            }
        )
    try:
        index = int(scene.selection_sets_index)
    except Exception:
        index = 0
    return {
        "format": "selection_vault",
        "version": 2,
        "index": max(0, index),
        "items": items,
    }


def _serialize_scene(scene):
    return json.dumps(_scene_payload_from_collection(scene), ensure_ascii=False)


def _parse_scene(raw):
    try:
        value = json.loads(raw)
    except Exception:
        return None
    if not isinstance(value, dict):
        return None
    items = value.get("items", [])
    if not isinstance(items, list):
        items = []
    return value


def _commit_scene(scene):
    """把当前内存列表写入场景自定义属性，不依赖注册属性。"""
    if scene is None or not hasattr(scene, "selection_sets"):
        return
    raw = _serialize_scene(scene)
    try:
        old = scene.get(_DATA_KEY, "")
    except Exception:
        old = None
    if old != raw:
        try:
            scene[_DATA_KEY] = raw
        except Exception:
            return
    _LAST_RAW[scene.as_pointer()] = raw


def _ensure_synced(scene):
    """保证 scene.selection_sets 与场景自定义属性一致。

    在 operator / handler 里调用（不要在 panel.draw 里直接调用）。
    """
    global _SYNCING
    if _SYNCING or scene is None or not hasattr(scene, "selection_sets"):
        return
    ptr = scene.as_pointer()
    raw = scene.get(_DATA_KEY, "")
    if not isinstance(raw, str):
        raw = ""

    if _LAST_RAW.get(ptr) == raw and (raw or len(scene.selection_sets) == 0):
        return

    if not raw:
        # 没有独立存储：若内存里有旧版 collection 数据（旧 .blend），迁移并写入
        if len(scene.selection_sets) > 0:
            _SYNCING = True
            try:
                for item in scene.selection_sets:
                    _normalize_item(item)
            finally:
                _SYNCING = False
            _commit_scene(scene)
        else:
            _LAST_RAW[ptr] = ""
        return

    parsed = _parse_scene(raw)
    if parsed is None:
        # 存储损坏：优先保留当前内存数据，再写回
        if len(scene.selection_sets) > 0:
            _SYNCING = True
            try:
                for item in scene.selection_sets:
                    _normalize_item(item)
            finally:
                _SYNCING = False
            _commit_scene(scene)
        else:
            _LAST_RAW[ptr] = raw
        return

    items_src = parsed.get("items", [])
    if not isinstance(items_src, list):
        items_src = []

    _SYNCING = True
    try:
        while len(scene.selection_sets) > 0:
            scene.selection_sets.remove(len(scene.selection_sets) - 1)
        for src in items_src:
            if not isinstance(src, dict):
                continue
            item = scene.selection_sets.add()
            kind = src.get("kind", "OBJECT")
            if kind not in _KIND_VALUES:
                kind = "OBJECT"
            item.kind = kind
            item.name = str(src.get("name", "选区") or "选区")
            item.targets = str(src.get("targets", "") or "")
            item.active_name = str(src.get("active", src.get("active_name", "")) or "")
            item.data = str(src.get("data", "") or "")
            item.object_name = str(src.get("object_name", "") or "")
            try:
                item.count = int(src.get("count", 0) or 0)
            except (TypeError, ValueError):
                item.count = 0
            try:
                item.total = int(src.get("total", 0) or 0)
            except (TypeError, ValueError):
                item.total = 0
            if not _parse_targets_raw(item.targets):
                legacy = _item_targets_legacy(item)
                if legacy:
                    item.targets = _encode(legacy)
                    if kind == "OBJECT":
                        item.count = len(legacy)
                        item.total = 0
                    else:
                        item.count = sum(len(t["indices"]) for t in legacy)
                        item.total = sum(int(t.get("total", 0) or 0) for t in legacy)
                    item.data = ""
                    item.object_name = ""
        try:
            idx = int(parsed.get("index", 0) or 0)
        except (TypeError, ValueError):
            idx = 0
        n = len(scene.selection_sets)
        scene.selection_sets_index = 0 if n == 0 else max(0, min(idx, n - 1))
        _LAST_RAW[ptr] = raw
    finally:
        _SYNCING = False


def _on_item_name_update(self, context):
    """列表里直接改名字时，立即写回独立存储。"""
    if _SYNCING:
        return
    scene = None
    try:
        scene = context.scene if context else None
    except Exception:
        scene = None
    if scene is None:
        try:
            for sc in bpy.data.scenes:
                if hasattr(sc, "selection_sets") and any(it == self for it in sc.selection_sets):
                    scene = sc
                    break
        except Exception:
            scene = None
    if scene is None:
        return
    try:
        _commit_scene(scene)
    except Exception:
        pass


def _sync_needed(scene):
    try:
        raw = scene.get(_DATA_KEY, "")
        if not isinstance(raw, str):
            raw = ""
        ptr = scene.as_pointer()
        return _LAST_RAW.get(ptr) != raw or (not raw and len(scene.selection_sets) > 0)
    except Exception:
        return False


def _sync_timer():
    global _SYNC_TIMER_PENDING
    _SYNC_TIMER_PENDING = False
    for sc in bpy.data.scenes:
        try:
            if _sync_needed(sc):
                _ensure_synced(sc)
        except Exception as ex:
            print("[Selection Vault] sync error:", ex)
    _tag_redraw()
    return None


def _schedule_sync_if_needed(scene):
    """面板绘制时不能改数据：发现不同步就安排一个 0 秒定时器去同步。"""
    global _SYNC_TIMER_PENDING
    if _SYNC_TIMER_PENDING:
        return
    if _sync_needed(scene):
        _SYNC_TIMER_PENDING = True
        try:
            bpy.app.timers.register(_sync_timer, first_interval=0.0)
        except Exception:
            _SYNC_TIMER_PENDING = False


@persistent
def _on_load_post(*args):
    _LAST_RAW.clear()
    for sc in bpy.data.scenes:
        try:
            _ensure_synced(sc)
        except Exception as ex:
            print("[Selection Vault] load sync error:", ex)


def _initial_sync():
    """插件注册阶段不能访问 bpy.data，推迟到定时器里加载已有数据。"""
    for sc in bpy.data.scenes:
        try:
            _ensure_synced(sc)
        except Exception as ex:
            print("[Selection Vault] initial sync error:", ex)
    _tag_redraw()
    return None


# ---------------------------------------------------------------------------
# 采集 / 恢复选区
# ---------------------------------------------------------------------------

def _capture_selection(context):
    """把当前选区读成 item 字段 dict；不能保存时抛 RuntimeError（中文消息）。"""
    if context.mode == "EDIT_MESH":
        active = context.active_object
        if active is None or active.type != "MESH":
            raise RuntimeError("当前活动的编辑对象不是网格")
        sel_mode = context.tool_settings.mesh_select_mode
        if sel_mode[0]:
            kind = "VERT"
        elif sel_mode[1]:
            kind = "EDGE"
        elif sel_mode[2]:
            kind = "FACE"
        else:
            raise RuntimeError("无法判断当前网格选择模式")
        edit_objs = getattr(context, "objects_in_mode", None)
        if not edit_objs:
            edit_objs = [o for o in context.selected_objects if o is not None and o.type == "MESH"]
        targets = []
        for obj in edit_objs:
            if obj is None or obj.type != "MESH" or obj.data is None:
                continue
            try:
                bm = bmesh.from_edit_mesh(obj.data)
                coll = {"VERT": bm.verts, "EDGE": bm.edges, "FACE": bm.faces}[kind]
                ids = [i for i, el in enumerate(coll) if el.select]
            except Exception:
                continue
            if not ids:
                continue
            targets.append({"object": obj.name, "indices": ids, "total": len(coll)})
        if not targets:
            raise RuntimeError(
                f"没有选中的{_KIND_LABEL[kind]}（或对象不可编辑），先选一些元素再保存"
            )
        active_name = ""
        if active is not None:
            for t in targets:
                if t["object"] == active.name:
                    active_name = active.name
                    break
        if not active_name:
            active_name = targets[0]["object"]
        count = sum(len(t["indices"]) for t in targets)
        total = sum(t["total"] for t in targets)
        return {
            "kind": kind,
            "targets": _encode(targets),
            "active_name": active_name,
            "count": count,
            "total": total,
            "object_name": "",
            "data": "",
        }

    # 非编辑模式：对象选区（可多选）
    objs = [ob for ob in context.selected_objects if ob is not None]
    names = [ob.name for ob in objs]
    if not names:
        raise RuntimeError("没有选中的对象；或请进入网格编辑模式保存顶点/边/面选区")
    active = context.active_object
    active_name = active.name if (active is not None and active.name in names) else names[0]
    targets = [{"object": n, "indices": [], "total": 0} for n in names]
    return {
        "kind": "OBJECT",
        "targets": _encode(targets),
        "active_name": active_name,
        "count": len(names),
        "total": 0,
        "object_name": "",
        "data": "",
    }


def _write_item_from_selection(context, item):
    """先完整采集再一次性写入，失败不会留下半截数据。"""
    fields = _capture_selection(context)
    _set_item_fields(item, fields)


def _deselect_all_objects(context):
    for ob in context.view_layer.objects:
        try:
            ob.select_set(False)
        except RuntimeError:
            pass


def _apply_object_set(context, item):
    targets = _item_targets(item)
    names = [t["object"] for t in targets if t.get("object")]
    if not names:
        raise RuntimeError("选区数据为空或已损坏")
    if context.mode != "OBJECT":
        try:
            bpy.ops.object.mode_set(mode="OBJECT")
        except Exception as ex:
            raise RuntimeError(f"无法退出当前模式：{ex}") from ex
    _deselect_all_objects(context)
    found = 0
    missing = []
    active_obj = None
    for name in names:
        ob = bpy.data.objects.get(name)
        if ob is None or ob.name not in context.view_layer.objects:
            missing.append(name)
            continue
        try:
            ob.select_set(True)
        except RuntimeError:
            missing.append(name)
            continue
        found += 1
        if name == item.active_name:
            active_obj = ob
    if active_obj is None:
        for name in names:
            ob = bpy.data.objects.get(name)
            if ob is not None and ob.name in context.view_layer.objects:
                try:
                    if ob.select_get():
                        active_obj = ob
                        break
                except RuntimeError:
                    pass
    if active_obj is not None:
        context.view_layer.objects.active = active_obj
    if found == 0:
        raise RuntimeError("选区里的对象都不存在、被隐藏或不在当前视图层")
    return found, missing


def _apply_mesh_set(context, item):
    targets = _item_targets(item)
    if not targets:
        raise RuntimeError("选区数据为空或已损坏")
    kind = item.kind
    if kind not in {"VERT", "EDGE", "FACE"}:
        raise RuntimeError("选区类型无效")

    usable = []
    seen = set()
    missing = []
    for t in targets:
        name = t.get("object", "")
        if name in seen:
            continue
        seen.add(name)
        obj = bpy.data.objects.get(name)
        if obj is None or obj.type != "MESH":
            missing.append(name)
            continue
        if obj.name not in context.view_layer.objects:
            missing.append(name)
            continue
        if obj.hide_viewport or obj.hide_select:
            missing.append(name)
            continue
        usable.append((obj, t))
    if not usable:
        raise RuntimeError("选区里的网格对象都不存在、被隐藏或不在当前视图层")

    active_obj = None
    for obj, _t in usable:
        if obj.name == item.active_name:
            active_obj = obj
            break
    if active_obj is None:
        active_obj = usable[0][0]

    # 多物体编辑里直接给非活动对象写 bmesh 选择不可靠（首次进入编辑的
    # 对象可能被重置成全选，实测 Blender 5.3）。改为：先退回对象模式，
    # 在 mesh 数据上写入元素 select 标志，再一起进入多物体编辑 ——
    # Blender 会用这些标志初始化每个对象的选择。进入后再核对一次，
    # 必要时用 select_set 兜底修正。
    if context.mode != "OBJECT":
        try:
            bpy.ops.object.mode_set(mode="OBJECT")
        except Exception as ex:
            raise RuntimeError(f"无法退出当前编辑模式：{ex}") from ex

    mode_tuple = (kind == "VERT", kind == "EDGE", kind == "FACE")
    try:
        context.tool_settings.mesh_select_mode = mode_tuple
    except Exception:
        pass

    total_applied = 0
    total_requested = 0
    changed = []
    failed = []
    ok_data = []
    for obj, t in usable:
        ids = [i for i in t.get("indices", []) if isinstance(i, int)]
        total_requested += len(ids)
        me = obj.data
        try:
            for seq in (me.vertices, me.edges, me.polygons):
                for el in seq:
                    el.select = False
            seq = {"VERT": me.vertices, "EDGE": me.edges, "FACE": me.polygons}[kind]
            total = len(seq)
            applied = 0
            valid_ids = set()
            for index in ids:
                if 0 <= index < total:
                    seq[index].select = True
                    applied += 1
                    valid_ids.add(index)
            me.update()
        except Exception:
            failed.append(obj.name)
            continue
        old_total = int(t.get("total", 0) or 0)
        if old_total and old_total != total:
            changed.append(f"{obj.name}({old_total}→{total})")
        total_applied += applied
        ok_data.append((obj, valid_ids))

    if not ok_data:
        raise RuntimeError("无法写入选区的元素选择（对象不可编辑？）")
    if total_applied == 0:
        raise RuntimeError("选区里的元素索引全部失效（网格拓扑改变？）")

    # 选中全部目标对象，一起进入编辑模式
    _deselect_all_objects(context)
    ok_objs = []
    for obj, _valid in ok_data:
        try:
            obj.select_set(True)
            ok_objs.append(obj)
        except RuntimeError:
            failed.append(obj.name)
    if not ok_objs:
        raise RuntimeError("选区对象无法被选中（隐藏或锁定？）")
    if active_obj not in ok_objs:
        active_obj = ok_objs[0]
    context.view_layer.objects.active = active_obj
    try:
        bpy.ops.object.mode_set(mode="EDIT")
    except Exception as ex:
        raise RuntimeError(f"无法进入多物体编辑模式：{ex}") from ex
    try:
        context.tool_settings.mesh_select_mode = mode_tuple
    except Exception:
        pass

    # 核对进入编辑后的选择；不一致时用 select_set 兜底修正
    in_edit = {o.name for o in getattr(context, "objects_in_mode", []) if o is not None}
    for obj, valid_ids in ok_data:
        if in_edit and obj.name not in in_edit:
            failed.append(obj.name)
            continue
        try:
            bm = bmesh.from_edit_mesh(obj.data)
            coll = {"VERT": bm.verts, "EDGE": bm.edges, "FACE": bm.faces}[kind]
            coll.ensure_lookup_table()
            got = {i for i, el in enumerate(coll) if el.select}
            if got != valid_ids:
                for vert in bm.verts:
                    vert.select = False
                for edge in bm.edges:
                    edge.select = False
                for face in bm.faces:
                    face.select = False
                coll.ensure_lookup_table()
                for index in valid_ids:
                    if 0 <= index < len(coll):
                        coll[index].select_set(True)
                bmesh.update_edit_mesh(obj.data)
                obj.data.update()
        except Exception:
            failed.append(obj.name)

    missing.extend(failed)
    applied_objs = len([o for o in ok_objs if o.name not in failed])
    return {
        "applied": total_applied,
        "requested": total_requested,
        "objects": applied_objs,
        "kind": kind,
        "missing": missing,
        "changed": changed,
    }


def _apply_entry(context, item):
    """调出选区。返回 (ok, message, level)。"""
    try:
        if item.kind == "OBJECT":
            found, missing = _apply_object_set(context, item)
            msg = f"已调出选区「{item.name}」：{found} 个对象"
            if missing:
                preview = "、".join(missing[:3]) + ("…" if len(missing) > 3 else "")
                msg += f"（{len(missing)} 个不存在或不可选：{preview}）"
            return True, msg, ("WARNING" if missing else "INFO")
        info = _apply_mesh_set(context, item)
        msg = (
            f"已调出选区「{item.name}」：{info['applied']}/{info['requested']} 个"
            f"{_KIND_LABEL.get(info['kind'], info['kind'])}，{info['objects']} 个对象"
        )
        level = "INFO"
        if info["missing"]:
            preview = "、".join(info["missing"][:3]) + ("…" if len(info["missing"]) > 3 else "")
            msg += f"；{len(info['missing'])} 个对象不可用：{preview}"
            level = "WARNING"
        if info["changed"]:
            preview = "、".join(info["changed"][:3]) + ("…" if len(info["changed"]) > 3 else "")
            msg += f"；网格拓扑已变：{preview}"
            level = "WARNING"
        if info["applied"] < info["requested"]:
            msg += "；部分索引超出范围已忽略"
            level = "WARNING"
        return True, msg, level
    except RuntimeError as ex:
        return False, str(ex), "ERROR"


# ---------------------------------------------------------------------------
# 数据
# ---------------------------------------------------------------------------

class SS_SelectionSet(PropertyGroup):
    name: StringProperty(
        name="名称",
        default="",
        description="选区组名称，可在列表中直接重命名",
        update=_on_item_name_update,
    )
    kind: EnumProperty(
        name="类型",
        items=(
            ("OBJECT", "对象", "对象选区"),
            ("VERT", "顶点", "网格顶点选区"),
            ("EDGE", "边", "网格边选区"),
            ("FACE", "面", "网格面选区"),
        ),
        default="OBJECT",
    )
    targets: StringProperty(name="目标", default="", options={"HIDDEN"})
    active_name: StringProperty(name="活动对象", default="", options={"HIDDEN"})
    # 以下为 v1 兼容字段
    data: StringProperty(name="旧数据", default="", options={"HIDDEN"})
    object_name: StringProperty(name="旧对象", default="", options={"HIDDEN"})
    count: IntProperty(name="数量", default=0, min=0, options={"HIDDEN"})
    total: IntProperty(name="总数", default=0, min=0, options={"HIDDEN"})


# ---------------------------------------------------------------------------
# 操作符
# ---------------------------------------------------------------------------

class SS_OT_save_new(Operator):
    bl_idname = "selection_sets.save_new"
    bl_label = "保存当前选区"
    bl_description = "把当前选区保存为新组（对象模式存所有选中对象；网格编辑模式存所有正在编辑对象的顶点/边/面）"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        scene = context.scene
        _ensure_synced(scene)
        item = scene.selection_sets.add()
        try:
            _write_item_from_selection(context, item)
        except RuntimeError as ex:
            scene.selection_sets.remove(len(scene.selection_sets) - 1)
            self.report({"ERROR"}, str(ex))
            return {"CANCELLED"}
        item.name = _default_name(scene, exclude=item)
        scene.selection_sets_index = len(scene.selection_sets) - 1
        _commit_scene(scene)
        _tag_redraw()
        self.report({"INFO"}, f"已保存选区「{item.name}」：{_describe(item)}")
        return {"FINISHED"}


class SS_OT_save_slot(Operator):
    bl_idname = "selection_sets.save_slot"
    bl_label = "保存到槽位"
    bl_description = "把当前选区存入槽位：槽位已有内容则覆盖，没有则追加为新的组"
    bl_options = {"REGISTER", "UNDO"}
    slot: IntProperty(name="槽位", default=0, min=0)

    def execute(self, context):
        scene = context.scene
        _ensure_synced(scene)
        index = self.slot
        if index < len(scene.selection_sets):
            item = scene.selection_sets[index]
            try:
                _write_item_from_selection(context, item)
            except RuntimeError as ex:
                self.report({"ERROR"}, str(ex))
                return {"CANCELLED"}
            scene.selection_sets_index = index
            self.report({"INFO"}, f"已覆盖选区「{item.name}」（槽位 {index + 1}）：{_describe(item)}")
        else:
            item = scene.selection_sets.add()
            try:
                _write_item_from_selection(context, item)
            except RuntimeError as ex:
                scene.selection_sets.remove(len(scene.selection_sets) - 1)
                self.report({"ERROR"}, str(ex))
                return {"CANCELLED"}
            item.name = _default_name(scene, exclude=item)
            scene.selection_sets_index = len(scene.selection_sets) - 1
            self.report(
                {"INFO"},
                f"已保存选区「{item.name}」（槽位 {scene.selection_sets_index + 1}）：{_describe(item)}",
            )
        _commit_scene(scene)
        _tag_redraw()
        return {"FINISHED"}


class SS_OT_apply_item(Operator):
    bl_idname = "selection_sets.apply_item"
    bl_label = "调出选区"
    bl_description = "调出这个选区组（自动切换对象模式 / 多物体编辑模式与选择模式）"
    bl_options = {"REGISTER", "UNDO"}
    index: IntProperty(name="索引", default=-1)

    def execute(self, context):
        scene = context.scene
        _ensure_synced(scene)
        index = self.index if self.index >= 0 else scene.selection_sets_index
        if not (0 <= index < len(scene.selection_sets)):
            self.report({"ERROR"}, "没有可调出的选区")
            return {"CANCELLED"}
        scene.selection_sets_index = index
        item = scene.selection_sets[index]
        ok, msg, level = _apply_entry(context, item)
        self.report({level}, msg)
        if ok:
            _commit_scene(scene)
            _tag_redraw()
            return {"FINISHED"}
        return {"CANCELLED"}


class SS_OT_apply_slot(Operator):
    bl_idname = "selection_sets.apply_slot"
    bl_label = "调出槽位选区"
    bl_description = "调出该槽位保存的选区"
    bl_options = {"REGISTER", "UNDO"}
    slot: IntProperty(name="槽位", default=0, min=0)

    def execute(self, context):
        scene = context.scene
        _ensure_synced(scene)
        if not (0 <= self.slot < len(scene.selection_sets)):
            self.report({"ERROR"}, f"槽位 {self.slot + 1} 是空的，先保存一个选区到这里")
            return {"CANCELLED"}
        scene.selection_sets_index = self.slot
        item = scene.selection_sets[self.slot]
        ok, msg, level = _apply_entry(context, item)
        self.report({level}, msg)
        if ok:
            _commit_scene(scene)
            _tag_redraw()
            return {"FINISHED"}
        return {"CANCELLED"}


class SS_OT_overwrite(Operator):
    bl_idname = "selection_sets.overwrite"
    bl_label = "用当前选区覆盖"
    bl_description = "用当前选区覆盖选中的选区组（名称保留）"
    bl_options = {"REGISTER", "UNDO"}
    index: IntProperty(name="索引", default=-1)

    def execute(self, context):
        scene = context.scene
        _ensure_synced(scene)
        index = self.index if self.index >= 0 else scene.selection_sets_index
        if not (0 <= index < len(scene.selection_sets)):
            self.report({"ERROR"}, "没有选中的选区组")
            return {"CANCELLED"}
        item = scene.selection_sets[index]
        try:
            _write_item_from_selection(context, item)
        except RuntimeError as ex:
            self.report({"ERROR"}, str(ex))
            return {"CANCELLED"}
        scene.selection_sets_index = index
        _commit_scene(scene)
        _tag_redraw()
        self.report({"INFO"}, f"已覆盖选区「{item.name}」：{_describe(item)}")
        return {"FINISHED"}


class SS_OT_rename(Operator):
    bl_idname = "selection_sets.rename"
    bl_label = "重命名选区"
    bl_description = "给选中的选区组换一个名字"
    bl_options = {"REGISTER", "UNDO"}
    index: IntProperty(name="索引", default=-1)
    new_name: StringProperty(name="新名称", default="")

    def invoke(self, context, event):
        scene = context.scene
        _ensure_synced(scene)
        index = self.index if self.index >= 0 else scene.selection_sets_index
        if not (0 <= index < len(scene.selection_sets)):
            self.report({"ERROR"}, "没有选中的选区组")
            return {"CANCELLED"}
        self.index = index
        self.new_name = scene.selection_sets[index].name
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        scene = context.scene
        _ensure_synced(scene)
        name = self.new_name.strip()
        if not name:
            self.report({"ERROR"}, "名称不能为空")
            return {"CANCELLED"}
        if not (0 <= self.index < len(scene.selection_sets)):
            return {"CANCELLED"}
        scene.selection_sets[self.index].name = name
        scene.selection_sets_index = self.index
        _commit_scene(scene)
        _tag_redraw()
        self.report({"INFO"}, f"已重命名为「{name}」")
        return {"FINISHED"}


class SS_OT_remove(Operator):
    bl_idname = "selection_sets.remove"
    bl_label = "删除选区"
    bl_description = "删除选中的选区组"
    bl_options = {"REGISTER", "UNDO"}
    index: IntProperty(name="索引", default=-1)

    def execute(self, context):
        scene = context.scene
        _ensure_synced(scene)
        index = self.index if self.index >= 0 else scene.selection_sets_index
        if not (0 <= index < len(scene.selection_sets)):
            return {"CANCELLED"}
        name = scene.selection_sets[index].name
        scene.selection_sets.remove(index)
        if len(scene.selection_sets):
            scene.selection_sets_index = min(index, len(scene.selection_sets) - 1)
        else:
            scene.selection_sets_index = 0
        _commit_scene(scene)
        _tag_redraw()
        self.report({"INFO"}, f"已删除选区「{name}」")
        return {"FINISHED"}


class SS_OT_move(Operator):
    bl_idname = "selection_sets.move"
    bl_label = "移动选区"
    bl_description = "上移 / 下移选中项，改变槽位顺序"
    bl_options = {"REGISTER", "UNDO"}
    direction: EnumProperty(
        name="方向",
        items=(("UP", "上移", ""), ("DOWN", "下移", "")),
        default="UP",
    )

    def execute(self, context):
        scene = context.scene
        _ensure_synced(scene)
        items = scene.selection_sets
        index = scene.selection_sets_index
        target = index - 1 if self.direction == "UP" else index + 1
        if not (0 <= index < len(items) and 0 <= target < len(items)):
            return {"CANCELLED"}
        a = _item_fields(items[index])
        b = _item_fields(items[target])
        _set_item_fields(items[index], b)
        _set_item_fields(items[target], a)
        scene.selection_sets_index = target
        _commit_scene(scene)
        _tag_redraw()
        return {"FINISHED"}


class SS_OT_export_file(Operator):
    bl_idname = "selection_sets.export_file"
    bl_label = "导出选区…"
    bl_description = "把所有选区组导出为 JSON 文件，便于备份或在另一个工程里导入"
    bl_options = {"REGISTER"}
    filepath: StringProperty(subtype="FILE_PATH")
    filter_glob: StringProperty(default="*.json", options={"HIDDEN"})

    def invoke(self, context, event):
        _ensure_synced(context.scene)
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        scene = context.scene
        _ensure_synced(scene)
        payload = _scene_payload_from_collection(scene)
        path = bpy.path.abspath(self.filepath)
        if not path.lower().endswith(".json"):
            path += ".json"
        try:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
        except OSError as ex:
            self.report({"ERROR"}, f"写入失败：{ex}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"已导出 {len(payload['items'])} 组选区 → {path}")
        return {"FINISHED"}


class SS_OT_import_file(Operator):
    bl_idname = "selection_sets.import_file"
    bl_label = "导入选区…"
    bl_description = "从 JSON 文件导入选区组（追加到当前列表，兼容 v1 导出）"
    bl_options = {"REGISTER", "UNDO"}
    filepath: StringProperty(subtype="FILE_PATH")
    filter_glob: StringProperty(default="*.json", options={"HIDDEN"})

    def invoke(self, context, event):
        _ensure_synced(context.scene)
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        scene = context.scene
        _ensure_synced(scene)
        path = bpy.path.abspath(self.filepath)
        if not path:
            return {"CANCELLED"}
        try:
            with open(path, "r", encoding="utf-8") as fh:
                payload = json.load(fh)
            items = payload.get("items", [])
            if not isinstance(items, list):
                raise ValueError("items 不是列表")
        except Exception as ex:
            self.report({"ERROR"}, f"读取失败：{ex}")
            return {"CANCELLED"}

        added = 0
        skipped = 0
        for src in items:
            if not isinstance(src, dict):
                skipped += 1
                continue
            kind = src.get("kind", "OBJECT")
            if kind not in _KIND_VALUES:
                skipped += 1
                continue
            targets = _parse_targets_raw(str(src.get("targets", "") or ""))
            if not targets:
                data = str(src.get("data", "") or "")
                value = _decode(data) if data else None
                if kind == "OBJECT":
                    if isinstance(value, list):
                        targets = [
                            {"object": n, "indices": [], "total": 0}
                            for n in value
                            if isinstance(n, str) and n
                        ]
                else:
                    name = str(src.get("object_name", "") or "")
                    if name and isinstance(value, list):
                        ids = [i for i in value if isinstance(i, int)]
                        try:
                            total = int(src.get("total", 0) or 0)
                        except (TypeError, ValueError):
                            total = 0
                        targets = [{"object": name, "indices": ids, "total": total}]
            if not targets:
                skipped += 1
                continue
            if kind == "OBJECT":
                targets = [t for t in targets if t.get("object")]
                if not targets:
                    skipped += 1
                    continue
                count = len(targets)
                total = 0
            else:
                count = sum(len(t["indices"]) for t in targets)
                total = sum(int(t.get("total", 0) or 0) for t in targets)

            item = scene.selection_sets.add()
            item.kind = kind
            item.targets = _encode(targets)
            item.active_name = str(src.get("active", src.get("active_name", "")) or "")
            item.count = count
            item.total = total
            item.data = ""
            item.object_name = ""
            item.name = _unique_name(scene, str(src.get("name", "选区") or "选区"))
            added += 1
        if added:
            scene.selection_sets_index = len(scene.selection_sets) - 1
            _commit_scene(scene)
            _tag_redraw()
        msg = f"已导入 {added} 组选区"
        if skipped:
            msg += f"，跳过 {skipped} 组无效数据"
        self.report({"INFO" if added else "WARNING"}, msg)
        return {"FINISHED" if added else "CANCELLED"}


class SS_OT_pie_menu(Operator):
    bl_idname = "selection_sets.pie_menu"
    bl_label = "选区轮盘"
    bl_description = "打开选区轮盘：保存当前选区、调出前 6 组、更多列表"
    bl_options = {"REGISTER"}

    def invoke(self, context, event):
        _ensure_synced(context.scene)
        return bpy.ops.wm.call_menu_pie("INVOKE_DEFAULT", name="SELECTION_SETS_MT_pie")

    def execute(self, context):
        _ensure_synced(context.scene)
        return bpy.ops.wm.call_menu_pie("INVOKE_DEFAULT", name="SELECTION_SETS_MT_pie")


class SS_OT_list_menu(Operator):
    bl_idname = "selection_sets.list_menu"
    bl_label = "选区列表菜单"
    bl_description = "打开选区下拉菜单：保存、调出任意一组、导出导入"
    bl_options = {"REGISTER"}

    def invoke(self, context, event):
        _ensure_synced(context.scene)
        return bpy.ops.wm.call_menu("INVOKE_DEFAULT", name="SELECTION_SETS_MT_menu")

    def execute(self, context):
        _ensure_synced(context.scene)
        return bpy.ops.wm.call_menu("INVOKE_DEFAULT", name="SELECTION_SETS_MT_menu")


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

class SS_UL_list(UIList):
    bl_idname = "SS_UL_list"

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.label(text="", icon=_KIND_ICON.get(item.kind, "DOT"))
        row.prop(item, "name", text="", emboss=False)
        row.label(text=str(item.count))
        op = row.operator("selection_sets.apply_item", text="", icon="PLAY", emboss=False)
        op.index = index


class SS_PT_panel(Panel):
    bl_idname = "SS_PT_selection_vault"
    bl_label = "选区储存"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "选区"

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        _schedule_sync_if_needed(scene)
        items = scene.selection_sets

        row = layout.row(align=True)
        row.scale_y = 1.25
        row.operator("selection_sets.save_new", text="保存当前选区", icon="ADD")
        row.operator("selection_sets.pie_menu", text="", icon="PRESET")

        if not items:
            box = layout.box()
            box.label(text="还没有保存的选区", icon="INFO")
            box.label(text="对象模式：选好物体（可多个）")
            box.label(text="编辑模式：选好顶点/边/面（可多物体）")
            box.label(text="再点保存")
        else:
            layout.template_list(
                "SS_UL_list", "", scene, "selection_sets", scene, "selection_sets_index", rows=5
            )
            index = min(max(scene.selection_sets_index, 0), len(items) - 1)
            item = items[index]
            targets = _item_targets(item)
            box = layout.box()
            col = box.column(align=True)
            object_count = len(targets)
            if item.kind == "OBJECT":
                col.label(text=f"对象选区 · {object_count} 个对象", icon=_KIND_ICON["OBJECT"])
            else:
                col.label(
                    text=f"{_KIND_LABEL.get(item.kind, item.kind)}选区 · 共 {item.count} 个 · {object_count} 个对象",
                    icon=_KIND_ICON.get(item.kind, "DOT"),
                )
            names = [t.get("object", "") for t in targets if t.get("object")]
            preview = "、".join(names[:3]) + ("…" if len(names) > 3 else "")
            if preview:
                col.label(text=f"对象：{preview}")
            row = layout.row(align=True)
            op = row.operator("selection_sets.apply_item", text="调出", icon="PLAY")
            op.index = index
            op = row.operator("selection_sets.overwrite", text="覆盖", icon="FILE_REFRESH")
            op.index = index
            op = row.operator("selection_sets.rename", text="", icon="SORTALPHA")
            op.index = index
            op = row.operator("selection_sets.remove", text="", icon="TRASH")
            op.index = index

            row = layout.row(align=True)
            sub = row.row(align=True)
            sub.enabled = index > 0
            op = sub.operator("selection_sets.move", text="", icon="TRIA_UP")
            op.direction = "UP"
            sub = row.row(align=True)
            sub.enabled = index < len(items) - 1
            op = sub.operator("selection_sets.move", text="", icon="TRIA_DOWN")
            op.direction = "DOWN"
            row.operator("selection_sets.export_file", text="导出", icon="EXPORT")
            row.operator("selection_sets.import_file", text="导入", icon="IMPORT")

        layout.separator()
        col = layout.column(align=True)
        col.scale_y = 0.8
        col.label(text="快捷键（3D 视图，单键，不抢输入法）")
        col.label(text="F8 轮盘 · F7 保存 · F6 列表菜单")
        if _SHORTCUT_WARNINGS:
            col.label(text="已跳过占用键：" + "、".join(_SHORTCUT_WARNINGS), icon="ERROR")
        col.label(text="键位可在 Blender 键位设置里按名字改")


class SS_MT_menu(Menu):
    bl_idname = "SELECTION_SETS_MT_menu"
    bl_label = "选区储存"

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        layout.operator("selection_sets.save_new", text="保存当前选区为新组", icon="ADD")
        layout.operator("selection_sets.overwrite", text="用当前选区覆盖选中项", icon="FILE_REFRESH")
        layout.separator()
        if scene.selection_sets:
            for i, item in enumerate(scene.selection_sets):
                op = layout.operator(
                    "selection_sets.apply_slot",
                    text=f"{i + 1}  {item.name}  ·  {item.count}",
                    icon=_KIND_ICON.get(item.kind, "DOT"),
                )
                op.slot = i
        else:
            layout.label(text="还没有保存的选区", icon="INFO")
        layout.separator()
        layout.operator("selection_sets.pie_menu", text="选区轮盘", icon="PRESET")
        layout.operator("selection_sets.export_file", text="导出到 JSON…", icon="EXPORT")
        layout.operator("selection_sets.import_file", text="从 JSON 导入…", icon="IMPORT")


class SS_MT_pie(Menu):
    bl_idname = "SELECTION_SETS_MT_pie"
    bl_label = "选区轮盘"

    def draw(self, context):
        # 必须用 layout.menu_pie()（返回饼布局）；直接往 layout 上塞 operator
        # 会变成普通菜单，项目挤在一起 / 重叠（v2.0 的 bug，v2.0.1 修复）。
        pie = self.layout.menu_pie()
        scene = context.scene
        items = scene.selection_sets
        count = len(items)

        # 方向顺序（Blender 饼菜单）：1 左、2 右、3 下、4 上、5 左上、6 右上、7 左下、8 右下
        pie.operator("selection_sets.save_new", text="保存当前选区", icon="ADD")            # 左
        pie.operator("selection_sets.list_menu", text="全部选区…", icon="COLLAPSEMENU")     # 右
        for i in range(min(count, 6)):
            item = items[i]
            op = pie.operator(
                "selection_sets.apply_slot",
                # 不写槽位号：饼菜单右侧的数字是 Blender 内置的方向快捷键，避免混淆
                text=f"{item.name} ({item.count})",
                icon=_KIND_ICON.get(item.kind, "DOT"),
            )
            op.slot = i


# ---------------------------------------------------------------------------
# 快捷键 / 菜单挂载
# ---------------------------------------------------------------------------

def _menu_draw(self, context):
    self.layout.menu("SELECTION_SETS_MT_menu", text="选区储存", icon="PRESET")


def _keymap_combo_taken(kc, key, ctrl=False, shift=False, alt=False):
    """在用户键位里查找同组合的已有绑定（排除本插件自己的）。"""
    if kc is None:
        return False
    for km in kc.keymaps:
        for kmi in km.keymap_items:
            if not kmi.active or kmi.type != key:
                continue
            if bool(kmi.ctrl) != ctrl or bool(kmi.shift) != shift or bool(kmi.alt) != alt:
                continue
            idname = kmi.idname
            if idname.startswith("selection_sets."):
                continue
            if idname in ("wm.call_menu", "wm.call_menu_pie") and str(
                getattr(kmi.properties, "name", "")
            ).startswith("SELECTION_SETS"):
                continue
            return True
    return False


def _register_keymaps():
    _SHORTCUT_WARNINGS.clear()
    wm = bpy.context.window_manager
    if wm is None or wm.keyconfigs is None:
        return
    kc = wm.keyconfigs.addon
    if kc is None:
        return
    user_kc = wm.keyconfigs.user
    km = kc.keymaps.new(name="3D View", space_type="VIEW_3D")
    for key, idname, label in _SHORTCUT_DEFS:
        if _keymap_combo_taken(user_kc, key):
            _SHORTCUT_WARNINGS.append(key)
            print(f"[Selection Vault] {key} 已被其它键位占用，跳过绑定「{label}」")
            continue
        kmi = km.keymap_items.new(idname, key, "PRESS")
        _KEYMAP_ITEMS.append((km, kmi))


def _unregister_keymaps():
    while _KEYMAP_ITEMS:
        km, kmi = _KEYMAP_ITEMS.pop()
        try:
            km.keymap_items.remove(kmi)
        except Exception:
            pass


_CLASSES = (
    SS_SelectionSet,
    SS_OT_save_new,
    SS_OT_save_slot,
    SS_OT_apply_item,
    SS_OT_apply_slot,
    SS_OT_overwrite,
    SS_OT_rename,
    SS_OT_remove,
    SS_OT_move,
    SS_OT_export_file,
    SS_OT_import_file,
    SS_OT_pie_menu,
    SS_OT_list_menu,
    SS_UL_list,
    SS_PT_panel,
    SS_MT_menu,
    SS_MT_pie,
)


def register():
    global _SYNCING, _SYNC_TIMER_PENDING
    _SYNCING = False
    _SYNC_TIMER_PENDING = False
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.selection_sets = CollectionProperty(type=SS_SelectionSet)
    bpy.types.Scene.selection_sets_index = IntProperty(
        name="当前选区索引", default=0, min=0, options={"HIDDEN"}
    )
    _LAST_RAW.clear()
    try:
        bpy.app.handlers.load_post.append(_on_load_post)
    except Exception:
        pass
    # register() 期间 bpy.data 处于受限状态，首次同步改用定时器
    try:
        bpy.app.timers.register(_initial_sync, first_interval=0.1)
    except Exception as ex:
        print("[Selection Vault] initial sync timer failed:", ex)
    _register_keymaps()
    try:
        bpy.types.VIEW3D_MT_select_object.append(_menu_draw)
        bpy.types.VIEW3D_MT_select_edit_mesh.append(_menu_draw)
    except Exception:
        pass


def unregister():
    try:
        sc = bpy.context.scene
        if sc is not None and hasattr(sc, "selection_sets"):
            _commit_scene(sc)
    except Exception:
        pass
    try:
        bpy.app.handlers.load_post.remove(_on_load_post)
    except Exception:
        pass
    try:
        bpy.types.VIEW3D_MT_select_object.remove(_menu_draw)
        bpy.types.VIEW3D_MT_select_edit_mesh.remove(_menu_draw)
    except Exception:
        pass
    _unregister_keymaps()
    if hasattr(bpy.types.Scene, "selection_sets"):
        del bpy.types.Scene.selection_sets
    if hasattr(bpy.types.Scene, "selection_sets_index"):
        del bpy.types.Scene.selection_sets_index
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
    _LAST_RAW.clear()


if __name__ == "__main__":
    register()
