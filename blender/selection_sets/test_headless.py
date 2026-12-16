"""无头功能测试：blender -b --factory-startup --python test_headless.py（针对 v2）"""
import importlib.util
import json
import os
import sys
import traceback

import bpy
import bmesh


HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.join(HERE, "selection_sets.py")
BLEND = os.path.join(HERE, "selection_vault_test.blend")
JSON_PATH = os.path.join(HERE, "test_export.json")

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(detail)) if detail else ""))


def make_cube(name, loc):
    mesh = bpy.data.meshes.new(name + "Mesh")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bm.to_mesh(mesh)
    bm.free()
    ob = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(ob)
    ob.location = loc
    return ob


def set_edit_selection(obj, kind, indices):
    """在编辑模式里把该对象的选择设成给定模式 / 索引。"""
    mode = {"VERT": (True, False, False), "EDGE": (False, True, False), "FACE": (False, False, True)}[kind]
    # 仅当模式不同才切换：在多物体编辑里重复赋值选择模式会触发选择状态重算
    if tuple(bpy.context.tool_settings.mesh_select_mode) != mode:
        bpy.context.tool_settings.mesh_select_mode = mode
    bm = bmesh.from_edit_mesh(obj.data)
    bm.select_mode = {kind}
    for v in bm.verts:
        v.select = False
    for e in bm.edges:
        e.select = False
    for f in bm.faces:
        f.select = False
    coll = {"VERT": bm.verts, "EDGE": bm.edges, "FACE": bm.faces}[kind]
    coll.ensure_lookup_table()
    for i in indices:
        coll[i].select = True
    bm.select_flush(True)
    bmesh.update_edit_mesh(obj.data)
    obj.data.update()


def edit_indices(obj, kind):
    bm = bmesh.from_edit_mesh(obj.data)
    coll = {"VERT": bm.verts, "EDGE": bm.edges, "FACE": bm.faces}[kind]
    coll.ensure_lookup_table()
    return sorted(i for i, el in enumerate(coll) if el.select)


def select_only(objs, active):
    for ob in bpy.context.view_layer.objects:
        try:
            ob.select_set(False)
        except RuntimeError:
            pass
    for ob in objs:
        ob.select_set(True)
    bpy.context.view_layer.objects.active = active


def run():
    spec = importlib.util.spec_from_file_location("selection_sets", PLUGIN)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["selection_sets"] = mod
    spec.loader.exec_module(mod)
    mod.register()
    check("register adds scene property", hasattr(bpy.types.Scene, "selection_sets"))
    keys = sorted(kmi.type for _km, kmi in mod._KEYMAP_ITEMS)
    check("single-key shortcuts F6 F7 F8 registered, no warnings", keys == ["F6", "F7", "F8"] and not mod._SHORTCUT_WARNINGS, (keys, mod._SHORTCUT_WARNINGS))

    scene = bpy.context.scene
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete()

    A = make_cube("SelA", (0, 0, 0))
    B = make_cube("SelB", (2, 0, 0))
    C = make_cube("SelC", (4, 0, 0))
    bpy.context.view_layer.update()
    check("scene empty of selection sets", len(scene.selection_sets) == 0)

    # --- 对象选区（多对象）---
    select_only([A, B], A)
    bpy.ops.selection_sets.save_new()
    item = scene.selection_sets[0]
    check("save object set kind/count", item.kind == "OBJECT" and item.count == 2, f"{item.kind} {item.count}")
    check("auto name", item.name == "选区 1", item.name)
    check("active name saved", item.active_name == "SelA", item.active_name)
    check("object targets saved", [t["object"] for t in mod._item_targets(item)] == ["SelA", "SelB"])
    select_only([C], C)
    res = bpy.ops.selection_sets.apply_item(index=0)
    sel = sorted(o.name for o in bpy.context.selected_objects)
    check("apply object set restores selection", res == {"FINISHED"} and sel == ["SelA", "SelB"], sel)
    check("apply object set restores active", bpy.context.active_object.name == "SelA", bpy.context.active_object.name)

    # --- 顶点选区（单对象）---
    select_only([A], A)
    bpy.ops.object.mode_set(mode="EDIT")
    set_edit_selection(A, "VERT", [0, 1, 2])
    bpy.ops.selection_sets.save_new()
    item = scene.selection_sets[1]
    vtargets = mod._item_targets(item)
    check(
        "save vert set",
        item.kind == "VERT" and item.count == 3 and vtargets[0]["object"] == "SelA" and vtargets[0]["indices"] == [0, 1, 2],
        f"{item.kind} {item.count} {vtargets}",
    )
    set_edit_selection(A, "VERT", [4, 5, 6])
    res = bpy.ops.selection_sets.apply_item(index=1)
    check("apply vert set in edit mode", res == {"FINISHED"} and edit_indices(A, "VERT") == [0, 1, 2], edit_indices(A, "VERT"))

    # 从对象模式调用网格选区 → 自动进编辑模式
    bpy.ops.object.mode_set(mode="OBJECT")
    select_only([C], C)
    res = bpy.ops.selection_sets.apply_item(index=1)
    check(
        "apply mesh set from object mode auto-enters edit",
        res == {"FINISHED"} and bpy.context.mode == "EDIT_MESH" and bpy.context.active_object == A,
        f"{bpy.context.mode} {bpy.context.active_object.name if bpy.context.active_object else None}",
    )
    check("verts restored after auto-enter", edit_indices(A, "VERT") == [0, 1, 2], edit_indices(A, "VERT"))

    # --- 边选区 ---
    set_edit_selection(A, "EDGE", [0, 1, 2, 3])
    bpy.ops.selection_sets.save_new()
    edge_item = scene.selection_sets[-1]
    check("save edge set", edge_item.kind == "EDGE" and edge_item.count == 4, f"{edge_item.kind} {edge_item.count}")
    res = bpy.ops.selection_sets.apply_item(index=len(scene.selection_sets) - 1)
    check("apply edge set", res == {"FINISHED"} and edit_indices(A, "EDGE") == [0, 1, 2, 3], edit_indices(A, "EDGE"))

    # --- 面选区 ---
    set_edit_selection(A, "FACE", [2, 4])
    bpy.ops.selection_sets.save_new()
    face_item = scene.selection_sets[-1]
    check("save face set", face_item.kind == "FACE" and face_item.count == 2, f"{face_item.kind} {face_item.count}")
    res = bpy.ops.selection_sets.apply_item(index=len(scene.selection_sets) - 1)
    check("apply face set", res == {"FINISHED"} and edit_indices(A, "FACE") == [2, 4], edit_indices(A, "FACE"))

    # --- 多物体编辑：保存 / 调出多个对象各自的元素选择 ---
    bpy.ops.object.mode_set(mode="OBJECT")
    # 用对象模式的网格选择标志预设（Blender 进入编辑时按这些标志初始化）
    for ob, ids in ((A, [0, 1]), (B, [0, 1, 2])):
        for p in ob.data.polygons:
            p.select = False
        for i in ids:
            ob.data.polygons[i].select = True
        ob.data.update()
    bpy.context.tool_settings.mesh_select_mode = (False, False, True)
    select_only([A, B], A)
    bpy.ops.object.mode_set(mode="EDIT")
    in_mode = sorted(o.name for o in bpy.context.objects_in_mode)
    check("multi-object edit session active", in_mode == ["SelA", "SelB"], in_mode)
    check("multi-object pre-set selections kept", edit_indices(A, "FACE") == [0, 1] and edit_indices(B, "FACE") == [0, 1, 2], (edit_indices(A, "FACE"), edit_indices(B, "FACE")))
    bpy.ops.selection_sets.save_new()
    multi = scene.selection_sets[-1]
    mtargets = mod._item_targets(multi)
    by_name = {t["object"]: t for t in mtargets}
    check(
        "multi-object mesh set saved",
        multi.kind == "FACE" and multi.count == 5 and set(by_name) == {"SelA", "SelB"}
        and by_name["SelA"]["indices"] == [0, 1] and by_name["SelB"]["indices"] == [0, 1, 2],
        (multi.kind, multi.count, {k: v["indices"] for k, v in by_name.items()}),
    )
    # 换成另一个编辑会话，再调出
    bpy.ops.object.mode_set(mode="OBJECT")
    select_only([C], C)
    bpy.ops.object.mode_set(mode="EDIT")
    set_edit_selection(C, "FACE", [0])
    res = bpy.ops.selection_sets.apply_item(index=len(scene.selection_sets) - 1)
    in_mode = sorted(o.name for o in bpy.context.objects_in_mode)
    check("multi-object set enters multi edit", res == {"FINISHED"} and bpy.context.mode == "EDIT_MESH" and in_mode == ["SelA", "SelB"], (res, in_mode))
    check("multi-object active restored", bpy.context.active_object.name == "SelA", bpy.context.active_object.name)
    check("multi-object face selections restored", edit_indices(A, "FACE") == [0, 1] and edit_indices(B, "FACE") == [0, 1, 2], (edit_indices(A, "FACE"), edit_indices(B, "FACE")))
    check("multi-object select mode restored", tuple(bpy.context.tool_settings.mesh_select_mode) == (False, False, True), tuple(bpy.context.tool_settings.mesh_select_mode))

    # 从编辑模式调用对象选区 → 回到对象模式
    res = bpy.ops.selection_sets.apply_item(index=0)
    check(
        "apply object set from edit mode",
        res == {"FINISHED"} and bpy.context.mode == "OBJECT" and sorted(o.name for o in bpy.context.selected_objects) == ["SelA", "SelB"],
        f"{bpy.context.mode}",
    )

    # --- 重命名 / 槽位 / 覆盖 / 移动 / 删除 ---
    bpy.ops.selection_sets.rename(index=0, new_name="柜子组")
    check("rename", scene.selection_sets[0].name == "柜子组", scene.selection_sets[0].name)
    check("rename persisted into IDProperty json", "柜子组" in scene.get("selection_vault_data", ""))

    n_before = len(scene.selection_sets)
    select_only([C], C)
    bpy.ops.selection_sets.save_slot(slot=5)
    check("save_slot appends when out of range", len(scene.selection_sets) == n_before + 1, len(scene.selection_sets))
    new_idx = len(scene.selection_sets) - 1
    check("save_slot expanded content", scene.selection_sets[new_idx].count == 1 and scene.selection_sets[new_idx].name.startswith("选区"), scene.selection_sets[new_idx].name)
    try:
        bpy.ops.selection_sets.apply_slot(slot=7)
        empty_cancelled = False
    except RuntimeError:
        empty_cancelled = True
    check("apply empty slot cancelled", empty_cancelled)

    select_only([A, C], A)
    res = bpy.ops.selection_sets.overwrite(index=0)
    check("overwrite keeps name and updates count", res == {"FINISHED"} and scene.selection_sets[0].name == "柜子组" and scene.selection_sets[0].count == 2, scene.selection_sets[0].count)

    before = scene.selection_sets[0].name
    scene.selection_sets_index = 0
    bpy.ops.selection_sets.move(direction="DOWN")
    check("move down swaps", scene.selection_sets[1].name == before and scene.selection_sets_index == 1, f"{scene.selection_sets[0].name} / {scene.selection_sets_index}")
    bpy.ops.selection_sets.move(direction="UP")
    check("move up swaps back", scene.selection_sets[0].name == before and scene.selection_sets_index == 0)

    # --- 导出 / 导入 ---
    res = bpy.ops.selection_sets.export_file(filepath=JSON_PATH)
    check("export json", res == {"FINISHED"} and os.path.exists(JSON_PATH), res)
    payload = json.load(open(JSON_PATH, "r", encoding="utf-8"))
    check("export payload v2 count", payload.get("version") == 2 and len(payload["items"]) == len(scene.selection_sets), (payload.get("version"), len(payload["items"])))
    n_exported = len(scene.selection_sets)
    res = bpy.ops.selection_sets.import_file(filepath=JSON_PATH)
    check("import json appends", res == {"FINISHED"} and len(scene.selection_sets) == n_exported * 2, len(scene.selection_sets))
    check("import unique names", len({x.name for x in scene.selection_sets}) == len(scene.selection_sets))
    while len(scene.selection_sets) > n_exported:
        scene.selection_sets.remove(len(scene.selection_sets) - 1)

    # v1 旧格式导入：手工构造一个 v1 json（data 编码）
    v1 = {
        "format": "selection_vault", "version": 1,
        "items": [
            {"name": "旧对象组", "kind": "OBJECT", "active_name": "SelA",
             "data": mod._encode(["SelA", "SelC"]), "count": 2, "total": 2},
            {"name": "旧面组", "kind": "FACE", "object_name": "SelA", "active_name": "",
             "data": mod._encode([0, 1]), "count": 2, "total": 6},
        ],
    }
    v1_path = os.path.join(HERE, "test_export_v1.json")
    with open(v1_path, "w", encoding="utf-8") as fh:
        json.dump(v1, fh, ensure_ascii=False)
    n_before_v1 = len(scene.selection_sets)
    res = bpy.ops.selection_sets.import_file(filepath=v1_path)
    check("import v1 json", res == {"FINISHED"} and len(scene.selection_sets) == n_before_v1 + 2, len(scene.selection_sets))
    v1_mesh = scene.selection_sets[-1]
    check("v1 mesh targets reconstructed", mod._item_targets(v1_mesh)[0]["object"] == "SelA" and mod._item_targets(v1_mesh)[0]["indices"] == [0, 1], mod._item_targets(v1_mesh))
    while len(scene.selection_sets) > n_before_v1:
        scene.selection_sets.remove(len(scene.selection_sets) - 1)
    try:
        os.remove(v1_path)
    except OSError:
        pass

    # --- 删除 / 索引 ---
    n_before = len(scene.selection_sets)
    scene.selection_sets_index = 1
    bpy.ops.selection_sets.remove()
    check("remove item", len(scene.selection_sets) == n_before - 1 and 0 <= scene.selection_sets_index < len(scene.selection_sets), scene.selection_sets_index)

    # --- 旧版 v1 内存数据（直接塞进 collection，无 targets 字段）---
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    legacy_item = scene.selection_sets.add()
    legacy_item.name = "旧数据面"
    legacy_item.kind = "FACE"
    legacy_item.object_name = "SelA"
    legacy_item.data = mod._encode([0, 1])
    legacy_item.total = 6
    legacy_item.count = 2
    legacy_item.targets = ""
    legacy_idx = len(scene.selection_sets) - 1
    scene.selection_sets_index = legacy_idx
    res = bpy.ops.selection_sets.apply_item(index=legacy_idx)
    check("legacy v1 item applies", res == {"FINISHED"} and bpy.context.mode == "EDIT_MESH" and bpy.context.active_object == A and edit_indices(A, "FACE") == [0, 1], (res, bpy.context.mode, edit_indices(A, "FACE") if bpy.context.mode == "EDIT_MESH" else None))
    bpy.ops.object.mode_set(mode="OBJECT")

    # --- 持久化到 .blend ---
    bpy.ops.wm.save_as_mainfile(filepath=BLEND)
    n_saved = len(scene.selection_sets)
    bpy.ops.wm.open_mainfile(filepath=BLEND)
    scene = bpy.context.scene
    check("selection sets persist in .blend", hasattr(scene, "selection_sets") and len(scene.selection_sets) == n_saved, len(scene.selection_sets) if hasattr(scene, "selection_sets") else None)
    if hasattr(scene, "selection_sets") and len(scene.selection_sets) > legacy_idx:
        legacy_after = scene.selection_sets[legacy_idx]
        check("legacy item persisted as targets", mod._item_targets(legacy_after)[0]["object"] == "SelA" and mod._item_targets(legacy_after)[0]["indices"] == [0, 1], mod._item_targets(legacy_after))

    # --- 对象丢失时的降级 ---
    A = bpy.data.objects["SelA"]
    extra = bpy.data.objects.new("SelGone", None)
    scene.collection.objects.link(extra)
    select_only([A, extra], extra)
    bpy.ops.selection_sets.save_new()
    gone_idx = len(scene.selection_sets) - 1
    bpy.data.objects.remove(extra, do_unlink=True)
    res = bpy.ops.selection_sets.apply_item(index=gone_idx)
    check("missing object -> warns/finishes", res == {"FINISHED"} and bpy.context.active_object == A, res)

    # --- 禁用 / 重新启用插件后数据仍在（独立存储）---
    n_keep = len(scene.selection_sets)
    mod.unregister()
    check("unregister removes scene property", not hasattr(bpy.types.Scene, "selection_sets"))
    mod.register()
    scene = bpy.context.scene
    check("data survives re-register", hasattr(scene, "selection_sets") and len(scene.selection_sets) == n_keep, len(scene.selection_sets) if hasattr(scene, "selection_sets") else None)
    mod.unregister()

    for p in (BLEND, JSON_PATH, BLEND + "1"):
        try:
            if os.path.exists(p):
                os.remove(p)
        except OSError:
            pass


try:
    run()
except Exception:
    traceback.print_exc()
    RESULTS.append(("EXCEPTION", False, ""))

failed = [r for r in RESULTS if not r[1]]
print("=== SUMMARY: %d checks, %d failed ===" % (len(RESULTS), len(failed)))
for name, ok, detail in failed:
    print("FAILED:", name, detail)
if failed:
    sys.exit(1)
