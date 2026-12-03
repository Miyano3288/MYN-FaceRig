import bpy
import bmesh
import math
import re
import uuid
import json
from contextlib import contextmanager
from bpy_extras.io_utils import ExportHelper, ImportHelper
from bpy.types import PropertyGroup, Operator, Panel, UIList
from bpy.props import (
    StringProperty, EnumProperty, PointerProperty, CollectionProperty,
    IntProperty, FloatProperty, BoolProperty, FloatVectorProperty
)
from mathutils import Vector, Matrix

SLIDER_LEN = 1.0
TRACK_THICK = 0.16
SQUARE_LEN = 2.0
CIRCLE_RADIUS = 0.09
CIRCLE_SEGMENTS = 24
BONE_LEN = 0.05
TRACK_Z = -0.005
PANEL_BG_Z = -0.01
LABEL_W_FACTOR = 0.62

LABEL_H = 0.18
LABEL_GAP = 0.025
ROW_GAP = 0.06
GROUP_HEADER_H = 0.26
GROUP_HEADER_GAP = 0.05
COLUMN_GAP = 0.22
VERTICAL_SLIDER_GAP = 0.12
VERTICAL_MAX_ROW_WIDTH = 3.0
PANEL_PADDING = 0.15
TITLE_H = 0.45
TITLE_BASELINE = -(PANEL_PADDING + 0.25)

PRESET_VERSION = 1
WIDGET_COLLECTION_NAME = "CTFR_Widgets"


# --------------------------------------------------------------------------
# Generic helpers
# --------------------------------------------------------------------------

def get_widgets_collection():
    coll = bpy.data.collections.get(WIDGET_COLLECTION_NAME)
    if coll is None:
        coll = bpy.data.collections.new(WIDGET_COLLECTION_NAME)
        bpy.context.scene.collection.children.link(coll)
        coll.hide_render = True
    return coll


def get_or_create_material(name, color):
    mat = bpy.data.materials.get(name)
    if mat is None:
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        if bsdf:
            bsdf.inputs["Base Color"].default_value = color
            if "Emission Color" in bsdf.inputs:
                bsdf.inputs["Emission Color"].default_value = color
                bsdf.inputs["Emission Strength"].default_value = 0.4
        mat.diffuse_color = color
    return mat


def _track_material():
    return get_or_create_material("CTFR_Mat_Track", (0.25, 0.85, 0.55, 1.0))


def _new_object_from_mesh(mesh_data, name, location, parent, material=None):
    obj = bpy.data.objects.new(name, mesh_data)
    obj.location = location
    get_widgets_collection().objects.link(obj)

    if parent is not None:
        obj.parent = parent

    if material is not None:
        if mesh_data.materials:
            mesh_data.materials[0] = material
        else:
            mesh_data.materials.append(material)

    obj.hide_select = True
    return obj


def _remove_obj(obj):
    """Remove an object and its curve/mesh datablock if nothing else uses it."""
    data = obj.data
    pool = bpy.data.curves if obj.type == 'FONT' else bpy.data.meshes
    bpy.data.objects.remove(obj, do_unlink=True)
    if data and data.users == 0:
        pool.remove(data)


def get_or_create_circle_mesh():
    key = "CTFR_MeshData_Circle"
    mesh = bpy.data.meshes.get(key)

    if mesh is None:
        mesh = bpy.data.meshes.new(key)
        bm = bmesh.new()
        bmesh.ops.create_circle(
            bm, cap_ends=True, radius=1.0, segments=CIRCLE_SEGMENTS
        )
        bm.to_mesh(mesh)
        bm.free()

    return mesh


def get_or_create_rect_outline_mesh(width, height, key):
    key = f"{key}_{width:g}x{height:g}"  # size in key: constants can change safely
    mesh = bpy.data.meshes.get(key)

    if mesh is None:
        mesh = bpy.data.meshes.new(key)
        bm = bmesh.new()
        hw, hh = width / 2.0, height / 2.0
        v1 = bm.verts.new((-hw, -hh, 0.0))
        v2 = bm.verts.new((hw, -hh, 0.0))
        v3 = bm.verts.new((hw, hh, 0.0))
        v4 = bm.verts.new((-hw, hh, 0.0))
        bm.edges.new((v1, v2))
        bm.edges.new((v2, v3))
        bm.edges.new((v3, v4))
        bm.edges.new((v4, v1))
        bm.to_mesh(mesh)
        bm.free()

    return mesh


def create_text_object(text, location, parent, size=0.16, align='LEFT'):
    curve = bpy.data.curves.new(name="CTFR_Label", type='FONT')
    curve.body = text
    curve.size = size
    curve.align_x = align
    curve.align_y = 'TOP'

    obj = bpy.data.objects.new("CTFR_Label_" + text[:40], curve)
    obj.location = location
    get_widgets_collection().objects.link(obj)

    if parent is not None:
        obj.parent = parent

    curve.materials.append(
        get_or_create_material("CTFR_Mat_Label", (0.85, 0.9, 0.9, 1.0))
    )
    obj.hide_select = True
    return obj


def sanitize_name(name):
    return "".join(
        ch for ch in name.strip() if ch not in "\n\t\r"
    ).strip() or "Control"


def _strip_group_prefix(text, group_name):
    if not text or not group_name:
        return text

    group_clean = group_name.strip()
    if not group_clean:
        return text

    pattern = r'^' + re.escape(group_clean) + r'[_\-\s]*'
    stripped = re.sub(pattern, '', text, count=1, flags=re.IGNORECASE).strip()
    return stripped if stripped else text


def _auto_label_from_parts(parts, group_name):
    cleaned = [_strip_group_prefix(p, group_name) for p in parts if p]
    return "_".join(cleaned) if cleaned else ""


def _auto_name(scene, parts, fallback):
    if scene.ctfr_use_custom_name and scene.ctfr_custom_name:
        return scene.ctfr_custom_name
    return "_".join(p for p in parts if p) or fallback


def _resolve_label(scene, group_name, parts, fallback):
    if scene.ctfr_custom_label:
        return scene.ctfr_custom_label
    if scene.ctfr_use_custom_name and scene.ctfr_custom_name:
        return _strip_group_prefix(scene.ctfr_custom_name, group_name)
    return _auto_label_from_parts(parts, group_name) or fallback


def is_facerig(obj):
    return (
        bool(obj)
        and obj.type == 'ARMATURE'
        and obj.get("ctfr_is_facerig", False)
    )


def set_active(obj):
    bpy.context.view_layer.objects.active = obj
    for o in bpy.context.selected_objects:
        o.select_set(False)
    obj.select_set(True)


@contextmanager
def _edit_bones(rig_obj):
    """Enter edit mode on the rig, yield edit_bones, then restore mode + active."""
    prev_active = bpy.context.view_layer.objects.active
    prev_mode = rig_obj.mode
    set_active(rig_obj)
    bpy.ops.object.mode_set(mode='EDIT')
    try:
        yield rig_obj.data.edit_bones
    finally:
        bpy.ops.object.mode_set(mode=prev_mode)
        if prev_active and prev_active != rig_obj:
            set_active(prev_active)


# --------------------------------------------------------------------------
# Rig lookup
# --------------------------------------------------------------------------

def _rig_uid(rig_obj):
    uid = rig_obj.get("ctfr_uid")
    if not uid:
        uid = uuid.uuid4().hex[:12]
        rig_obj["ctfr_uid"] = uid
    return uid


def _target_mesh_for_rig(rig_obj):
    if not is_facerig(rig_obj):
        return None

    stored_name = rig_obj.get("ctfr_target_mesh_name", "")

    if stored_name:
        obj = bpy.data.objects.get(stored_name)
        if obj and obj.type == 'MESH' and obj.data.shape_keys:
            return obj

    for obj in bpy.data.objects:
        if obj.type != 'MESH':
            continue

        shape_keys = obj.data.shape_keys
        if not shape_keys:
            continue

        anim = shape_keys.animation_data
        if not anim or not anim.drivers:
            continue

        for fc in anim.drivers:
            driver = fc.driver
            if not driver:
                continue
            for var in driver.variables:
                for target in var.targets:
                    if target.id == rig_obj:
                        return obj

    return None


def _target_prefix(rig_obj, mesh_obj=None):
    mesh_obj = mesh_obj or _target_mesh_for_rig(rig_obj)
    prefix = rig_obj.get("ctfr_target_prefix", "")

    if not prefix and mesh_obj:
        prefix = sanitize_name(mesh_obj.name)
        rig_obj["ctfr_target_prefix"] = prefix

    return sanitize_name(prefix or rig_obj.name)


def _control_bone_name(rig_obj, mesh_obj, requested_name):
    base = sanitize_name(requested_name)
    candidate = f"{_target_prefix(rig_obj, mesh_obj)}_{base}"

    if candidate not in rig_obj.data.bones:
        return candidate

    i = 2
    while f"{candidate}_{i}" in rig_obj.data.bones:
        i += 1
    return f"{candidate}_{i}"


def _track_name(rig_obj, bone_name):
    return f"CTFR_Track_{_rig_uid(rig_obj)}_{bone_name}"


def _find_track(rig_obj, bone_name):
    obj = bpy.data.objects.get(_track_name(rig_obj, bone_name))
    if obj:
        return obj
    return bpy.data.objects.get(f"CTFR_Track_{bone_name}")


def _title_name(rig_obj):
    return f"CTFR_Panel_Title_{_rig_uid(rig_obj)}"


def _find_or_detect_rig(context):
    rig = context.scene.ctfr_rig_object
    if is_facerig(rig):
        return rig

    active = context.view_layer.objects.active
    if is_facerig(active):
        return active

    for obj in context.selected_objects:
        if is_facerig(obj):
            return obj

    for obj in bpy.data.objects:
        if is_facerig(obj):
            return obj

    return None


def _sync_rig_from_append(rig_obj):
    if not is_facerig(rig_obj):
        return None

    mesh_obj = _target_mesh_for_rig(rig_obj)

    if mesh_obj:
        rig_obj["ctfr_target_mesh_name"] = mesh_obj.name
        if not rig_obj.get("ctfr_target_prefix"):
            rig_obj["ctfr_target_prefix"] = sanitize_name(mesh_obj.name)

    return mesh_obj


def _rig_and_mesh(op, context):
    """Return (rig, mesh) or report an error on the operator and return None."""
    rig_obj = context.scene.ctfr_rig_object

    if not is_facerig(rig_obj):
        op.report(
            {'ERROR'},
            "No face rig selected. Use New Face Rig or Detect / Read Face Rig"
        )
        return None

    mesh_obj = _target_mesh_for_rig(rig_obj)

    if not mesh_obj:
        op.report(
            {'ERROR'},
            "Target mesh is missing or has no shape keys. "
            "Pick a mesh and press Set Target Mesh"
        )
        return None

    return rig_obj, mesh_obj


def _active_group(rig_obj):
    groups = rig_obj.ctfr_groups
    i = rig_obj.ctfr_active_group_index
    if 0 <= i < len(groups):
        return groups[i]
    return groups[0] if groups else None


# --------------------------------------------------------------------------
# Ordering
# --------------------------------------------------------------------------

def _next_order(collection):
    return max((i.order for i in collection), default=-1) + 1


def _renumber(rig_obj):
    """Make order 0..n-1 inside each group (controls) and column (groups)."""
    by_group, by_col = {}, {}
    for c in rig_obj.ctfr_controls:
        by_group.setdefault(c.group, []).append(c)
    for g in rig_obj.ctfr_groups:
        by_col.setdefault(g.column, []).append(g)

    for bucket in (by_group, by_col):
        for items in bucket.values():
            for i, it in enumerate(sorted(items, key=lambda x: x.order)):
                it.order = i


def _move_in_order(item, siblings, direction):
    siblings = sorted(siblings, key=lambda s: s.order)
    pos = next((i for i, s in enumerate(siblings) if s == item), -1)
    other = pos - 1 if direction == 'UP' else pos + 1

    if pos < 0 or not 0 <= other < len(siblings):
        return

    item.order, siblings[other].order = siblings[other].order, item.order


# --------------------------------------------------------------------------
# Controls
# --------------------------------------------------------------------------

def add_shape_key_driver(
    mesh_obj, shape_key_name, rig_obj, bone_name, transform_type, expression
):
    key_blocks = mesh_obj.data.shape_keys

    if key_blocks is None or shape_key_name not in key_blocks.key_blocks:
        return None

    kb = key_blocks.key_blocks[shape_key_name]
    kb.driver_remove("value")
    fcurve = kb.driver_add("value")

    drv = fcurve.driver
    drv.type = 'SCRIPTED'

    for v in list(drv.variables):
        drv.variables.remove(v)

    var = drv.variables.new()
    var.name = "var"
    var.type = 'TRANSFORMS'

    target = var.targets[0]
    target.id = rig_obj
    target.bone_target = bone_name
    target.transform_type = transform_type
    target.transform_space = 'LOCAL_SPACE'

    drv.expression = expression
    fcurve.update()
    return fcurve


def _new_edit_bone(rig_obj, name, head):
    with _edit_bones(rig_obj) as ebs:
        eb = ebs.new(name)
        eb.head = Vector((head[0], head[1], 0.0))
        eb.tail = Vector((head[0], head[1] + BONE_LEN, 0.0))
        eb.roll = 0.0
        return eb.name


def _get_circle_widget_object():
    key = "CTFR_Widget_Circle"
    circle_obj = bpy.data.objects.get(key)

    if circle_obj is None:
        circle = get_or_create_circle_mesh()
        circle_mat = get_or_create_material(
            "CTFR_Mat_Knob", (0.2, 1.0, 0.45, 1.0)
        )

        if not circle.materials:
            circle.materials.append(circle_mat)

        circle_obj = bpy.data.objects.new(key, circle)
        get_widgets_collection().objects.link(circle_obj)
        circle_obj.hide_select = True
        circle_obj.hide_viewport = True
        circle_obj.hide_render = True

    return circle_obj


def _setup_pose_bone_common(rig_obj, bone_name, shape_obj, shape_scale):
    pb = rig_obj.pose.bones[bone_name]

    pb.custom_shape = shape_obj
    pb.use_custom_shape_bone_size = False

    if hasattr(pb, "custom_shape_scale_xyz"):
        pb.custom_shape_scale_xyz = (shape_scale,) * 3
    else:
        pb.custom_shape_scale = shape_scale

    pb.lock_rotation = (True, True, True)
    pb.lock_rotation_w = True
    pb.lock_scale = (True, True, True)
    return pb


def _limit(con, axis, lo, hi):
    setattr(con, f"use_min_{axis}", True)
    setattr(con, f"min_{axis}", lo)
    setattr(con, f"use_max_{axis}", True)
    setattr(con, f"max_{axis}", hi)


def _slider_size(orientation):
    if orientation == 'HORIZONTAL':
        return SLIDER_LEN, TRACK_THICK
    return TRACK_THICK, SLIDER_LEN


def _track_location(control_type, orientation, bidirectional, head):
    """Single source of truth for where a control's track outline sits."""
    x, y = head[0], head[1]

    if control_type == 'SLIDER' and not bidirectional:
        if orientation == 'HORIZONTAL':
            x += SLIDER_LEN / 2.0
        else:
            y += SLIDER_LEN / 2.0

    return Vector((x, y, TRACK_Z))


def create_slider_control(
    rig_obj, mesh_obj, name, orientation, bidirectional,
    shape_key_pos, shape_key_neg, location
):
    bone_name = _new_edit_bone(
        rig_obj, _control_bone_name(rig_obj, mesh_obj, name), location
    )

    pb = _setup_pose_bone_common(
        rig_obj, bone_name, _get_circle_widget_object(), CIRCLE_RADIUS
    )

    con = pb.constraints.new('LIMIT_LOCATION')
    con.owner_space = 'LOCAL'
    con.use_transform_limit = True

    half = SLIDER_LEN / 2.0
    lo, hi = (-half, half) if bidirectional else (0.0, SLIDER_LEN)

    if orientation == 'HORIZONTAL':
        main, locked = 'x', ('y', 'z')
    else:
        main, locked = 'y', ('x', 'z')

    _limit(con, main, lo, hi)
    for ax in locked:
        _limit(con, ax, 0.0, 0.0)

    pb.lock_location = tuple(a in locked for a in ('x', 'y', 'z'))

    track_w, track_h = _slider_size(orientation)
    track_key = (
        f"CTFR_Track_{'H' if orientation == 'HORIZONTAL' else 'V'}_"
        f"{'bi' if bidirectional else 'uni'}"
    )

    _new_object_from_mesh(
        get_or_create_rect_outline_mesh(track_w, track_h, track_key),
        _track_name(rig_obj, bone_name),
        _track_location('SLIDER', orientation, bidirectional, location),
        rig_obj,
        _track_material()
    )

    axis = 'LOC_' + main.upper()

    if bidirectional:
        if shape_key_pos:
            add_shape_key_driver(
                mesh_obj, shape_key_pos, rig_obj, bone_name, axis,
                "max(var, 0.0) * 2.0"
            )
        if shape_key_neg:
            add_shape_key_driver(
                mesh_obj, shape_key_neg, rig_obj, bone_name, axis,
                "max(-var, 0.0) * 2.0"
            )
    elif shape_key_pos:
        add_shape_key_driver(
            mesh_obj, shape_key_pos, rig_obj, bone_name, axis, "var"
        )

    return bone_name


def create_square_control(
    rig_obj, mesh_obj, name, sk_up, sk_down, sk_left, sk_right, location
):
    bone_name = _new_edit_bone(
        rig_obj, _control_bone_name(rig_obj, mesh_obj, name), location
    )

    pb = _setup_pose_bone_common(
        rig_obj, bone_name, _get_circle_widget_object(), CIRCLE_RADIUS
    )

    con = pb.constraints.new('LIMIT_LOCATION')
    con.owner_space = 'LOCAL'
    con.use_transform_limit = True

    half = SQUARE_LEN / 2.0
    _limit(con, 'x', -half, half)
    _limit(con, 'y', -half, half)
    _limit(con, 'z', 0.0, 0.0)

    pb.lock_location = (False, False, True)

    _new_object_from_mesh(
        get_or_create_rect_outline_mesh(
            SQUARE_LEN, SQUARE_LEN, "CTFR_Track_Square"
        ),
        _track_name(rig_obj, bone_name),
        _track_location('SQUARE', 'NA', False, location),
        rig_obj,
        _track_material()
    )

    for sk, axis, expr in (
        (sk_up, 'LOC_Y', "max(var, 0.0)"),
        (sk_down, 'LOC_Y', "max(-var, 0.0)"),
        (sk_right, 'LOC_X', "max(var, 0.0)"),
        (sk_left, 'LOC_X', "max(-var, 0.0)"),
    ):
        if sk:
            add_shape_key_driver(mesh_obj, sk, rig_obj, bone_name, axis, expr)

    return bone_name


# --------------------------------------------------------------------------
# Property groups
# --------------------------------------------------------------------------

class CTFR_ControlItem(PropertyGroup):
    bone_name: StringProperty(name="Bone")
    label: StringProperty(name="Label", description="Text shown above this control. Press Rebuild Panel Layout to apply")

    control_type: EnumProperty(
        name="Type",
        items=[('SLIDER', "Slider", ""), ('SQUARE', "2D Pad", "")],
    )

    orientation: EnumProperty(
        name="Orientation",
        items=[
            ('HORIZONTAL', "Horizontal", ""),
            ('VERTICAL', "Vertical", ""),
            ('NA', "N/A", "")
        ],
        default='NA',
    )

    group: StringProperty(name="Group", description="Group this control belongs to")
    order: IntProperty(default=0)
    width: FloatProperty(default=SLIDER_LEN)
    height: FloatProperty(default=TRACK_THICK)
    bidirectional: BoolProperty(default=False)

    sk_pos: StringProperty(name="Shape Key +")
    sk_neg: StringProperty(name="Shape Key -")
    sk_up: StringProperty(name="Shape Key Up")
    sk_down: StringProperty(name="Shape Key Down")
    sk_left: StringProperty(name="Shape Key Left")
    sk_right: StringProperty(name="Shape Key Right")

    requested_name: StringProperty(name="Requested Name")


class CTFR_GroupItem(PropertyGroup):
    name: StringProperty(name="Group Name")
    column: IntProperty(name="Column", description="Panel column this group sits in", default=0, min=0)
    order: IntProperty(default=0)
    ui_expanded: BoolProperty(name="Expanded", default=True)


def _add_item(
    rig_obj, bone_name, label, control_type, group, requested_name,
    width, height, **fields
):
    order = _next_order(rig_obj.ctfr_controls)
    item = rig_obj.ctfr_controls.add()
    item.bone_name = bone_name
    item.label = label
    item.control_type = control_type
    item.group = group
    item.order = order
    item.requested_name = requested_name
    item.width = width
    item.height = height

    for k, v in fields.items():
        setattr(item, k, v)

    return item


# --------------------------------------------------------------------------
# Layout
# --------------------------------------------------------------------------

def _estimate_label_width(text, size=0.16):
    return max(0.3, len(text) * size * LABEL_W_FACTOR)


def _is_vertical(c):
    return c.control_type == 'SLIDER' and c.orientation == 'VERTICAL'


def _vertical_rows(items):
    """Split vertical sliders into rows. Used for BOTH measuring and placing."""
    rows, row, x = [], [], 0.0

    for c in items:
        w = c.width if not row else VERTICAL_SLIDER_GAP + c.width

        if row and x + w > VERTICAL_MAX_ROW_WIDTH:
            rows.append(row)
            row, x, w = [], 0.0, c.width

        row.append(c)
        x += w

    if row:
        rows.append(row)

    return rows


def _row_width(row):
    return sum(c.width for c in row) + VERTICAL_SLIDER_GAP * (len(row) - 1)


def _apply_bone_moves(rig_obj, moves):
    """moves: {bone_name: (head, control_item)}. One edit-mode session total."""
    if not moves:
        return

    with _edit_bones(rig_obj) as ebs:
        for name, (head, _c) in moves.items():
            eb = ebs.get(name)
            if eb:
                length = eb.tail - eb.head
                eb.head = head
                eb.tail = head + length

    for name, (head, c) in moves.items():
        track = _find_track(rig_obj, name)
        if track:
            track.matrix_parent_inverse = Matrix.Identity(4)
            track.location = _track_location(
                c.control_type, c.orientation, c.bidirectional, head
            )


def _rebuild_background(rig_obj, width, height):
    name = f"CTFR_Panel_BG_{_rig_uid(rig_obj)}"
    old = bpy.data.objects.get(name)

    if old:
        _remove_obj(old)

    mesh = bpy.data.meshes.new(name)
    z = PANEL_BG_Z
    mesh.from_pydata(
        [(0, -height, z), (width, -height, z), (width, 0, z), (0, 0, z)],
        [],
        [(0, 1, 2, 3)]
    )

    obj = _new_object_from_mesh(
        mesh, name, (0.0, 0.0, 0.0), rig_obj,
        get_or_create_material("CTFR_Mat_Panel", (0.05, 0.06, 0.07, 1.0))
    )
    obj.hide_viewport = not rig_obj.ctfr_show_background


def _update_show_background(self, context):
    uid = self.get("ctfr_uid")
    bg = bpy.data.objects.get(f"CTFR_Panel_BG_{uid}") if uid else None
    if bg:
        bg.hide_viewport = not self.ctfr_show_background


def _current_title(rig_obj):
    """Title text; adopts an edit made directly on the viewport text object."""
    old = bpy.data.objects.get(_title_name(rig_obj))

    if old and old.data.body != rig_obj.get("ctfr_title_built", old.data.body):
        rig_obj["ctfr_title"] = old.data.body

    return rig_obj.get("ctfr_title", rig_obj.name)


def _rebuild_title(rig_obj, title, width):
    old = bpy.data.objects.get(_title_name(rig_obj))

    if old:
        _remove_obj(old)

    curve = bpy.data.curves.new("CTFR_Title", type='FONT')
    curve.body = title
    curve.size = 0.34
    curve.align_x = 'CENTER'
    curve.materials.append(
        get_or_create_material("CTFR_Mat_Title", (0.7, 0.75, 0.75, 1.0))
    )

    obj = bpy.data.objects.new(_title_name(rig_obj), curve)
    obj.location = (width / 2.0, TITLE_BASELINE, 0.0)
    get_widgets_collection().objects.link(obj)
    obj.parent = rig_obj

    rig_obj["ctfr_title_built"] = title


def rebuild_layout(rig_obj):
    _renumber(rig_obj)

    groups = sorted(rig_obj.ctfr_groups, key=lambda g: (g.column, g.order))

    for o in [
        o for o in bpy.data.objects
        if o.parent == rig_obj and o.name.startswith("CTFR_Label_")
    ]:
        _remove_obj(o)

    by_group = {}
    for c in rig_obj.ctfr_controls:
        by_group.setdefault(c.group, []).append(c)
    for items in by_group.values():
        items.sort(key=lambda c: c.order)

    columns = {}
    for g in groups:
        columns.setdefault(g.column, []).append(g)

    moves = {}
    col_x = PANEL_PADDING
    bottom = -(PANEL_PADDING + TITLE_H)

    for col_index in sorted(columns):
        col_groups = columns[col_index]
        col_width = 0.4

        for g in col_groups:
            items = by_group.get(g.name, [])
            col_width = max(col_width, _estimate_label_width(g.name, 0.20))

            for row in _vertical_rows([c for c in items if _is_vertical(c)]):
                col_width = max(col_width, _row_width(row))

            for c in items:
                if not _is_vertical(c):
                    col_width = max(
                        col_width, c.width,
                        _estimate_label_width(c.label, 0.15)
                    )

        cur_y = -(PANEL_PADDING + TITLE_H)

        for g in col_groups:
            create_text_object(
                g.name, Vector((col_x, cur_y, 0.0)), rig_obj, size=0.20
            )
            cur_y -= GROUP_HEADER_H + GROUP_HEADER_GAP

            items = by_group.get(g.name, [])
            vertical = [c for c in items if _is_vertical(c)]
            others = [c for c in items if not _is_vertical(c)]

            for row in _vertical_rows(vertical):
                row_x, row_height = col_x, 0.0

                for c in row:
                    create_text_object(
                        c.label, Vector((row_x, cur_y, 0.0)), rig_obj,
                        size=0.15
                    )
                    label_bottom = cur_y - LABEL_H - LABEL_GAP
                    head_y = label_bottom - (
                        c.height / 2.0 if c.bidirectional else c.height
                    )
                    moves[c.bone_name] = (
                        Vector((row_x + c.width / 2.0, head_y, 0.0)), c
                    )
                    row_height = max(
                        row_height, LABEL_H + LABEL_GAP + c.height
                    )
                    row_x += c.width + VERTICAL_SLIDER_GAP

                cur_y -= row_height + ROW_GAP

            for c in others:
                create_text_object(
                    c.label, Vector((col_x, cur_y, 0.0)), rig_obj, size=0.15
                )
                cur_y -= LABEL_H + LABEL_GAP

                centered = c.control_type == 'SQUARE' or c.bidirectional
                head_x = col_x + c.width / 2.0 if centered else col_x
                moves[c.bone_name] = (
                    Vector((head_x, cur_y - c.height / 2.0, 0.0)), c
                )
                cur_y -= c.height + ROW_GAP

            cur_y -= 0.03

        bottom = min(bottom, cur_y)
        col_x += col_width + COLUMN_GAP

    _apply_bone_moves(rig_obj, moves)

    title = _current_title(rig_obj)
    width = max(
        col_x - COLUMN_GAP + PANEL_PADDING,
        _estimate_label_width(title, 0.34) + 2 * PANEL_PADDING
    )

    _rebuild_background(rig_obj, width, -bottom + PANEL_PADDING)
    _rebuild_title(rig_obj, title, width)


# --------------------------------------------------------------------------
# Delete / presets
# --------------------------------------------------------------------------

def _delete_control_by_index(rig_obj, mesh_obj, index):
    item = rig_obj.ctfr_controls[index]
    bone_name = item.bone_name

    keys = mesh_obj.data.shape_keys if mesh_obj else None

    if keys:
        anim = keys.animation_data

        for name in (
            item.sk_pos, item.sk_neg, item.sk_up,
            item.sk_down, item.sk_left, item.sk_right
        ):
            kb = keys.key_blocks.get(name) if name else None
            fc = (
                anim.drivers.find(f'key_blocks["{name}"].value')
                if kb and anim else None
            )

            # only drop the driver if it still belongs to this control's bone
            if fc and any(
                t.id == rig_obj and t.bone_target == bone_name
                for v in fc.driver.variables for t in v.targets
            ):
                kb.driver_remove("value")
                kb.value = 0.0

    track = _find_track(rig_obj, bone_name)
    if track:
        _remove_obj(track)

    with _edit_bones(rig_obj) as ebs:
        eb = ebs.get(bone_name)
        if eb:
            ebs.remove(eb)

    rig_obj.ctfr_controls.remove(index)


def _serialize_rig_preset(rig_obj):
    groups_data = [
        {"name": g.name, "column": g.column, "order": g.order}
        for g in rig_obj.ctfr_groups
    ]

    controls_data = [
        {
            "label": c.label,
            "control_type": c.control_type,
            "orientation": c.orientation,
            "group": c.group,
            "order": c.order,
            "bidirectional": c.bidirectional,
            "requested_name": c.requested_name,
            "sk_pos": c.sk_pos,
            "sk_neg": c.sk_neg,
            "sk_up": c.sk_up,
            "sk_down": c.sk_down,
            "sk_left": c.sk_left,
            "sk_right": c.sk_right,
        }
        for c in rig_obj.ctfr_controls
    ]

    return {
        "ctfr_preset_version": PRESET_VERSION,
        "title": rig_obj.get("ctfr_title", rig_obj.name),
        "groups": groups_data,
        "controls": controls_data,
    }

_SK_FIELDS = ("sk_pos", "sk_neg", "sk_up", "sk_down", "sk_left", "sk_right")
_preset_cache = {}  # shortcut: parsed once per path, stale if the file is edited while the browser is open


def _map_key(name, find, replace):
    return name.replace(find, replace) if name and find else name


def _preset_key_names(data):
    return sorted({
        c.get(f)
        for c in data.get("controls", []) for f in _SK_FIELDS if c.get(f)
    })


def _read_preset(path):
    if path not in _preset_cache:
        try:
            with open(path, 'r', encoding='utf-8') as f:
                _preset_cache[path] = json.load(f)
        except (OSError, ValueError):
            _preset_cache[path] = None
    return _preset_cache[path]

def _apply_rig_preset(
    rig_obj, mesh_obj, data, clear_existing=True, find="", replace=""
):
    if clear_existing:
        for i in reversed(range(len(rig_obj.ctfr_controls))):
            _delete_control_by_index(rig_obj, mesh_obj, i)
        rig_obj.ctfr_groups.clear()

    existing_group_names = {g.name for g in rig_obj.ctfr_groups}

    for g_data in data.get("groups", []):
        name = g_data.get("name", "Group")
        if name in existing_group_names:
            continue
        g = rig_obj.ctfr_groups.add()
        g.name = name
        g.column = g_data.get("column", 0)
        g.order = g_data.get("order", 0)
        existing_group_names.add(name)

    valid_keys = set()
    if mesh_obj and mesh_obj.data.shape_keys:
        valid_keys = set(mesh_obj.data.shape_keys.key_blocks.keys())

    skipped = []

    def keep(name):
        name = _map_key(name, find, replace)
        if name and name not in valid_keys:
            skipped.append(name)
            return ""
        return name

    for c_data in sorted(
        data.get("controls", []), key=lambda c: c.get("order", 0)
    ):
        control_type = c_data.get("control_type", "SLIDER")
        group = c_data.get("group", "")
        requested_name = c_data.get("requested_name") or "Control"
        label = c_data.get("label") or requested_name

        if not any(g.name == group for g in rig_obj.ctfr_groups):
            if len(rig_obj.ctfr_groups) == 0:
                continue
            group = rig_obj.ctfr_groups[0].name

        if control_type == 'SLIDER':
            sk_pos = keep(c_data.get("sk_pos", ""))
            sk_neg = keep(c_data.get("sk_neg", ""))

            if not sk_pos and not sk_neg:
                continue

            orientation = c_data.get("orientation", "HORIZONTAL")
            bidirectional = c_data.get("bidirectional", False)

            bone_name = create_slider_control(
                rig_obj, mesh_obj, requested_name, orientation,
                bidirectional, sk_pos, sk_neg, (0.0, 0.0)
            )

            w, h = _slider_size(orientation)
            _add_item(
                rig_obj, bone_name, label, 'SLIDER', group, requested_name,
                w, h, orientation=orientation, bidirectional=bidirectional,
                sk_pos=sk_pos, sk_neg=sk_neg
            )

        elif control_type == 'SQUARE':
            up = keep(c_data.get("sk_up", ""))
            down = keep(c_data.get("sk_down", ""))
            left = keep(c_data.get("sk_left", ""))
            right = keep(c_data.get("sk_right", ""))

            if not any((up, down, left, right)):
                continue

            bone_name = create_square_control(
                rig_obj, mesh_obj, requested_name,
                up, down, left, right, (0.0, 0.0)
            )

            _add_item(
                rig_obj, bone_name, label, 'SQUARE', group, requested_name,
                SQUARE_LEN, SQUARE_LEN,
                sk_up=up, sk_down=down, sk_left=left, sk_right=right
            )

    rebuild_layout(rig_obj)
    return skipped


# --------------------------------------------------------------------------
# Operators
# --------------------------------------------------------------------------

class CTFR_OT_detect_rig(Operator):
    bl_idname = "ctfr.detect_rig"
    bl_label = "Detect / Read Face Rig"
    bl_description = (
        "Automatically find a CT FaceRig in the current file, "
        "including an appended rig, and recover its target mesh"
    )
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        rig_obj = _find_or_detect_rig(context)

        if not rig_obj:
            self.report({'ERROR'}, "No CT FaceRig armature found")
            return {'CANCELLED'}

        context.scene.ctfr_rig_object = rig_obj
        mesh_obj = _sync_rig_from_append(rig_obj)

        if mesh_obj:
            context.scene.ctfr_target_mesh = mesh_obj
            self.report(
                {'INFO'}, f"Using '{rig_obj.name}' → '{mesh_obj.name}'"
            )
        else:
            self.report(
                {'INFO'},
                f"Using '{rig_obj.name}'. Target mesh not found yet"
            )

        return {'FINISHED'}


class CTFR_OT_new_rig(Operator):
    bl_idname = "ctfr.new_rig"
    bl_label = "New Face Rig"
    bl_description = "Create a new empty face-rig control panel (armature)"
    bl_options = {'REGISTER', 'UNDO'}

    rig_name: StringProperty(name="Name", default="CT_FaceRig")

    rig_location: FloatVectorProperty(
        name="Location", subtype='TRANSLATION', size=3,
        default=(0.0, 0.0, 0.0)
    )

    rig_rotation: FloatVectorProperty(
        name="Rotation", subtype='EULER', size=3,
        default=(math.radians(90.0), 0.0, 0.0)
    )

    rig_scale: FloatProperty(name="Scale", default=0.15, min=0.0001)

    def execute(self, context):
        arm_data = bpy.data.armatures.new(self.rig_name)
        rig_obj = bpy.data.objects.new(self.rig_name, arm_data)
        context.scene.collection.objects.link(rig_obj)

        rig_obj["ctfr_is_facerig"] = True
        rig_obj["ctfr_title"] = self.rig_name
        rig_obj["ctfr_target_mesh_name"] = ""
        rig_obj["ctfr_target_prefix"] = ""
        rig_obj["ctfr_uid"] = uuid.uuid4().hex[:12]

        rig_obj.location = self.rig_location
        rig_obj.rotation_euler = self.rig_rotation
        rig_obj.scale = (self.rig_scale,) * 3

        arm_data.display_type = 'WIRE'
        rig_obj.show_in_front = True

        context.scene.ctfr_rig_object = rig_obj
        rebuild_layout(rig_obj)

        self.report({'INFO'}, f"Created {rig_obj.name}")
        return {'FINISHED'}


class CTFR_OT_set_target_mesh(Operator):
    bl_idname = "ctfr.set_target_mesh"
    bl_label = "Set Target Mesh"
    bl_description = "Assign the mesh whose shape keys will be controlled"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        scene = context.scene
        rig_obj = scene.ctfr_rig_object
        mesh_obj = scene.ctfr_target_mesh

        if not is_facerig(rig_obj):
            self.report({'ERROR'}, "Select/create a face rig first")
            return {'CANCELLED'}

        if not mesh_obj or mesh_obj.type != 'MESH':
            self.report({'ERROR'}, "Pick a mesh object first")
            return {'CANCELLED'}

        rig_obj["ctfr_target_mesh_name"] = mesh_obj.name
        rig_obj["ctfr_target_prefix"] = sanitize_name(mesh_obj.name)
        rig_obj["ctfr_target_mesh_library_name"] = mesh_obj.data.name

        self.report(
            {'INFO'},
            f"Target mesh: {mesh_obj.name} | "
            f"Prefix: {rig_obj['ctfr_target_prefix']}"
        )
        return {'FINISHED'}


class CTFR_OT_add_group(Operator):
    bl_idname = "ctfr.add_group"
    bl_label = "Add Group"
    bl_description = (
        "Create a new named area used to organize controls in the panel"
    )
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        scene = context.scene
        rig_obj = scene.ctfr_rig_object

        if not is_facerig(rig_obj):
            self.report({'ERROR'}, "Select/create a face rig first")
            return {'CANCELLED'}

        name = sanitize_name(scene.ctfr_new_group_name or "Group")

        if any(g.name == name for g in rig_obj.ctfr_groups):
            self.report({'ERROR'}, "A group with that name already exists")
            return {'CANCELLED'}

        order = _next_order(rig_obj.ctfr_groups)
        g = rig_obj.ctfr_groups.add()
        g.name = name
        g.column = scene.ctfr_new_group_column
        g.order = order

        rig_obj.ctfr_active_group_index = len(rig_obj.ctfr_groups) - 1
        rebuild_layout(rig_obj)
        return {'FINISHED'}


class CTFR_OT_rename_group(Operator):
    bl_idname = "ctfr.rename_group"
    bl_label = "Rename Group"
    bl_description = "Rename the active group and keep its controls attached"
    bl_options = {'REGISTER', 'UNDO'}

    new_name: StringProperty(name="New Name")

    def invoke(self, context, event):
        rig_obj = context.scene.ctfr_rig_object

        if not is_facerig(rig_obj) or not _active_group(rig_obj):
            return {'CANCELLED'}

        self.new_name = _active_group(rig_obj).name
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        rig_obj = context.scene.ctfr_rig_object

        if not is_facerig(rig_obj):
            return {'CANCELLED'}

        g = _active_group(rig_obj)
        name = sanitize_name(self.new_name)

        if not g:
            return {'CANCELLED'}

        if name != g.name and any(o.name == name for o in rig_obj.ctfr_groups):
            self.report({'ERROR'}, "A group with that name already exists")
            return {'CANCELLED'}

        for c in rig_obj.ctfr_controls:
            if c.group == g.name:
                c.group = name

        g.name = name
        rebuild_layout(rig_obj)
        return {'FINISHED'}


class CTFR_OT_remove_group(Operator):
    bl_idname = "ctfr.remove_group"
    bl_label = "Remove Group"
    bl_description = "Remove the active group and every control inside it"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        rig_obj = context.scene.ctfr_rig_object

        if not is_facerig(rig_obj):
            return {'CANCELLED'}

        idx = rig_obj.ctfr_active_group_index

        if not 0 <= idx < len(rig_obj.ctfr_groups):
            return {'CANCELLED'}

        group_name = rig_obj.ctfr_groups[idx].name
        mesh_obj = _target_mesh_for_rig(rig_obj)

        for i in reversed(range(len(rig_obj.ctfr_controls))):
            if rig_obj.ctfr_controls[i].group == group_name:
                _delete_control_by_index(rig_obj, mesh_obj, i)

        rig_obj.ctfr_groups.remove(idx)
        rig_obj.ctfr_active_group_index = max(
            0, min(idx, len(rig_obj.ctfr_groups) - 1)
        )

        rebuild_layout(rig_obj)
        return {'FINISHED'}


class CTFR_OT_move_group(Operator):
    bl_idname = "ctfr.move_group"
    bl_label = "Move Group"
    bl_description = "Reorder this group within its column"
    bl_options = {'REGISTER', 'UNDO'}

    index: IntProperty()
    direction: EnumProperty(items=[('UP', "Up", ""), ('DOWN', "Down", "")])

    def execute(self, context):
        rig_obj = context.scene.ctfr_rig_object

        if not is_facerig(rig_obj):
            return {'CANCELLED'}

        groups = rig_obj.ctfr_groups

        if not 0 <= self.index < len(groups):
            return {'CANCELLED'}

        _renumber(rig_obj)
        item = groups[self.index]
        _move_in_order(
            item, [g for g in groups if g.column == item.column],
            self.direction
        )

        rebuild_layout(rig_obj)
        return {'FINISHED'}


class CTFR_OT_shift_group_column(Operator):
    bl_idname = "ctfr.shift_group_column"
    bl_label = "Shift Group Column"
    bl_description = "Move this group to the previous/next column"
    bl_options = {'REGISTER', 'UNDO'}

    index: IntProperty()
    direction: EnumProperty(items=[('LEFT', "Left", ""), ('RIGHT', "Right", "")])

    def execute(self, context):
        rig_obj = context.scene.ctfr_rig_object

        if not is_facerig(rig_obj):
            return {'CANCELLED'}

        groups = rig_obj.ctfr_groups

        if not 0 <= self.index < len(groups):
            return {'CANCELLED'}

        item = groups[self.index]
        item.column = (
            max(0, item.column - 1) if self.direction == 'LEFT'
            else item.column + 1
        )

        rebuild_layout(rig_obj)
        return {'FINISHED'}


class CTFR_OT_remove_control(Operator):
    bl_idname = "ctfr.remove_control"
    bl_label = "Remove Control"
    bl_description = "Delete this control (bone, drivers, track, label)"
    bl_options = {'REGISTER', 'UNDO'}

    index: IntProperty()

    def execute(self, context):
        rig_obj = context.scene.ctfr_rig_object

        if not is_facerig(rig_obj):
            return {'CANCELLED'}

        if not 0 <= self.index < len(rig_obj.ctfr_controls):
            return {'CANCELLED'}

        _delete_control_by_index(
            rig_obj, _target_mesh_for_rig(rig_obj), self.index
        )
        rebuild_layout(rig_obj)
        return {'FINISHED'}


class CTFR_OT_move_control(Operator):
    bl_idname = "ctfr.move_control"
    bl_label = "Move Control"
    bl_description = "Reorder this control within its group"
    bl_options = {'REGISTER', 'UNDO'}

    index: IntProperty()
    direction: EnumProperty(items=[('UP', "Up", ""), ('DOWN', "Down", "")])

    def execute(self, context):
        rig_obj = context.scene.ctfr_rig_object

        if not is_facerig(rig_obj):
            return {'CANCELLED'}

        controls = rig_obj.ctfr_controls

        if not 0 <= self.index < len(controls):
            return {'CANCELLED'}

        _renumber(rig_obj)
        item = controls[self.index]
        _move_in_order(
            item, [c for c in controls if c.group == item.group],
            self.direction
        )

        rebuild_layout(rig_obj)
        return {'FINISHED'}


class CTFR_OT_rebuild_layout(Operator):
    bl_idname = "ctfr.rebuild_layout"
    bl_label = "Rebuild Panel Layout"
    bl_description = (
        "Recompute label / track positions and resize the background panel"
    )
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        rig_obj = context.scene.ctfr_rig_object

        if not is_facerig(rig_obj):
            self.report({'ERROR'}, "Select/create a face rig first")
            return {'CANCELLED'}

        rebuild_layout(rig_obj)
        return {'FINISHED'}


class CTFR_OT_validate_rig(Operator):
    bl_idname = "ctfr.validate_rig"
    bl_label = "Validate Rig"
    bl_description = (
        "Report controls whose shape keys were renamed or deleted on the "
        "target mesh"
    )
    bl_options = {'REGISTER'}

    def execute(self, context):
        found = _rig_and_mesh(self, context)

        if not found:
            return {'CANCELLED'}

        rig_obj, mesh_obj = found
        keys = mesh_obj.data.shape_keys.key_blocks

        missing = sorted({
            n
            for c in rig_obj.ctfr_controls
            for n in (
                c.sk_pos, c.sk_neg, c.sk_up, c.sk_down, c.sk_left, c.sk_right
            )
            if n and n not in keys
        })

        if missing:
            self.report(
                {'WARNING'},
                f"{len(missing)} missing shape key(s): "
                f"{', '.join(missing[:5])}" + ("..." if len(missing) > 5 else "")
            )
        else:
            self.report({'INFO'}, "All shape keys found")

        return {'FINISHED'}

class CTFR_OT_toggle_panel(Operator):
    bl_idname = "ctfr.toggle_panel"
    bl_label = "Show / Hide Panel"
    bl_description = (
        "Hide or show the rig with all its controls, labels, tracks and "
        "background in the viewport"
    )
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        rig_obj = context.scene.ctfr_rig_object

        if not is_facerig(rig_obj):
            self.report(
                {'ERROR'},
                "No face rig selected. Use New Face Rig or Detect / Read Face Rig"
            )
            return {'CANCELLED'}

        try:
            hide = not rig_obj.hide_get()
        except RuntimeError:
            self.report({'ERROR'}, "Rig is not in the current view layer")
            return {'CANCELLED'}

        for o in [rig_obj] + [o for o in bpy.data.objects if o.parent == rig_obj]:
            try:
                o.hide_set(hide)
            except RuntimeError:
                pass  # object not in this view layer

        return {'FINISHED'}

class CTFR_OT_export_preset(Operator, ExportHelper):
    bl_idname = "ctfr.export_preset"
    bl_label = "Export Preset"
    bl_description = (
        "Save this rig's groups and controls (shape key assignments, "
        "layout, labels) to a JSON file for reuse on another rig/mesh"
    )
    bl_options = {'REGISTER'}

    filename_ext = ".json"
    filter_glob: StringProperty(default="*.json", options={'HIDDEN'})

    def execute(self, context):
        rig_obj = context.scene.ctfr_rig_object

        if not is_facerig(rig_obj):
            self.report({'ERROR'}, "Select/create a face rig first")
            return {'CANCELLED'}

        if not rig_obj.ctfr_controls:
            self.report({'ERROR'}, "This rig has no controls to export")
            return {'CANCELLED'}

        try:
            with open(self.filepath, 'w', encoding='utf-8') as f:
                json.dump(_serialize_rig_preset(rig_obj), f, indent=2)
        except OSError as e:
            self.report({'ERROR'}, f"Could not write file: {e}")
            return {'CANCELLED'}

        self.report(
            {'INFO'},
            f"Exported {len(rig_obj.ctfr_controls)} control(s) to "
            f"{self.filepath}"
        )
        return {'FINISHED'}


class CTFR_OT_import_preset(Operator, ImportHelper):
    bl_idname = "ctfr.import_preset"
    bl_label = "Import Preset"
    bl_description = (
        "Load a previously exported JSON preset and recreate its groups "
        "and controls on the current rig, matched against the current "
        "target mesh's shape keys"
    )
    bl_options = {'REGISTER', 'UNDO'}

    filename_ext = ".json"
    filter_glob: StringProperty(default="*.json", options={'HIDDEN'})

    clear_existing: BoolProperty(
        name="Replace Existing Controls",
        description=(
            "Delete this rig's current groups/controls before importing. "
            "If off, imported groups/controls are added alongside what's "
            "already there"
        ),
        default=True
    )
    find: StringProperty(
        name="Find",
        description=(
            "Text to replace in preset shape key names before matching "
            "(e.g. an old mesh prefix)"
        ),
    )
    replace: StringProperty(
        name="Replace With",
        description="Replacement for the text above (can be empty)",
    )

    def invoke(self, context, event):
        _preset_cache.clear()
        return super().invoke(context, event)

    def _missing_keys(self, context):
        rig_obj = context.scene.ctfr_rig_object
        data = _read_preset(self.filepath)
        mesh_obj = _target_mesh_for_rig(rig_obj) if is_facerig(rig_obj) else None

        if not isinstance(data, dict) or not mesh_obj:
            return []

        keys = mesh_obj.data.shape_keys.key_blocks
        try:
            names = _preset_key_names(data)
        except (AttributeError, TypeError):
            return []

        return [
            n for n in (_map_key(n, self.find, self.replace) for n in names)
            if n not in keys
        ]

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "clear_existing")
        layout.prop(self, "find")
        layout.prop(self, "replace")

        missing = self._missing_keys(context)
        if missing:
            box = layout.box()
            box.label(
                text=f"{len(missing)} shape key(s) not on target mesh:",
                icon='ERROR'
            )
            for n in missing[:8]:
                box.label(text=n)
            if len(missing) > 8:
                box.label(text="...")

    def execute(self, context):
        found = _rig_and_mesh(self, context)

        if not found:
            return {'CANCELLED'}

        rig_obj, mesh_obj = found

        try:
            with open(self.filepath, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            self.report({'ERROR'}, f"Could not read preset file: {e}")
            return {'CANCELLED'}

        _preset_cache.clear()

        if not isinstance(data, dict) or "controls" not in data:
            self.report(
                {'ERROR'}, "This file doesn't look like a CT FaceRig preset"
            )
            return {'CANCELLED'}

        if data.get("ctfr_preset_version", 1) > PRESET_VERSION:
            self.report(
                {'ERROR'},
                "Preset was made by a newer version of this addon"
            )
            return {'CANCELLED'}

        skipped = _apply_rig_preset(
            rig_obj, mesh_obj, data, clear_existing=self.clear_existing,
            find=self.find, replace=self.replace
        )

        msg = f"Imported preset: {len(rig_obj.ctfr_controls)} control(s) on rig"

        if skipped:
            unique = sorted(set(skipped))
            msg += (
                f". {len(unique)} shape key(s) not found on target mesh "
                f"and were skipped: {', '.join(unique[:5])}"
                + ("..." if len(unique) > 5 else "")
            )

        self.report({'INFO'}, msg)
        return {'FINISHED'}


class CTFR_OT_add_slider(Operator):
    bl_idname = "ctfr.add_slider"
    bl_label = "Add Slider Control"
    bl_description = "Create a 0..1 or -1..1 slider bound to one or two shape keys"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        found = _rig_and_mesh(self, context)

        if not found:
            return {'CANCELLED'}

        rig_obj, mesh_obj = found
        scene = context.scene
        group = _active_group(rig_obj)

        if not group:
            self.report({'ERROR'}, "No group yet. Add one in the Groups section first")
            return {'CANCELLED'}

        bidirectional = scene.ctfr_slider_type == 'BI'
        sk_pos = scene.ctfr_shape_key_pos
        sk_neg = scene.ctfr_shape_key_neg if bidirectional else ""

        if not (sk_pos or sk_neg):
            self.report({'ERROR'}, "Pick at least one shape key")
            return {'CANCELLED'}

        parts = (sk_pos, sk_neg)
        name = _auto_name(scene, parts, "Slider")
        label = _resolve_label(scene, group.name, parts, "Slider")
        orientation = scene.ctfr_orientation

        bone_name = create_slider_control(
            rig_obj, mesh_obj, name, orientation, bidirectional,
            sk_pos, sk_neg, (0.0, 0.0)
        )

        w, h = _slider_size(orientation)
        _add_item(
            rig_obj, bone_name, label, 'SLIDER', group.name, name, w, h,
            orientation=orientation, bidirectional=bidirectional,
            sk_pos=sk_pos, sk_neg=sk_neg
        )

        rebuild_layout(rig_obj)
        self.report({'INFO'}, f"Added slider '{bone_name}'")
        return {'FINISHED'}


class CTFR_OT_add_square(Operator):
    bl_idname = "ctfr.add_square"
    bl_label = "Add 2D Pad Control"
    bl_description = "Create a square pad bound to up/down/left/right shape keys"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        found = _rig_and_mesh(self, context)

        if not found:
            return {'CANCELLED'}

        rig_obj, mesh_obj = found
        scene = context.scene
        group = _active_group(rig_obj)

        if not group:
            self.report({'ERROR'}, "Create a group first")
            return {'CANCELLED'}

        up = scene.ctfr_shape_key_up
        down = scene.ctfr_shape_key_down
        left = scene.ctfr_shape_key_left
        right = scene.ctfr_shape_key_right

        if not any((up, down, left, right)):
            self.report({'ERROR'}, "Pick at least one shape key")
            return {'CANCELLED'}

        parts = (up, down, left, right)
        name = _auto_name(scene, parts, "Pad")
        label = _resolve_label(scene, group.name, parts, "Pad")

        bone_name = create_square_control(
            rig_obj, mesh_obj, name, up, down, left, right, (0.0, 0.0)
        )

        _add_item(
            rig_obj, bone_name, label, 'SQUARE', group.name, name,
            SQUARE_LEN, SQUARE_LEN,
            sk_up=up, sk_down=down, sk_left=left, sk_right=right
        )

        rebuild_layout(rig_obj)
        self.report({'INFO'}, f"Added 2D pad '{bone_name}'")
        return {'FINISHED'}


# --------------------------------------------------------------------------
# UI
# --------------------------------------------------------------------------

UI_SECTIONS = (
    "transform", "target", "groups", "slider", "pad", "controls", "preset"
)


def _section(layout, scene, key, text):
    """Collapsible box. Returns the box when open, None when collapsed."""
    prop = f"ctfr_ui_{key}"
    is_open = getattr(scene, prop)
    box = layout.box()
    box.prop(
        scene, prop, text=text, emboss=False,
        icon='TRIA_DOWN' if is_open else 'TRIA_RIGHT'
    )
    return box if is_open else None

class CTFR_UL_groups(UIList):
    def draw_item(
        self, context, layout, data, item, icon, active_data,
        active_propname, index
    ):
        row = layout.row(align=True)
        row.label(text=item.name, icon='OUTLINER_COLLECTION')
        row.label(text=f"Col {item.column}")


class CTFR_PT_main(Panel):
    bl_idname = "CTFR_PT_main"
    bl_label = "CT FaceRig"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "FaceRig"

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        rig_obj = _find_or_detect_rig(context)

        box = layout.box()
        box.label(text="Rig", icon='ARMATURE_DATA')
        box.prop(scene, "ctfr_rig_object", text="Rig")

        row = box.row()
        row.operator("ctfr.new_rig", icon='ADD')
        row.operator("ctfr.detect_rig", icon='VIEWZOOM')

        if not is_facerig(rig_obj):
            layout.label(
                text="Create or select a face rig above.", icon='INFO'
            )
            return

        detected_mesh = _target_mesh_for_rig(rig_obj)
        cur = (
            detected_mesh.name if detected_mesh
            else rig_obj.get("ctfr_target_mesh_name", "")
        )
        mesh_obj = detected_mesh or bpy.data.objects.get(cur)
        has_mesh = bool(
            mesh_obj and mesh_obj.type == 'MESH' and mesh_obj.data.shape_keys
        )

        box = _section(layout, scene, "transform", "Transform")
        if box:
            if "ctfr_title" in rig_obj:
                box.prop(rig_obj, '["ctfr_title"]', text="Title")
            box.prop(rig_obj, "location")
            box.prop(rig_obj, "rotation_euler", text="Rotation")
            box.prop(rig_obj, "scale")
            box.prop(rig_obj, "ctfr_show_background")
            box.operator("ctfr.toggle_panel", icon='HIDE_OFF')

        box = _section(layout, scene, "target", "Target Mesh")
        if box:
            box.prop(scene, "ctfr_target_mesh", text="Mesh")
            box.operator("ctfr.set_target_mesh", icon='CHECKMARK')
            box.label(text=f"Current: {cur or '(none)'}")
            if not has_mesh:
                box.label(
                    text="Target mesh with shape keys not found.", icon='ERROR'
                )

        box = _section(layout, scene, "groups", "Groups")
        if box:
            box.template_list(
                "CTFR_UL_groups", "", rig_obj, "ctfr_groups",
                rig_obj, "ctfr_active_group_index", rows=3
            )

            row = box.row(align=True)
            row.prop(scene, "ctfr_new_group_name", text="")
            row.prop(scene, "ctfr_new_group_column", text="Col")

            box.operator("ctfr.add_group", icon='ADD')
            box.operator("ctfr.rename_group", icon='GREASEPENCIL')
            box.operator("ctfr.remove_group", icon='REMOVE')

        box = _section(layout, scene, "slider", "Add Slider")
        if box:
            box.prop(scene, "ctfr_slider_type", expand=True)
            box.prop(scene, "ctfr_orientation", expand=True)

            if has_mesh:
                bi = scene.ctfr_slider_type == 'BI'
                box.prop_search(
                    scene, "ctfr_shape_key_pos", mesh_obj.data.shape_keys,
                    "key_blocks", text="Shape Key +" if bi else "Shape Key"
                )
                if bi:
                    box.prop_search(
                        scene, "ctfr_shape_key_neg", mesh_obj.data.shape_keys,
                        "key_blocks", text="Shape Key -"
                    )
            else:
                box.label(
                    text="Set a target mesh with shape keys first",
                    icon='ERROR'
                )

            box.prop(scene, "ctfr_use_custom_name")
            if scene.ctfr_use_custom_name:
                box.prop(scene, "ctfr_custom_name", text="Bone Name")

            box.prop(scene, "ctfr_custom_label", text="Label (optional)")

            row = box.row()
            row.enabled = has_mesh
            row.operator("ctfr.add_slider", icon='ADD')

        box = _section(layout, scene, "pad", "Add 2D Pad")
        if box:
            if has_mesh:
                for prop, text in (
                    ("ctfr_shape_key_up", "Up"),
                    ("ctfr_shape_key_down", "Down"),
                    ("ctfr_shape_key_left", "Left"),
                    ("ctfr_shape_key_right", "Right"),
                ):
                    box.prop_search(
                        scene, prop, mesh_obj.data.shape_keys, "key_blocks",
                        text=text
                    )
            else:
                box.label(
                    text="Set a target mesh with shape keys first",
                    icon='ERROR'
                )

            row = box.row()
            row.enabled = has_mesh
            row.operator("ctfr.add_square", icon='ADD')

        box = _section(layout, scene, "controls", "Controls")
        if box:
            groups_sorted = sorted(
                rig_obj.ctfr_groups, key=lambda g: (g.column, g.order)
            )

            if not groups_sorted:
                box.label(
                    text="Create a group above to start adding controls.",
                    icon='INFO'
                )
            else:
                by_group = {}
                for c in rig_obj.ctfr_controls:
                    by_group.setdefault(c.group, []).append(c)

                for g in groups_sorted:
                    g_index = next(
                        (i for i, gg in enumerate(rig_obj.ctfr_groups)
                         if gg == g),
                        -1
                    )

                    gbox = box.box()
                    header = gbox.row(align=True)
                    header.prop(
                        g, "ui_expanded", text="",
                        icon='TRIA_DOWN' if g.ui_expanded else 'TRIA_RIGHT',
                        emboss=False
                    )
                    header.label(
                        text=f"{g.name}  (Col {g.column})",
                        icon='OUTLINER_COLLECTION'
                    )

                    nav = header.row(align=True)
                    for idname, icon, direction in (
                        ("ctfr.move_group", 'TRIA_UP', 'UP'),
                        ("ctfr.move_group", 'TRIA_DOWN', 'DOWN'),
                        ("ctfr.shift_group_column", 'TRIA_LEFT', 'LEFT'),
                        ("ctfr.shift_group_column", 'TRIA_RIGHT', 'RIGHT'),
                    ):
                        op = nav.operator(idname, text="", icon=icon)
                        op.index = g_index
                        op.direction = direction

                    if not g.ui_expanded:
                        continue

                    items = sorted(
                        by_group.get(g.name, []), key=lambda c: c.order
                    )

                    if not items:
                        gbox.label(
                            text="(no controls in this group)", icon='DOT'
                        )
                        continue

                    for c in items:
                        c_index = next(
                            (i for i, cc in enumerate(rig_obj.ctfr_controls)
                             if cc == c),
                            -1
                        )

                        row = gbox.row(align=True)
                        row.prop(
                            c, "label", text="",
                            icon='IPO_LINEAR' if c.control_type == 'SLIDER'
                            else 'MESH_PLANE'
                        )
                        row.prop_search(
                            c, "group", rig_obj, "ctfr_groups", text=""
                        )

                        for idname, icon, direction in (
                            ("ctfr.move_control", 'TRIA_UP', 'UP'),
                            ("ctfr.move_control", 'TRIA_DOWN', 'DOWN'),
                            ("ctfr.remove_control", 'X', None),
                        ):
                            op = row.operator(idname, text="", icon=icon)
                            op.index = c_index
                            if direction:
                                op.direction = direction

            box.operator("ctfr.rebuild_layout", icon='FILE_REFRESH')
            box.operator("ctfr.validate_rig", icon='CHECKMARK')

        box = _section(layout, scene, "preset", "Preset")
        if box:
            row = box.row(align=True)
            row.operator("ctfr.export_preset", icon='EXPORT')
            row.operator("ctfr.import_preset", icon='IMPORT')

classes = (
    CTFR_ControlItem,
    CTFR_GroupItem,
    CTFR_OT_detect_rig,
    CTFR_OT_new_rig,
    CTFR_OT_set_target_mesh,
    CTFR_OT_add_group,
    CTFR_OT_rename_group,
    CTFR_OT_remove_group,
    CTFR_OT_move_group,
    CTFR_OT_shift_group_column,
    CTFR_OT_remove_control,
    CTFR_OT_move_control,
    CTFR_OT_rebuild_layout,
    CTFR_OT_validate_rig,
    CTFR_OT_toggle_panel,
    CTFR_OT_add_slider,
    CTFR_OT_add_square,
    CTFR_OT_export_preset,
    CTFR_OT_import_preset,
    CTFR_UL_groups,
    CTFR_PT_main,
)


def _rig_poll(self, obj):
    return obj.type == 'ARMATURE' and obj.get("ctfr_is_facerig", False)


def _mesh_poll(self, obj):
    return obj.type == 'MESH'


def register():
    for cls in classes:
        bpy.utils.register_class(cls)

    bpy.types.Object.ctfr_controls = CollectionProperty(type=CTFR_ControlItem)
    bpy.types.Object.ctfr_groups = CollectionProperty(type=CTFR_GroupItem)
    bpy.types.Object.ctfr_active_group_index = IntProperty(default=0)
    bpy.types.Object.ctfr_show_background = BoolProperty(
        name="Show Panel Background",
        description="Show or hide the dark panel behind the controls",
        default=True, update=_update_show_background
    )

    bpy.types.Scene.ctfr_rig_object = PointerProperty(
        type=bpy.types.Object, poll=_rig_poll, name="Face Rig",
        description="The face rig (control panel) being edited"
    )
    bpy.types.Scene.ctfr_target_mesh = PointerProperty(
        type=bpy.types.Object, poll=_mesh_poll, name="Target Mesh",
        description="Mesh whose shape keys the controls drive"
    )
    bpy.types.Scene.ctfr_new_group_name = StringProperty(
        name="New Group", default="Group",
        description="Name for the next group to add"
    )
    bpy.types.Scene.ctfr_new_group_column = IntProperty(
        name="Column", default=0, min=0,
        description="Panel column for the next group to add"
    )
    bpy.types.Scene.ctfr_slider_type = EnumProperty(
        name="Range",
        items=[
            ('UNI', "One Side Shape Key", "Slider goes 0 to 1 on one shape key"),
            ('BI', "Two Side Shape Keys", "Slider goes -1 to 1 across two shape keys")
        ],
        default='UNI'
    )
    bpy.types.Scene.ctfr_orientation = EnumProperty(
        name="Orientation",
        items=[
            ('HORIZONTAL', "Horizontal", ""),
            ('VERTICAL', "Vertical", "")
        ],
        default='HORIZONTAL'
    )
    bpy.types.Scene.ctfr_shape_key_pos = StringProperty(
        name="Shape Key +", description="Shape key driven by the positive side"
    )
    bpy.types.Scene.ctfr_shape_key_neg = StringProperty(
        name="Shape Key -", description="Shape key driven by the negative side"
    )
    bpy.types.Scene.ctfr_shape_key_up = StringProperty(
        name="Up", description="Shape key driven when the pad moves up"
    )
    bpy.types.Scene.ctfr_shape_key_down = StringProperty(
        name="Down", description="Shape key driven when the pad moves down"
    )
    bpy.types.Scene.ctfr_shape_key_left = StringProperty(
        name="Left", description="Shape key driven when the pad moves left"
    )
    bpy.types.Scene.ctfr_shape_key_right = StringProperty(
        name="Right", description="Shape key driven when the pad moves right"
    )
    bpy.types.Scene.ctfr_use_custom_name = BoolProperty(
        name="Custom Bone Name", default=False,
        description="Name the new control's bone yourself instead of using the shape key names"
    )
    bpy.types.Scene.ctfr_custom_name = StringProperty(
        name="Custom Name", description="Bone name for the new control"
    )
    bpy.types.Scene.ctfr_custom_label = StringProperty(
        name="Custom Label",
        description="Text shown above the new control. Empty uses the shape key name"
    )

    for key in UI_SECTIONS:
        setattr(
            bpy.types.Scene, f"ctfr_ui_{key}",
            BoolProperty(
                name=key.title(), default=True,
                description="Expand or collapse this section"
            )
        )


def unregister():
    for key in UI_SECTIONS:
        delattr(bpy.types.Scene, f"ctfr_ui_{key}")

    del bpy.types.Scene.ctfr_custom_label
    del bpy.types.Scene.ctfr_custom_name
    del bpy.types.Scene.ctfr_use_custom_name
    del bpy.types.Scene.ctfr_shape_key_right
    del bpy.types.Scene.ctfr_shape_key_left
    del bpy.types.Scene.ctfr_shape_key_down
    del bpy.types.Scene.ctfr_shape_key_up
    del bpy.types.Scene.ctfr_shape_key_neg
    del bpy.types.Scene.ctfr_shape_key_pos
    del bpy.types.Scene.ctfr_orientation
    del bpy.types.Scene.ctfr_slider_type
    del bpy.types.Scene.ctfr_new_group_column
    del bpy.types.Scene.ctfr_new_group_name
    del bpy.types.Scene.ctfr_target_mesh
    del bpy.types.Scene.ctfr_rig_object

    del bpy.types.Object.ctfr_show_background
    del bpy.types.Object.ctfr_active_group_index
    del bpy.types.Object.ctfr_groups
    del bpy.types.Object.ctfr_controls

    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)