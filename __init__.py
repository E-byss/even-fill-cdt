bl_info = {
    "name": "Even Fill CDT",
    "author": "E-byss",
    "version": (1, 5, 0),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar > Edit > Even Fill",
    "description": "Fill selected n-gons with even-sized triangles or quads (keeps the outline)",
    "category": "Mesh",
}

import math
import bpy
import bmesh
from mathutils import Vector
from mathutils.geometry import delaunay_2d_cdt

# Hard caps — these exist so no slider/default can freeze Blender.
DEFAULT_DIVISIONS = 10
MIN_DIVISIONS = 3
MAX_DIVISIONS = 24
MAX_GRID_CANDIDATES = 4096
MAX_INTERIOR_PER_FACE = 1600
MAX_NEW_VERTS_TOTAL = 8000


def _point_in_poly(pt, poly):
    x, y = pt[0], pt[1]
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i][0], poly[i][1]
        xj, yj = poly[j][0], poly[j][1]
        if ((yi > y) != (yj > y)) and (
            x < (xj - xi) * (y - yi) / ((yj - yi) + 1e-30) + xi
        ):
            inside = not inside
        j = i
    return inside


def _unique_ring(verts):
    out = []
    for v in verts:
        if not out or v != out[-1]:
            out.append(v)
    if len(out) >= 2 and out[0] == out[-1]:
        out.pop()
    return out


def _face_frame(face):
    n = face.normal.normalized()
    if n.length < 1e-8:
        n = Vector((0, -1, 0))
    if abs(n.y) >= abs(n.x) and abs(n.y) >= abs(n.z):
        u = Vector((1, 0, 0))
        v = Vector((0, 0, 1))
        if n.y > 0:
            v = -v
    else:
        u = n.orthogonal().normalized()
        v = n.cross(u).normalized()
    origin = face.verts[0].co.copy()
    return origin, u, v


def _to2d(co, origin, u, v):
    d = co - origin
    return Vector((d.dot(u), d.dot(v)))


def _to3d(p, origin, u, v):
    return origin + u * p[0] + v * p[1]


def _grid_counts(width, height, spacing):
    nx = max(1, int(width / spacing))
    ny = max(1, int(height / spacing))
    return nx, ny


def fill_face(bm, face, divisions, budget_left, topology="TRIANGLES"):
    """Returns (ok, verts_added, clamped, skip_reason)."""
    loops = list(face.loops)
    if len(loops) < 4:
        return False, 0, False, "tri"

    origin, u, v = _face_frame(face)
    boundary_verts = _unique_ring([lp.vert for lp in loops])
    if len(boundary_verts) < 4:
        return False, 0, False, "degenerate"

    poly2d = [_to2d(vt.co, origin, u, v) for vt in boundary_verts]
    xs = [p.x for p in poly2d]
    ys = [p.y for p in poly2d]
    minx, maxx = min(xs), max(xs)
    miny, maxy = min(ys), max(ys)
    width = maxx - minx
    height = maxy - miny
    span = max(width, height)
    if span <= 1e-12:
        return False, 0, False, "degenerate"

    divisions = max(MIN_DIVISIONS, min(int(divisions), MAX_DIVISIONS))
    spacing = span / divisions
    nx, ny = _grid_counts(width, height, spacing)
    candidates = nx * ny
    clamped = False
    if candidates > MAX_GRID_CANDIDATES:
        scale = (candidates / MAX_GRID_CANDIDATES) ** 0.5
        spacing *= scale
        nx, ny = _grid_counts(width, height, spacing)
        clamped = True

    max_interior = min(MAX_INTERIOR_PER_FACE, budget_left)
    if max_interior <= 0:
        return False, 0, True, "budget"

    margin = spacing * 0.35
    n_b = len(poly2d)
    interior = []
    # Inclusive inner grid; never a while-true over world units
    for ix in range(1, nx):
        x = minx + width * (ix / nx)
        for iy in range(1, ny):
            if len(interior) >= max_interior:
                clamped = True
                break
            y = miny + height * (iy / ny)
            p = Vector((x, y))
            if not _point_in_poly(p, poly2d):
                continue
            too_close = False
            for i in range(n_b):
                a = poly2d[i]
                b = poly2d[(i + 1) % n_b]
                ab = b - a
                ls = ab.length_squared
                if ls < 1e-16:
                    continue
                t = max(0.0, min(1.0, (p - a).dot(ab) / ls))
                if (p - (a + ab * t)).length < margin:
                    too_close = True
                    break
            if not too_close:
                interior.append(p)
        if len(interior) >= max_interior:
            clamped = True
            break

    verts2d = list(poly2d) + interior
    edges = [(i, (i + 1) % n_b) for i in range(n_b)]
    faces_in = [list(range(n_b))]
    eps = max(span * 1e-9, 1e-10)

    try:
        out = delaunay_2d_cdt(verts2d, edges, faces_in, 1, eps, True)
    except Exception:
        return False, 0, False, "cdt"

    new_coords, new_faces, orig_verts = out[0], out[2], out[3]
    if not new_faces:
        return False, 0, False, "empty"

    mat_index = face.material_index
    smooth = face.smooth
    bm.faces.remove(face)

    bmverts = [None] * len(new_coords)
    new_count = 0
    for i, co2 in enumerate(new_coords):
        orig = orig_verts[i] if i < len(orig_verts) else []
        bound = [oi for oi in orig if oi < n_b]
        if bound:
            bmverts[i] = boundary_verts[bound[0]]
        else:
            bmverts[i] = bm.verts.new(_to3d(co2, origin, u, v))
            new_count += 1

    bm.verts.index_update()
    created = []
    for tri in new_faces:
        if len(tri) < 3:
            continue
        try:
            f = bm.faces.new([bmverts[i] for i in tri])
            f.material_index = mat_index
            f.smooth = smooth
            created.append(f)
        except ValueError:
            pass

    if topology == "QUADS" and created:
        # Interior grid triangles pair into quads. The rim often stays triangles.
        try:
            bmesh.ops.join_triangles(
                bm,
                faces=created,
                angle_face_threshold=math.radians(180.0),
                angle_shape_threshold=math.radians(40.0),
            )
        except Exception:
            pass

    return True, new_count, clamped, ""


def _divisions_prop():
    return bpy.props.IntProperty(
        name="Divisions",
        description="How many cells along the longest edge. Relative to face size, not world units. Higher = denser (max 24)",
        default=DEFAULT_DIVISIONS,
        min=MIN_DIVISIONS,
        max=MAX_DIVISIONS,
    )


def _topology_prop():
    return bpy.props.EnumProperty(
        name="Topology",
        description="Face type after fill. Quads join interior triangles; the rim may stay triangles",
        items=(
            ("TRIANGLES", "Triangles", "Keep a triangle fill"),
            ("QUADS", "Quads", "Join interior triangles into quads"),
        ),
        default="TRIANGLES",
    )


class MESH_OT_even_fill_cdt_adjust(bpy.types.Operator):
    bl_idname = "mesh.even_fill_cdt_adjust"
    bl_label = "Adjust Divisions"
    bl_description = "Step Divisions up or down"
    bl_options = {"REGISTER", "INTERNAL"}

    delta: bpy.props.IntProperty(default=1)

    def execute(self, context):
        scene = context.scene
        scene.even_fill_cdt_divisions = max(
            MIN_DIVISIONS,
            min(MAX_DIVISIONS, scene.even_fill_cdt_divisions + self.delta),
        )
        return {"FINISHED"}


class MESH_OT_even_fill_cdt(bpy.types.Operator):
    bl_idname = "mesh.even_fill_cdt"
    bl_label = "Even Fill"
    bl_description = "Fill selected n-gons with even triangles or quads. Outline stays. Density is relative, capped."
    bl_options = {"REGISTER", "UNDO"}

    divisions: _divisions_prop()
    topology: _topology_prop()

    @classmethod
    def poll(cls, context):
        ob = context.edit_object
        return ob is not None and ob.type == "MESH"

    def invoke(self, context, event):
        self.divisions = context.scene.even_fill_cdt_divisions
        self.topology = context.scene.even_fill_cdt_topology
        return self.execute(context)

    def execute(self, context):
        self.divisions = max(MIN_DIVISIONS, min(self.divisions, MAX_DIVISIONS))
        context.scene.even_fill_cdt_divisions = self.divisions
        context.scene.even_fill_cdt_topology = self.topology

        ob = context.edit_object
        me = ob.data
        bm = bmesh.from_edit_mesh(me)
        bm.faces.ensure_lookup_table()

        faces = [f for f in bm.faces if f.select]
        if not faces:
            self.report({"ERROR"}, "Select a face in Face select mode")
            return {"CANCELLED"}

        n_ok = 0
        n_skip_tri = 0
        n_fail = 0
        clamped = False
        budget = MAX_NEW_VERTS_TOTAL

        for face in list(faces):
            if not face.is_valid:
                continue
            ok, added, was_clamped, reason = fill_face(
                bm, face, self.divisions, budget, self.topology
            )
            if was_clamped:
                clamped = True
            if ok:
                n_ok += 1
                budget -= added
            elif reason == "tri":
                n_skip_tri += 1
            else:
                n_fail += 1
            if budget <= 0:
                clamped = True
                break

        bmesh.update_edit_mesh(me)

        if n_ok == 0:
            if n_skip_tri and not n_fail:
                self.report({"ERROR"}, "Triangles are skipped. Select an n-gon (4+ vertices)")
            else:
                self.report({"ERROR"}, "Fill failed")
            return {"CANCELLED"}

        parts = [f"Filled {n_ok} face(s)"]
        if n_skip_tri:
            parts.append(f"skipped {n_skip_tri} triangle(s)")
        if clamped:
            parts.append("density capped")
        self.report({"WARNING" if clamped else "INFO"}, ", ".join(parts))
        return {"FINISHED"}

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(self, "divisions", slider=True)
        layout.prop(self, "topology", expand=True)


class VIEW3D_PT_even_fill_cdt(bpy.types.Panel):
    bl_label = "Even Fill"
    bl_idname = "VIEW3D_PT_even_fill_cdt"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Edit"
    bl_context = "mesh_edit"

    def draw(self, context):
        layout = self.layout
        scene = context.scene

        split = layout.split(factor=0.4, align=True)
        split.label(text="Divisions")
        row = split.row(align=True)
        left = row.row(align=True)
        left.enabled = scene.even_fill_cdt_divisions > MIN_DIVISIONS
        minus = left.operator("mesh.even_fill_cdt_adjust", text="", icon="REMOVE")
        minus.delta = -1
        row.prop(scene, "even_fill_cdt_divisions", text="")
        right = row.row(align=True)
        right.enabled = scene.even_fill_cdt_divisions < MAX_DIVISIONS
        plus = right.operator("mesh.even_fill_cdt_adjust", text="", icon="ADD")
        plus.delta = 1

        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(scene, "even_fill_cdt_topology", expand=True)
        layout.separator()
        layout.operator("mesh.even_fill_cdt")


def menu_fn(self, context):
    self.layout.operator(MESH_OT_even_fill_cdt.bl_idname, icon="MESH_DATA")


MIN_NGON_VERTS = 5  # F on a 5+ vertex n-gon asks which fill to use


class VIEW3D_MT_even_fill_choice(bpy.types.Menu):
    bl_idname = "VIEW3D_MT_even_fill_choice"
    bl_label = "Fill N-gon"

    def draw(self, context):
        layout = self.layout
        layout.operator("mesh.edge_face_add", text="Normal Fill", icon="MESH_DATA")
        layout.operator("mesh.even_fill_cdt", text="Even Fill", icon="MOD_LATTICE")


class MESH_OT_even_fill_face_choice(bpy.types.Operator):
    """F key: on a selected 5+ vertex n-gon, choose Normal or Even fill; otherwise Make Face as usual"""

    bl_idname = "mesh.even_fill_face_choice"
    bl_label = "Make Face / Fill Choice"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        ob = context.edit_object
        return ob is not None and ob.type == "MESH"

    def execute(self, context):
        bm = bmesh.from_edit_mesh(context.edit_object.data)
        has_ngon = any(f.select and len(f.verts) >= MIN_NGON_VERTS for f in bm.faces)
        if has_ngon:
            bpy.ops.wm.call_menu(name=VIEW3D_MT_even_fill_choice.bl_idname)
            return {"FINISHED"}
        return bpy.ops.mesh.edge_face_add()


addon_keymaps = []

classes = (
    MESH_OT_even_fill_cdt_adjust,
    MESH_OT_even_fill_cdt,
    MESH_OT_even_fill_face_choice,
    VIEW3D_MT_even_fill_choice,
    VIEW3D_PT_even_fill_cdt,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.even_fill_cdt_divisions = _divisions_prop()
    bpy.types.Scene.even_fill_cdt_topology = _topology_prop()
    bpy.types.VIEW3D_MT_edit_mesh_faces.append(menu_fn)

    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        km = kc.keymaps.new(name="Mesh", space_type="EMPTY", region_type="WINDOW")
        kmi = km.keymap_items.new(MESH_OT_even_fill_face_choice.bl_idname, "F", "PRESS")
        addon_keymaps.append((km, kmi))


def unregister():
    for km, kmi in addon_keymaps:
        km.keymap_items.remove(kmi)
    addon_keymaps.clear()

    bpy.types.VIEW3D_MT_edit_mesh_faces.remove(menu_fn)
    if hasattr(bpy.types.Scene, "even_fill_cdt_divisions"):
        del bpy.types.Scene.even_fill_cdt_divisions
    if hasattr(bpy.types.Scene, "even_fill_cdt_topology"):
        del bpy.types.Scene.even_fill_cdt_topology
    if hasattr(bpy.types.Scene, "even_fill_cdt_spacing"):
        del bpy.types.Scene.even_fill_cdt_spacing
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
