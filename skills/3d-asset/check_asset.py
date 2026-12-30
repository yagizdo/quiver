"""Checks an asset for /quiver:3d-asset. Runs inside Blender:

    blender --background ... --python check_asset.py -- brief --dir <work folder>
    blender --background ... file.blend --python check_asset.py -- check --dir <work folder>
                                                             [--stage blockout]

Exit 0: ran, read the result file. Exit 3: refused, the last lines say what is missing.
Exit 1: the script itself failed.
"""

import argparse
import hashlib
import itertools
import json
import math
import random
import re
import shutil
import sys
import unicodedata
from array import array
from datetime import datetime
from pathlib import Path

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector
from mathutils.bvhtree import BVHTree

EXIT_REFUSED = 3  # no source: any code Blender does not use itself (1 is a failed script)
ROUTES = ("make", "change", "copy")  # the command's brief format
USES = ("game", "web", "picture", "print")  # the command's brief format
KINDS = ("said", "assumed", "taste")  # the command's brief format
CHECKS = ("exists", "count", "size", "contact", "frame", "hidden", "buried", "faces", "scale",
          "loose", "images", "triangles", "export", "facts", "picture", "user")  # the command's brief format
EXPORT_ENDINGS = (".glb", ".stl", ".fbx")  # the exporters the command uses
FILE_NAME = re.compile(r"[^/\\.][^/\\]*")  # no source: a plain name, so nothing is written outside its folder
FILLER_WORDS = frozenset(
    "a an the i me my we you it its is are be to of and or for in on at with that this "
    "some please need want make can could would should like have has".split()
)  # no source, warning only
GROUND_NAME = "Ground"  # the command's scene names: the object a part stands on
PREVIEW_NAME = "Preview"  # the command's scene names: lights, camera, props; not part of the asset
MESH_TYPES = ("MESH", "CURVE", "SURFACE", "FONT", "META")  # the Blender object types that give faces
CONTACT_GAP_M = 0.002  # no source: a part further than this from what it rests on is floating
SAMPLES = 300  # no source: points on each part for "hidden" and "buried"
SEED = 1  # no source: any fixed non-zero number, so that two runs agree
DIRECTIONS = 64  # no source: ways out tried from each point for "buried"
RAY_START_M = 0.0001  # no source: a ray starts this far outside the face
HIT_TOLERANCE = 0.0001  # no source: share of the camera distance within which a ray has arrived
HIDDEN_SHARE_WARNING = 0.2  # no source, warning only
BURIED_SHARE_WARNING = 0.02  # no source, warning only
ZERO_AREA_M2 = 1e-10  # no source, warning only
UNEVEN_SCALE = 0.001  # no source, warning only: relative difference between the axes
FRAME_SLACK = 0.0001  # no source: rounding, as a share of the picture
CAMERA_TURN_DEG = 45  # no source: computed camera, turned from the front
CAMERA_UP_DEG = 30  # no source: computed camera, above the horizon
CAMERA_MARGIN = 1.1  # no source: computed camera, free room around the asset
MAIN_WIDTH = 1280  # no source: the main picture, in the scene's own proportion
VIEW_SIZE = (1024, 768)  # no source: every other picture
FIXED_VIEWS = (("front", (0, -1, 0)), ("right", (1, 0, 0)), ("back", (0, 1, 0)), ("left", (-1, 0, 0)),
               ("top", (0, 0, 1)))  # where the camera stands, as in Blender's own views
WAYS_AROUND = [Vector(way).normalized()  # the 26 directions a close-up can be taken from
               for way in itertools.product((-1, 0, 1), repeat=3) if any(way)]
SUN_ENERGY = 2.0  # no source: the light added for the pictures of a scene without one
SUN_FROM = (-0.4, -0.7, 0.6)  # no source: the same light, from the front, the left, and above
GREY_WORLD = (0.3, 0.3, 0.3, 1)  # no source: the surroundings added with that light
BRIGHT = 0.98  # red and green above this counts as almost white
BRIGHT_SHARE_WARNING = 0.01  # measured: 2.11% in a scene that was too bright, 0.02% after the fix
ROUNDS = 3  # no source: after this many rounds with problems left, repairing stops
STATES = ("not run", "pass", "warning", "problem")  # from the least to the most serious
MODIFIER_VALUES = {  # the settings an artist asks about first, by modifier type
    "ARRAY": ("count",), "BEVEL": ("width", "segments"), "BOOLEAN": ("operation", "object"),
    "DECIMATE": ("ratio",), "MIRROR": ("use_axis",), "NODES": ("node_group",), "REMESH": ("voxel_size",),
    "SOLIDIFY": ("thickness",), "SUBSURF": ("levels", "render_levels"),
}
COLOUR_SPACES = {"Base Color": "sRGB", "Roughness": "Non-Color",
                 "Metallic": "Non-Color", "Normal": "Non-Color"}  # the glTF specification


def result(check: str, state: str, say: str, part: str = "", value: str = "", limit: str = "") -> dict:
    """One result line, as report.json and the screen show it."""
    return {"check": check, "state": state, "part": part, "value": value, "limit": limit, "say": say}


def write_json(path: Path, content) -> None:
    path.write_text(json.dumps(content, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def report(results: list[dict], path: Path, next_step: str, extra: dict | None = None,
           asks: tuple | list = ()) -> None:
    write_json(path, {"results": results, **(extra or {})})
    for state in ("problem", "warning"):
        for line in results:
            if line["state"] == state:
                print(f"{state.capitalize()}: {line['say']}")
    passed = dict.fromkeys(line["check"] for line in results if line["state"] == "pass")
    if passed:
        print(f"Pass: {', '.join(passed)}")
    for line in results:
        if line["state"] == "not run":
            print(f"Not run: {line['check']}: {line['say']}")
    for line in asks:
        print(line)
    print(f"Next: {next_step}")


# --- brief ---------------------------------------------------------------------------

def words(text: str) -> list[str]:
    """Lower-case words, without punctuation and white space."""
    text = unicodedata.normalize("NFC", text).casefold()
    text = text.replace("i" + chr(0x307), "i")  # a dotted capital I casefolds to two characters
    text = text.replace("'", "").replace(chr(0x2019), "")
    return "".join(c if unicodedata.category(c)[0] in "LNM" else " " for c in text).split()


def is_text(value) -> bool:
    return isinstance(value, str) and value.strip() != ""


def is_file_name(value) -> bool:
    return isinstance(value, str) and FILE_NAME.fullmatch(value) is not None


def is_positive(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value < math.inf


def is_count(value) -> bool:
    return is_positive(value) and isinstance(value, int)


def entries(brief: dict, key: str) -> list[dict]:
    value = brief.get(key)
    return [e for e in value if isinstance(e, dict)] if isinstance(value, list) else []


def field_problems(brief: dict) -> list[dict]:
    problems = []

    def need(ok: bool, say: str) -> None:
        if not ok:
            problems.append(result("fields", "problem", say))

    need(is_file_name(brief.get("name")), '"name" must be a plain file name, without folders.')
    need(is_text(brief.get("request")), '"request" must hold the words of the request.')
    need(brief.get("route") in ROUTES, f'"route" must be one of: {", ".join(ROUTES)}.')
    need(brief.get("use") in USES, f'"use" must be one of: {", ".join(USES)}.')
    size = brief.get("size_m")
    need(isinstance(size, list) and len(size) == 3 and all(v is None or is_positive(v) for v in size),
         '"size_m" must be three numbers above 0, or null for no limit.')
    tolerance = brief.get("size_tolerance")
    need(tolerance == 0 or is_positive(tolerance), '"size_tolerance" must be a number, 0 or more.')
    need("triangles_max" in brief and (brief["triangles_max"] is None or is_count(brief["triangles_max"])),
         '"triangles_max" must be a whole number above 0, or null for no limit.')
    export = brief.get("export", "")
    if export is None:
        need(brief.get("use") == "picture", '"export" may be null only when "use" is "picture".')
    else:
        need(is_file_name(export) and export.lower().endswith(EXPORT_ENDINGS),
             f'"export" must be a plain file name ending in {", ".join(EXPORT_ENDINGS)}.')

    for key in ("answers", "parts", "items"):
        value = brief.get(key)
        need(isinstance(value, list) and all(isinstance(e, dict) for e in value),
             f'"{key}" must be a list of objects.')
    for answer in entries(brief, "answers"):
        need(is_text(answer.get("question")) and is_text(answer.get("answer")),
             'Every answer needs a "question" and an "answer".')
    for part in entries(brief, "parts"):
        name = part.get("name")
        need(is_text(name), 'Every part needs a "name".')
        need(is_count(part.get("count")), f'Part {name}: "count" must be a whole number above 0.')
        need(part.get("on") is None or is_text(part["on"]),
             f'Part {name}: "on" must be a part name, "ground", or null.')
        for key in ("closed", "visible", "closeup"):
            need(isinstance(part.get(key), bool), f'Part {name}: "{key}" must be true or false.')

    items = entries(brief, "items")
    need(bool(items), '"items" holds no requirement.')
    ids = [item.get("id") for item in items]
    for item in items:
        name = item.get("id")
        need(is_text(name) and ids.count(name) == 1, f'Item {name}: every item needs an "id" of its own.')
        need(item.get("kind") in KINDS, f'Item {name}: "kind" must be one of: {", ".join(KINDS)}.')
        for key in ("source", "need", "pass"):
            need(is_text(item.get(key)), f'Item {name} needs "{key}".')
        need(item.get("check") in CHECKS, f'Item {name}: "check" must be one of: {", ".join(CHECKS)}.')
        if item.get("check") == "picture":
            need(is_text(item.get("view")), f'Item {name} is judged on a picture and needs "view".')
    return problems


def quote_problems(brief: dict) -> list[dict]:
    said = [brief.get("request")] + [a.get("answer") for a in entries(brief, "answers")]
    said = ["".join(words(t)) for t in said if is_text(t)]
    ids = [i.get("id") for i in entries(brief, "items")]
    problems = []
    for item in entries(brief, "items"):
        name, source = item.get("id"), item.get("source")
        if not is_text(source):
            continue  # already a field problem
        if item.get("kind") == "said":
            quote = "".join(words(source))
            if not quote or not any(quote in text for text in said):
                problems.append(result(
                    "quotes", "problem", f'Item {name} says the user asked for "{source}", but those '
                    "words are not in the request or in an answer.", value=str(name)))
        elif item.get("kind") == "assumed" and source != "none" and (source == name or source not in ids):
            problems.append(result(
                "quotes", "problem", f'Item {name} is assumed from "{source}", which is neither '
                'another item nor "none".', value=str(name)))
    return problems


def part_problems(brief: dict) -> list[dict]:
    names = [p.get("name") for p in entries(brief, "parts")]
    problems = [result("parts", "problem", f"Part {name} is listed twice.", part=name)
                for name in dict.fromkeys(filter(is_text, names)) if names.count(name) > 1]
    for part in entries(brief, "parts"):
        on = part.get("on")
        if is_text(on) and on != "ground" and on not in names:
            problems.append(result("parts", "problem", f"Part {part.get('name')} rests on {on}, "
                                   "which is not a part.", part=str(part.get("name")), value=on))
    return problems


def coverage(brief: dict) -> dict:
    """Words of the request that no requirement quotes. Never a refusal."""
    request = brief.get("request")
    if not is_text(request):
        return result("coverage", "not run", "There is no request to read.")
    asked = words(request)
    text = "".join(asked)
    covered = [False] * len(text)
    for item in entries(brief, "items"):
        if item.get("kind") == "assumed" or not is_text(item.get("source")):
            continue
        quote = "".join(words(item["source"]))
        start = text.find(quote) if quote else -1
        while start >= 0:
            covered[start:start + len(quote)] = [True] * len(quote)
            start = text.find(quote, start + 1)
    left, start = {}, 0
    for word in asked:
        if not all(covered[start:start + len(word)]) and word not in FILLER_WORDS:
            left[word] = None
        start += len(word)
    if not left:
        return result("coverage", "pass", "Every word of the request is in a requirement.")
    listed = ", ".join(left)
    return result("coverage", "warning", f"No requirement mentions: {listed}", value=listed)


def load_brief(work: Path) -> dict:
    """brief.json, or OSError or ValueError."""
    brief = json.loads((work / "brief.json").read_text(encoding="utf-8"))
    if not isinstance(brief, dict):
        raise ValueError("the file does not hold one object")
    return brief


def run_brief(work: Path) -> int:
    try:
        brief = load_brief(work)
    except (OSError, ValueError) as error:
        results = [result("fields", "problem", f"brief.json cannot be read: {error}")]
        results += [result(check, "not run", "brief.json cannot be read.")
                    for check in ("quotes", "parts", "coverage")]
    else:
        results = []
        for check, find in (("fields", field_problems), ("quotes", quote_problems), ("parts", part_problems)):
            results += find(brief) or [result(check, "pass", "")]
        results.append(coverage(brief))
    refused = any(line["state"] == "problem" for line in results)
    report(results, work / "brief-report.json",
           "fix brief.json and run brief again." if refused else "build the asset, then run check.")
    return EXIT_REFUSED if refused else 0


# --- the scene -----------------------------------------------------------------------

def base_name(name: str) -> str:
    """The name without the ".001" ending Blender adds to copies."""
    return re.sub(r"\.\d{3,}$", "", name)


def read_mesh(obj, matrix) -> dict | None:
    """One evaluated object as plain lists in world space, or None when it has no mesh."""
    mesh = obj.to_mesh()
    if mesh is None:
        return None
    try:
        # A mirrored object has its faces wound the other way round; Blender draws it right.
        step = -1 if matrix.determinant() < 0 else 1
        mesh.calc_loop_triangles()
        groups = {}
        if obj.type == "MESH" and obj.vertex_groups:
            names = [group.name for group in obj.vertex_groups]
            member = [{g.group for g in v.groups if g.weight > 0} for v in mesh.vertices]
            for face in mesh.polygons:
                for index in set.intersection(*(member[v] for v in face.vertices)):
                    groups.setdefault(names[index], set()).add(face.index)
        materials = [slot.material for slot in obj.material_slots] + list(mesh.materials)
        return {
            "verts": [matrix @ v.co for v in mesh.vertices],
            "edges": [tuple(e.vertices) for e in mesh.edges],
            "faces": [tuple(p.vertices)[::step] for p in mesh.polygons],
            "tris": [(tuple(t.vertices)[::step], t.polygon_index) for t in mesh.loop_triangles],
            "groups": groups,
            "materials": list(dict.fromkeys(m.original for m in materials if m)),
            "uv_maps": len(mesh.uv_layers),
        }
    finally:
        obj.to_mesh_clear()


def collect(scene) -> dict:
    """The evaluated world-space triangles of the asset, which is all that is not in Preview.

    "verts" and "tris" hold the triangles; "tri_object" (an index into "objects"), "tri_face",
    and "tri_parts" say for each of them where it comes from. "tree" is the search tree over
    them, "scene_tree" the one over everything a render shows, Preview included. "ground" is
    the vertices and triangles of the objects named Ground.
    """
    preview = bpy.data.collections.get(PREVIEW_NAME)
    preview = set(preview.all_objects) if preview else set()
    switched_off = {o for c in bpy.data.collections if c.hide_render for o in c.all_objects}
    data = {"verts": [], "tris": [], "tri_object": [], "tri_face": [], "tri_parts": [], "objects": []}
    everything, ground = ([], []), ([], [])

    def add(to: tuple[list, list], mesh: dict) -> None:
        start = len(to[0])
        to[0].extend(mesh["verts"])
        to[1].extend(tuple(start + v for v in tri) for tri, _ in mesh["tris"])

    for instance in bpy.context.evaluated_depsgraph_get().object_instances:
        obj = instance.object
        original = obj.original
        owner = instance.parent.original if instance.is_instance else original
        if obj.type not in MESH_TYPES or any(o.hide_render or o in switched_off for o in (original, owner)):
            continue
        if not instance.is_instance:
            # A curve, text, surface, or metaball comes a second time, as the mesh made from it.
            # A render leaves out an instancer that does not show itself, and the object it copies.
            parent = original.parent
            if (obj.type != "MESH" or not instance.show_self
                    or (parent and parent.instance_type in ("VERTS", "FACES"))):
                continue
        mesh = read_mesh(obj, instance.matrix_world.copy())
        if mesh is None:
            continue
        add(everything, mesh)
        if base_name(original.name) == GROUND_NAME:
            add(ground, mesh)
        if original in preview or owner in preview:
            continue

        mark = original.get("part")
        key = mark if isinstance(mark, str) else base_name(original.name)
        start, first = len(data["verts"]), len(data["tris"])
        add((data["verts"], data["tris"]), mesh)
        for _, face in mesh["tris"]:
            data["tri_object"].append(len(data["objects"]))
            data["tri_face"].append(face)
            grouped = {base_name(g) for g, faces in mesh["groups"].items() if face in faces}
            data["tri_parts"].append({key} | grouped)
        data["objects"].append({
            "name": original.name, "key": key, "object": original, "matrix": instance.matrix_world.copy(),
            "verts": range(start, len(data["verts"])), "tris": range(first, len(data["tris"])),
            "edges": [tuple(start + v for v in edge) for edge in mesh["edges"]],
            "faces": [tuple(start + v for v in face) for face in mesh["faces"]],
            "groups": mesh["groups"], "materials": mesh["materials"], "uv_maps": mesh["uv_maps"],
        })

    data["tree"] = BVHTree.FromPolygons(data["verts"], data["tris"], all_triangles=True)
    data["scene_tree"] = BVHTree.FromPolygons(*everything, all_triangles=True)
    data["ground"] = ground
    return data


def part_units(data: dict, name: str) -> list[list[int]]:
    """The triangles of a part, one list for each object, or vertex group, that is the part."""
    units = [list(o["tris"]) for o in data["objects"] if o["key"] == name]
    if not units:
        units = [[t for t in o["tris"] if data["tri_face"][t] in faces]
                 for o in data["objects"] for group, faces in o["groups"].items() if base_name(group) == name]
    return [unit for unit in units if unit]


def bounds(points: list) -> tuple[Vector, Vector]:
    return (Vector([min(p[i] for p in points) for i in range(3)]),
            Vector([max(p[i] for p in points) for i in range(3)]))


def points_of(data: dict, tris: list[int]) -> list:
    return [data["verts"][v] for v in {v for t in tris for v in data["tris"][t]}]


def box_corners(low: Vector, high: Vector) -> list[Vector]:
    return [Vector((x, y, z)) for x in (low.x, high.x) for y in (low.y, high.y) for z in (low.z, high.z)]


def main_camera(scene, data: dict) -> tuple:
    """The camera of the main picture, and whether it had to be computed.

    A computed camera is added to the scene in memory only; this script saves nothing.
    """
    if scene.camera:
        return scene.camera, False
    camera = bpy.data.objects.new("Computed camera", bpy.data.cameras.new("Computed camera"))
    scene.collection.objects.link(camera)
    low, high = bounds(data["verts"]) if data["verts"] else (Vector((-1, -1, -1)), Vector((1, 1, 1)))
    centre = (low + high) / 2
    turn, up = math.radians(CAMERA_TURN_DEG), math.radians(CAMERA_UP_DEG)
    back = Vector((math.sin(turn) * math.cos(up), -math.cos(turn) * math.cos(up), math.sin(up)))
    camera.rotation_euler = back.to_track_quat("Z", "Y").to_euler()
    frame = camera.data.view_frame(scene=scene)
    wide = max(abs(v.x / v.z) for v in frame) / CAMERA_MARGIN
    tall = max(abs(v.y / v.z) for v in frame) / CAMERA_MARGIN
    inverse = back.to_track_quat("Z", "Y").inverted()
    distance = max(max(abs(c.x) / wide, abs(c.y) / tall) + c.z
                   for c in (inverse @ (p - centre) for p in box_corners(low, high)))
    camera.location = centre + back * distance
    camera.data.clip_end = max(camera.data.clip_end, distance + 2 * (high - low).length)
    scene.camera = camera
    bpy.context.view_layer.update()
    return camera, True


# --- measurements --------------------------------------------------------------------
# Each takes the "model" made by measure() and returns how many things it judged and the
# lines for what is wrong or could not be judged.

def found_parts(model: dict, check: str, wanted) -> tuple[list, list[dict]]:
    """The parts of the brief that "wanted" selects and the scene has, and lines for the rest."""
    there, lines = [], []
    for part in filter(wanted, model["brief"]["parts"]):
        units = part_units(model["data"], part["name"])
        if units:
            there.append((part, units))
        else:
            lines.append(result(check, "not run", f"Part {part['name']} was not found.", part=part["name"]))
    return there, lines


def check_exists(model: dict) -> tuple[int, list[dict]]:
    lines = [result("exists", "problem", f"{part['name']} is missing: no object or vertex group "
                    "of that name has any faces.", part=part["name"])
             for part in model["brief"]["parts"] if not part_units(model["data"], part["name"])]
    return len(model["brief"]["parts"]), lines


def check_count(model: dict) -> tuple[int, list[dict]]:
    there, lines = found_parts(model, "count", lambda p: True)
    for part, units in there:
        if len(units) != part["count"]:
            lines.append(result("count", "problem", f"There should be {part['count']} of {part['name']}, "
                                f"and there are {len(units)}.", part=part["name"],
                                value=str(len(units)), limit=str(part["count"])))
    return len(there), lines


def check_size(model: dict) -> tuple[int, list[dict]]:
    data, brief = model["data"], model["brief"]
    wanted = [(axis, value) for axis, value in enumerate(brief["size_m"]) if value is not None]
    if not data["tris"]:
        return 0, [result("size", "not run", "The asset has no faces to measure.")]
    low, high = bounds(points_of(data, range(len(data["tris"]))))
    lines = []
    for axis, value in wanted:
        got = (high - low)[axis] * model["unit"]
        if abs(got - value) > brief["size_tolerance"] * value + 1e-6:
            lines.append(result("size", "problem", f"It is {got:.3f} m along {'XYZ'[axis]}; "
                                f"{value:g} m was asked for.", value=f"{got:.3f} m", limit=f"{value:g} m"))
    return len(wanted), lines


def check_contact(model: dict) -> tuple[int, list[dict]]:
    data, unit_size = model["data"], model["unit"]
    there, lines = found_parts(model, "contact", lambda p: p["on"] is not None)
    judged = 0
    for part, units in there:
        name, on = part["name"], part["on"]
        verts, support = data["verts"], []
        if on == "ground":
            own = {base_name(o["name"]) for o in data["objects"] if o["key"] == name}
            if GROUND_NAME not in own:
                verts, support = data["ground"]
        else:
            support = [data["tris"][t] for unit in part_units(data, on) for t in unit]
            if not support:
                lines.append(result("contact", "not run", f"{on}, which {name} rests on, was not found.",
                                    part=name))
                continue
        judged += 1
        tree = BVHTree.FromPolygons(verts, support, all_triangles=True) if support else None
        support_points = [verts[v] for v in {v for tri in support for v in tri}]
        gaps, sunk = [], False
        for unit in units:
            points = points_of(data, unit)
            low, high = bounds(points)
            if tree is None:  # the ground is the plane at height 0
                gaps.append(max(low.z, -high.z, 0))
                sunk = sunk or -low.z > (high.z - low.z) / 2
                continue
            # The middle is inside the support when the first surface above it is seen from behind.
            normal = tree.ray_cast((low + high) / 2, Vector((0, 0, 1)))[1]
            if normal is not None and normal.z > 0:
                sunk = True
                continue
            mine = BVHTree.FromPolygons(data["verts"], [data["tris"][t] for t in unit], all_triangles=True)
            if not mine.overlap(tree):
                gaps.append(min(min(tree.find_nearest(p)[3] for p in points),
                                min(mine.find_nearest(p)[3] for p in support_points)))
        below = "the ground" if on == "ground" else on
        gap = max(gaps, default=0) * unit_size
        if gap > CONTACT_GAP_M:
            lines.append(result("contact", "problem", f"{name} does not touch {below}: there is a gap of "
                                f"{gap * 1000:.0f} mm.", part=name, value=f"{gap:.3f} m",
                                limit=f"{CONTACT_GAP_M:g} m"))
        elif sunk:
            lines.append(result("contact", "warning", f"More than half of {name} is sunk into {below}.",
                                part=name))
    return judged, lines


def signed_volume(data: dict, tris: list[int]) -> float:
    low, high = bounds(points_of(data, tris))
    centre = (low + high) / 2
    total = 0.0
    for t in tris:
        a, b, c = (data["verts"][v] - centre for v in data["tris"][t])
        total += a.dot(b.cross(c))
    return total / 6


def surface(data: dict, units: list[list[int]], closed: bool) -> list[tuple]:
    """The triangles of a part as (corners, outward normal), with an area above 0."""
    triangles = []
    for unit in units:
        # A closed piece that is inside out is a matter for "faces"; its outside is still outside.
        flip = -1 if closed and signed_volume(data, unit) < 0 else 1
        for t in unit:
            a, b, c = (data["verts"][v] for v in data["tris"][t])
            normal = (b - a).cross(c - a) * flip
            if normal.length > 0:
                triangles.append(((a, b, c), normal))
    return triangles


def sample(triangles: list[tuple]) -> list[tuple]:
    """SAMPLES points spread by area over the triangles, each with its unit normal."""
    if not triangles:
        return []
    chance = random.Random(SEED)
    points = []
    for (a, b, c), normal in chance.choices(triangles, [n.length for _, n in triangles], k=SAMPLES):
        side, along = math.sqrt(chance.random()), chance.random()
        points.append((a * (1 - side) + b * (side * (1 - along)) + c * (side * along), normal.normalized()))
    return points


def check_frame(model: dict) -> tuple[int, list[dict]]:
    there, lines = found_parts(model, "frame", lambda p: p["visible"])
    for part, units in there:
        low, high = bounds(points_of(model["data"], [t for unit in units for t in unit]))
        for corner in box_corners(low, high):
            x, y, depth = world_to_camera_view(model["scene"], model["camera"], corner)
            if depth <= 0 or not all(-FRAME_SLACK <= v <= 1 + FRAME_SLACK for v in (x, y)):
                lines.append(result("frame", "problem", f"{part['name']} is cut off by the edge of the "
                                    "main picture.", part=part["name"]))
                break
    return len(there), lines


def check_hidden(model: dict) -> tuple[int, list[dict]]:
    scene, camera, tree = model["scene"], model["camera"], model["data"]["scene_tree"]
    there, lines = found_parts(model, "hidden", lambda p: p["visible"])
    place = camera.matrix_world.translation
    forward = camera.matrix_world.to_quaternion() @ Vector((0, 0, -1))
    flat = camera.data.type == "ORTHO"

    def eye(point: Vector) -> Vector:
        """Where the ray that draws this point starts."""
        return point - forward * (point - place).dot(forward) if flat else place

    def seen(point: Vector) -> bool:
        x, y, depth = world_to_camera_view(scene, camera, point)
        if depth <= 0 or not (0 <= x <= 1 and 0 <= y <= 1):
            return False
        way = point - eye(point)
        hit = tree.ray_cast(eye(point), way.normalized())[3]
        return hit is None or hit >= way.length * (1 - HIT_TOLERANCE)

    for part, units in there:
        triangles = surface(model["data"], units, part["closed"])
        facing = [(c, n) for c, n in triangles if n.dot(eye(c[0]) - c[0]) > 0]
        points = sample(facing or triangles)
        if not points:
            lines.append(result("hidden", "not run", f"{part['name']} has no surface.", part=part["name"]))
            continue
        share = sum(seen(p) for p, _ in points) / len(points)
        percent = f"{share:.0%}"
        value = f"{percent} visible"
        if share == 0:
            lines.append(result("hidden", "problem", f"{part['name']} cannot be seen in the main picture.",
                                part=part["name"], value=value))
        elif share < HIDDEN_SHARE_WARNING:
            lines.append(result("hidden", "warning", f"Only {percent} of {part['name']} can be seen in "
                                "the main picture.", part=part["name"], value=value,
                                limit=f"{HIDDEN_SHARE_WARNING:.0%}"))
    return len(there), lines


def check_buried(model: dict) -> tuple[int, list[dict]]:
    tree, start = model["data"]["tree"], RAY_START_M / model["unit"]
    there, lines = found_parts(model, "buried", lambda p: True)
    ways = []  # spread evenly over the half sphere around +Z
    for i in range(DIRECTIONS):
        z = (i + 0.5) / DIRECTIONS
        radius, angle = math.sqrt(1 - z * z), i * math.pi * (3 - math.sqrt(5))
        ways.append(Vector((radius * math.cos(angle), radius * math.sin(angle), z)))

    def escapes(point: Vector, normal: Vector) -> bool:
        turn = normal.to_track_quat("Z", "Y")
        return any(tree.ray_cast(point + normal * start, turn @ way)[0] is None for way in ways)

    for part, units in there:
        points = sample(surface(model["data"], units, part["closed"]))
        if not points:
            lines.append(result("buried", "not run", f"{part['name']} has no surface.", part=part["name"]))
            continue
        # An open sheet has no outer side, so both of its sides count.
        share = sum(escapes(p, n) or (not part["closed"] and escapes(p, -n)) for p, n in points) / len(points)
        value = f"{share:.0%} of points lead out"
        if share == 0:
            lines.append(result("buried", "problem", f"Nobody can ever see {part['name']}: it is inside "
                                "the rest of the model.", part=part["name"], value=value))
        elif share < BURIED_SHARE_WARNING:
            lines.append(result("buried", "warning", f"{part['name']} is almost completely inside the rest "
                                "of the model.", part=part["name"], value=value,
                                limit=f"{BURIED_SHARE_WARNING:.0%}"))
    return len(there), lines


def check_faces(model: dict) -> tuple[int, list[dict]]:
    data = model["data"]
    there, lines = found_parts(model, "faces", lambda p: p["closed"])
    for part, units in there:
        name, holes, wrong = part["name"], 0, False
        for unit in units:
            ways = {}  # edge -> the directions in which its faces run along it
            for t_object, face in dict.fromkeys((data["tri_object"][t], data["tri_face"][t]) for t in unit):
                corners = data["objects"][t_object]["faces"][face]
                for a, b in zip(corners, corners[1:] + corners[:1]):
                    ways.setdefault(frozenset((a, b)), []).append(a < b)
            holes += sum(len(w) == 1 for w in ways.values())
            wrong = wrong or any(len(w) == 2 and w[0] == w[1] for w in ways.values())
            wrong = wrong or signed_volume(data, unit) < 0
        if wrong:
            lines.append(result("faces", "problem", f"Some surfaces of {name} face inwards and can look "
                                "like holes.", part=name))
        elif holes:
            lines.append(result("faces", "warning", f"{name} should be closed and has a hole in it.",
                                part=name, value=f"{holes} open edges"))
    return len(there), lines


def check_scale(model: dict) -> tuple[int, list[dict]]:
    lines = []
    for record in model["data"]["objects"]:
        name, matrix = record["name"], record["matrix"].to_3x3()
        lengths = [matrix.col[i].length for i in range(3)]
        if matrix.determinant() < 0 and model["brief"]["use"] != "picture":
            lines.append(result("scale", "problem", f"{name} is mirrored by a negative scale, so it can "
                                "look inside out elsewhere.", part=name))
        elif max(lengths) - min(lengths) > UNEVEN_SCALE * max(lengths):
            lines.append(result("scale", "warning", f"{name} is scaled unevenly and the scale is not "
                                "applied.", part=name, value=", ".join(f"{v:.3f}" for v in lengths)))
    return len(model["data"]["objects"]), lines


def check_loose(model: dict) -> tuple[int, list[dict]]:
    data, lines = model["data"], []
    for record in data["objects"]:
        if record["object"].instance_type == "VERTS":  # its points are where the copies go
            continue
        uses = dict.fromkeys((frozenset(e) for e in record["edges"]), 0)
        for face in record["faces"]:
            for a, b in zip(face, face[1:] + face[:1]):
                uses[frozenset((a, b))] += 1
        areas = [0.0] * len(record["faces"])
        for t in record["tris"]:
            a, b, c = (data["verts"][v] for v in data["tris"][t])
            areas[data["tri_face"][t]] += (b - a).cross(c - a).length / 2
        found = {
            "loose points": len(record["verts"]) - len({v for edge in record["edges"] for v in edge}),
            "loose edges": sum(n == 0 for n in uses.values()),
            "faces without area": sum(a * model["unit"] ** 2 <= ZERO_AREA_M2 for a in areas),
            "edges with three or more faces": sum(n > 2 for n in uses.values()),
        }
        listed = ", ".join(f"{count} {what}" for what, count in found.items() if count)
        if listed:
            lines.append(result("loose", "warning", f"{record['name']} has stray geometry: {listed}.",
                                part=record["name"], value=listed))
    return len(data["objects"]), lines


def node_trees(tree):
    """The node tree and every group inside it."""
    yield tree
    for node in tree.nodes:
        if node.type == "GROUP" and node.node_tree:
            yield from node_trees(node.node_tree)


def pictures_behind(socket, seen: set):
    """The picture nodes that feed an input, the mixing factors left out."""
    for link in socket.links:
        node = link.from_node
        if node in seen:
            continue
        seen.add(node)
        if node.type == "TEX_IMAGE":
            yield node
        else:
            for entry in node.inputs:
                if entry.name not in ("Fac", "Factor"):
                    yield from pictures_behind(entry, seen)


def is_missing(image) -> bool:
    if image.source not in ("FILE", "TILED", "SEQUENCE", "MOVIE") or image.packed_file:
        return False
    path = bpy.path.abspath(image.filepath, library=image.library)
    paths = [path.replace("<UDIM>", str(t.number)) for t in image.tiles] if image.source == "TILED" else [path]
    return not all(Path(p).is_file() for p in paths)


def check_images(model: dict) -> tuple[int, list[dict]]:
    materials = dict.fromkeys(m for o in model["data"]["objects"] for m in o["materials"])
    lines = []
    for material in materials:
        for tree in node_trees(material.node_tree) if material.node_tree else ():
            for node in tree.nodes:
                image = node.image if node.type == "TEX_IMAGE" else None
                if image and any(out.is_linked for out in node.outputs) and is_missing(image):
                    lines.append(result("images", "problem", f"The picture file of {image.name}, used by "
                                        f"{material.name}, is missing.", part=material.name,
                                        value=image.filepath))
                if node.type != "BSDF_PRINCIPLED":
                    continue
                for socket, space in COLOUR_SPACES.items():
                    for texture in pictures_behind(node.inputs[socket], set()):
                        image = texture.image
                        if image and image.colorspace_settings.name != space:
                            lines.append(result(
                                "images", "warning", f"{image.name} feeds {socket} of {material.name} and "
                                f"should be read as {space}.", part=material.name,
                                value=image.colorspace_settings.name, limit=space))
    return 1, lines


def check_triangles(model: dict) -> tuple[int, list[dict]]:
    most, got = model["brief"]["triangles_max"], len(model["data"]["tris"])
    if most is None:
        return 0, []
    lines = []
    if got > most:
        lines.append(result("triangles", "warning", f"It has {got:,} triangles; the limit is {most:,}.",
                            value=str(got), limit=str(most)))
    return 1, lines


MEASUREMENTS = {
    "exists": check_exists, "count": check_count, "size": check_size, "contact": check_contact,
    "frame": check_frame, "hidden": check_hidden, "buried": check_buried, "faces": check_faces,
    "scale": check_scale, "loose": check_loose, "images": check_images, "triangles": check_triangles,
}


def plain(value):
    """A Blender value as JSON can hold it."""
    if isinstance(value, bool | int | str) or value is None:
        return value
    if isinstance(value, float):
        return round(value, 4)
    if hasattr(value, "name"):
        return value.name
    return [plain(v) for v in value]


def facts(data: dict, unit: float) -> dict:
    """Numbers about the asset that are reported and never judged."""
    objects = {}
    for record in data["objects"]:
        points = [data["verts"][v] for v in record["verts"]]
        low, high = bounds(points) if points else (Vector(), Vector())
        if record["name"] in objects:  # the same object again, as an instance
            entry = objects[record["name"]]
            entry["instances"] += 1
            entry["bounds_m"] = [[pick(a, plain(b * unit)) for a, b in zip(old, new)]
                                 for pick, old, new in zip((min, max), entry["bounds_m"], (low, high))]
        else:
            corners = [len(face) for face in record["faces"]]
            matrix = record["matrix"]
            entry = objects[record["name"]] = {
                "instances": 1,
                "triangles": len(record["tris"]),
                "tri_faces": corners.count(3),
                "quads": corners.count(4),
                "ngons": sum(n > 4 for n in corners),
                "modifiers": [{"name": m.name, "type": m.type,
                               **{key: plain(getattr(m, key)) for key in MODIFIER_VALUES.get(m.type, ())
                                  if hasattr(m, key)}}
                              for m in record["object"].modifiers],
                "scale": plain(matrix.to_scale()),
                "origin_m": plain(matrix.translation * unit),
                "materials": [m.name for m in record["materials"]],
                "uv_maps": record["uv_maps"],
                "bounds_m": [plain(low * unit), plain(high * unit)],
            }
        entry["size_m"] = [plain(b - a) for a, b in zip(*entry["bounds_m"])]
    return {
        "blender": bpy.app.version_string,
        "unit_scale": plain(unit),
        "objects": objects,
        "totals": {"objects": len(data["objects"]), "triangles": len(data["tris"])},
    }


def measure(scene, brief: dict) -> tuple[list[dict], dict, dict]:
    """Every measurement of the open file: the result lines, the facts, and the model they were made on."""
    data = collect(scene)
    unit = scene.unit_settings.scale_length
    camera, computed = main_camera(scene, data)
    model = {"data": data, "brief": brief, "scene": scene, "unit": unit, "camera": camera}
    results = []
    if computed:
        results.append(result("camera", "warning", "The scene has no camera, so the main view was computed: "
                              "from the front and to one side, looking down."))
    for check, run in MEASUREMENTS.items():
        try:
            judged, lines = run(model)
        except Exception as error:  # one broken check must not cost the others
            results.append(result(check, "not run", f"{type(error).__name__}: {error}"))
            continue
        results += {line["say"]: line for line in lines}.values()  # copies of one object say it once
        if judged and not any(line["state"] in ("problem", "warning") for line in lines):
            results.append(result(check, "pass", ""))
        elif not judged and not lines:
            results.append(result(check, "not run", "There was nothing to judge."))
    return results, facts(data, unit), model


# --- pictures ------------------------------------------------------------------------
# Everything here changes the scene in memory only; this script saves no .blend.

def file_part(name: str) -> str:
    """A part name as it can stand in a file name."""
    return re.sub(r"[^\w.-]+", "_", name)


def set_up_render(scene) -> None:
    settings = scene.render
    try:
        settings.engine = "BLENDER_EEVEE"
    except TypeError:  # Blender 4.2 to 4.5 name it this way
        settings.engine = "BLENDER_EEVEE_NEXT"
    settings.resolution_percentage = 100
    # The compositor can write files of its own, to wherever the scene says.
    settings.use_compositing = settings.use_sequencer = False
    settings.use_border = settings.use_stamp = settings.use_multiview = False
    if hasattr(settings.image_settings, "media_type"):
        settings.image_settings.media_type = "IMAGE"
    settings.image_settings.file_format = "PNG"
    settings.image_settings.color_mode = "RGB"
    settings.image_settings.color_depth = "8"


def add_light(scene) -> list[dict]:
    """A sun and a grey world when the scene has no light, and the line that says so."""
    instances = bpy.context.evaluated_depsgraph_get().object_instances
    if any(i.object.type == "LIGHT" and not i.object.original.hide_render for i in instances):
        return []
    sun = bpy.data.objects.new("Added sun", bpy.data.lights.new("Added sun", "SUN"))
    sun.data.energy = SUN_ENERGY
    sun.rotation_euler = Vector(SUN_FROM).to_track_quat("Z", "Y").to_euler()
    scene.collection.objects.link(sun)
    world = scene.world = bpy.data.worlds.new("Added world")
    if world.node_tree is None:
        world.use_nodes = True
    background = next(node for node in world.node_tree.nodes if node.type == "BACKGROUND")
    background.inputs["Color"].default_value = GREY_WORLD
    background.inputs["Strength"].default_value = 1
    return [result("light", "warning", "The scene has no light, so a sun and a grey surrounding were "
                   "added for the pictures only.")]


def view_camera(scene, points: list, way: Vector, distance: float, cut_front: bool):
    """A camera without perspective that looks back along "way" and frames the points.

    With cut_front, what stands nearer than the points is left out, so that a figure or a wall
    in Preview does not cover the asset.
    """
    low, high = bounds(points)
    centre = (low + high) / 2
    turn = way.to_track_quat("Z", "Y")
    local = [turn.inverted() @ (corner - centre) for corner in box_corners(low, high)]
    half_wide, half_tall, half_deep = (max(abs(corner[i]) for corner in local) for i in range(3))
    data = bpy.data.cameras.new("View")
    data.type = "ORTHO"
    # The scale is the width of the picture, which is wider than it is tall.
    data.ortho_scale = max(half_wide, half_tall * VIEW_SIZE[0] / VIEW_SIZE[1], 1e-6) * 2 * CAMERA_MARGIN
    near = distance * 0.001
    data.clip_start = max(distance - half_deep * CAMERA_MARGIN - near, near) if cut_front else near
    data.clip_end = distance * 4
    camera = bpy.data.objects.new("View", data)
    camera.location = centre + way * distance
    camera.rotation_euler = turn.to_euler()
    scene.collection.objects.link(camera)
    return camera


def closeup_direction(data: dict, units: list[list[int]], closed: bool, distance: float,
                      unit: float) -> Vector:
    """The direction, out of 26 around the part, from which most of the part can be seen."""
    tree, start = data["scene_tree"], RAY_START_M / unit
    points = sample(surface(data, units, closed))

    def score(way: Vector) -> tuple[int, float]:
        facing = []
        for point, normal in points:
            if not closed and normal.dot(way) < 0:
                normal = -normal  # an open sheet is seen from both sides
            if normal.dot(way) > 0 and tree.ray_cast(point + normal * start, way, distance)[0] is None:
                facing.append(normal.dot(way))
        return len(facing), sum(facing)  # on a tie, the larger picture of the part

    return max(WAYS_AROUND, key=score)


def render(scene, camera, size: tuple[int, int], path: Path) -> None:
    scene.camera = camera
    scene.render.resolution_x, scene.render.resolution_y = size
    bpy.ops.render.render()
    # save_render takes the path as it is; the render output path would read "#" and "{" as codes.
    bpy.data.images["Render Result"].save_render(str(path), scene=scene)
    if not path.is_file():
        raise RuntimeError(f"{path.name} was not written")


def check_brightness(path: Path) -> dict:
    """The share of the main picture that is almost white."""
    image = bpy.data.images.load(str(path))
    pixels = array("f", bytes(4 * len(image.pixels)))  # 4 bytes for each float
    image.pixels.foreach_get(pixels)
    step = image.channels
    share = sum(r > BRIGHT and g > BRIGHT for r, g in zip(pixels[0::step], pixels[1::step]))
    share /= len(pixels) // step
    bpy.data.images.remove(image)
    if share <= BRIGHT_SHARE_WARNING:
        return result("brightness", "pass", "")
    return result("brightness", "warning", f"{share:.1%} of the main picture is almost pure white, so "
                  "detail is lost there.", value=f"{share:.2%}", limit=f"{BRIGHT_SHARE_WARNING:.0%}")


def take_pictures(model: dict, brief: dict, folder: Path) -> tuple[list[str], list[dict]]:
    """Writes the pictures into the folder. Returns their names and the result lines."""
    scene, data = model["scene"], model["data"]
    settings, lines = scene.render, []
    tall = settings.resolution_y * settings.pixel_aspect_y / (settings.resolution_x * settings.pixel_aspect_x)
    points = data["verts"] or [Vector((-1, -1, -1)), Vector((1, 1, 1))]
    low, high = bounds(points)
    distance = 2 * max((high - low).length, 0.001)
    try:
        set_up_render(scene)
        lines += add_light(scene)
        settings.pixel_aspect_x = settings.pixel_aspect_y = 1
        render(scene, model["camera"], (MAIN_WIDTH, round(MAIN_WIDTH * tall)), folder / "1_main.png")
        names = ["1_main.png"]
        for number, (view, way) in enumerate(FIXED_VIEWS, start=2):
            names.append(f"{number}_{view}.png")
            camera = view_camera(scene, points, Vector(way), distance, cut_front=True)
            render(scene, camera, VIEW_SIZE, folder / names[-1])
        closeups = [part for part in brief["parts"] if part["closeup"]]
        for number, part in enumerate(closeups, start=len(names) + 1):
            units = part_units(data, part["name"])
            if not units:
                lines.append(result("pictures", "not run", f"{part['name']} was not found, so it has no "
                                    "close-up.", part=part["name"]))
                continue
            way = closeup_direction(data, units, part["closed"], distance, model["unit"])
            camera = view_camera(scene, points_of(data, [t for unit in units for t in unit]), way,
                                 distance, cut_front=False)
            names.append(f"{number}_close_{file_part(part['name'])}.png")
            render(scene, camera, VIEW_SIZE, folder / names[-1])
        brightness = check_brightness(folder / "1_main.png")
    except Exception as error:  # no graphics on this machine; the measurements still count
        why = f"The pictures could not be rendered: {error}"
        return [], lines + [result(check, "not run", why) for check in ("pictures", "brightness")]
    if not any(line["check"] == "pictures" for line in lines):
        lines.append(result("pictures", "pass", ""))
    return names, lines + [brightness]


# --- rounds --------------------------------------------------------------------------

def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_record(work: Path) -> list[dict]:
    """record.json, one entry for each run. A broken file stops the run rather than being written over."""
    path = work / "record.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def numbered(record: list[dict]) -> list[dict]:
    """The entries that count as a round."""
    return [entry for entry in record if entry["mode"] == "check" and isinstance(entry["round"], int)]


def round_of(record: list[dict], blend_hash: str) -> int:
    rounds = {entry["blend_hash"]: entry["round"] for entry in numbered(record)}
    return rounds.get(blend_hash) or max(rounds.values(), default=0) + 1


def fewest_problems(record: list[dict]) -> int:
    """The round with the fewest problems; on a tie, the later one."""
    latest = {entry["round"]: entry["problems"] for entry in numbered(record)}
    return min(latest, key=lambda number: (latest[number], -number))


def questions(brief: dict, names: list[str]) -> list[str]:
    """One screen line for each requirement that only the pictures, the facts, or the user can answer."""
    pictures = {}  # view -> picture, so that both "close_Lid" and "Lid" find a close-up
    for name in names:
        view = name.split("_", 1)[1].removesuffix(".png").lower()
        pictures[view] = name
        pictures.setdefault(view.removeprefix("close_"), name)
    lines, yours = [], []
    for item in brief["items"]:
        name, ask = item["id"], item["pass"]
        if item["check"] == "facts":
            lines.append(f'{name}: quote the line from "facts" in report.json that answers: {ask}')
        elif item["check"] == "user":
            yours.append(name)
        elif item["check"] == "picture":
            picture = pictures.get(file_part(item["view"]).lower())
            if picture:
                lines.append(f"{name}: open {picture}: {ask}")
            elif names:
                lines.append(f'{name}: no picture is called "{item["view"]}", open 1_main.png: {ask}')
            else:
                lines.append(f"{name}: cannot be judged, there are no pictures: {ask}")
    if lines:
        lines.insert(0, "Answer each of these in answers.json:")
    if yours:
        lines.append(f"Only you can judge: {', '.join(yours)}")
    return lines


def run_check(work: Path, stage: str | None) -> int:
    work = work.resolve()
    try:
        brief = load_brief(work)
        refusals = field_problems(brief) + part_problems(brief)
    except (OSError, ValueError) as error:
        refusals = [result("fields", "problem", f"brief.json cannot be read: {error}")]
    if refusals:
        report(refusals, work / "report.json", "fix brief.json, run brief, then run check again.")
        return EXIT_REFUSED

    record = load_record(work)
    blend = Path(bpy.data.filepath)
    blend_hash = file_hash(blend)
    number = stage or round_of(record, blend_hash)
    folder = work / "rounds" / str(number)
    folder.mkdir(parents=True, exist_ok=True)
    results, numbers, model = measure(bpy.context.scene, brief)
    names, lines = take_pictures(model, brief, folder)
    results += lines
    copy = folder / "asset.blend"
    if not (copy.exists() and copy.samefile(blend)):
        shutil.copyfile(blend, copy)

    states = {}
    for line in results:
        states[line["check"]] = max(line["state"], states.get(line["check"], "not run"), key=STATES.index)
    problems = sum(line["state"] == "problem" for line in results)
    record.append({"time": datetime.now().astimezone().isoformat(timespec="seconds"), "mode": "check",
                   "round": number, "blend_hash": blend_hash, "brief_hash": file_hash(work / "brief.json"),
                   "states": states, "problems": problems, "pictures": names})
    asks = [f"Pictures and report are in {folder}"]
    if stage:  # the blockout is judged by eye, on shape and size only
        next_step = ("fix the problems and run check --stage blockout again." if problems
                     else "show the main picture and ask whether shape and size fit.")
    else:
        asks += questions(brief, names)
        if problems and max(entry["round"] for entry in numbered(record)) >= ROUNDS:
            next_step = (f"stop repairing; hand over round {fewest_problems(record)}, "
                         "which has the fewest problems.")
        elif problems:
            next_step = "fix the problems and run check again."
        elif any(item["check"] in ("picture", "facts") for item in brief["items"]):
            next_step = f"write answers.json into the folder of round {number}, then run final."
        else:
            next_step = f"run final for round {number}."
    report(results, folder / "report.json", next_step,
           {"round": number, "pictures": names, "facts": numbers}, asks)
    write_json(work / "record.json", record)
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="check_asset.py")
    modes = parser.add_subparsers(dest="mode", required=True)
    for mode in ("brief", "check"):
        modes.add_parser(mode).add_argument("--dir", type=Path, required=True)
    modes.choices["check"].add_argument("--stage", choices=["blockout"])
    args = parser.parse_args(argv)
    return run_brief(args.dir) if args.mode == "brief" else run_check(args.dir, args.stage)


if __name__ == "__main__":
    sys.exit(main(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []))
