"""Cases for skills/3d-asset/check_asset.py. Started by run-asset-check.sh, inside Blender.

Each case builds a scene with one planted fault, or none, and runs the script on it the
way the command does: one new background Blender per step.
"""

import copy
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector

SCRIPT = Path(__file__).resolve().parents[2] / "skills" / "3d-asset" / "check_asset.py"
BLENDER_FLAGS = ["--background", "--factory-startup", "--disable-autoexec",
                 "--offline-mode", "--python-exit-code", "1"]
RANK = {"not run": 0, "pass": 1, "warning": 2, "problem": 3}


@dataclass
class Step:
    """One run of the script.

    args starts with the mode; "{work}" in any of them becomes the work folder. The
    .blend file, --dir, and --out are added by mode, so they are left out. expect names
    the checks that must have a state other than "pass" or "not run".
    """
    args: list[str]
    exit: int = 0
    expect: dict[str, str] | None = None
    before: Callable[[Path], None] | None = None
    after: Callable[[Path], None] | None = None


def command(args: list[str], work: Path) -> list[str]:
    mode, *rest = [a.replace("{work}", str(work)) for a in args]
    blend = []
    if mode in ("check", "inspect"):
        blend = [str(work / "asset.blend")]
    elif mode == "final":
        blend = [str(work / "rounds" / rest[rest.index("--round") + 1] / "asset.blend")]
    if mode in ("brief", "check", "final") and "--dir" not in rest:
        rest += ["--dir", str(work)]
    if mode in ("inspect", "compare") and "--out" not in rest:
        rest += ["--out", str(work / mode)]
    return [bpy.app.binary_path, *BLENDER_FLAGS, *blend, "--python", str(SCRIPT), "--", mode, *rest]


def result_files(work: Path) -> dict[Path, int]:
    return {p: p.stat().st_mtime_ns
            for name in ("brief-report.json", "report.json") for p in work.rglob(name)}


def run_step(step: Step, work: Path) -> list[str]:
    if step.before:
        step.before(work)
    old = result_files(work)
    done = subprocess.run(command(step.args, work), capture_output=True, text=True)
    written = [p for p, time in result_files(work).items() if old.get(p) != time]

    errors = []
    if done.returncode != step.exit:
        errors.append(f"exit {done.returncode}, expected {step.exit}")
    states = {}
    for path in written:
        for line in json.loads(path.read_text(encoding="utf-8"))["results"]:
            check, state = line["check"], line["state"]
            if RANK[state] >= RANK[states.get(check, "not run")]:
                states[check] = state
    if step.expect is not None and not written:
        errors.append("no result file was written")
    elif written:
        expect = step.expect or {}
        for check in sorted(states.keys() | expect.keys()):
            got = states.get(check)
            if check in expect:
                if got != expect[check]:
                    errors.append(f"{check} is {got}, expected {expect[check]}")
            elif got not in ("pass", "not run"):
                errors.append(f"{check} is {got}, expected pass or not run")
    if errors:
        errors += (done.stdout + done.stderr).strip().splitlines()[-8:]
    elif step.after:
        step.after(work)
    return errors


def run_case(name: str, build: Callable[[], None] | None, brief: dict | None,
             steps: list[Step]) -> bool:
    """Runs the steps in order in one temporary work folder and prints PASS or FAIL."""
    errors = []
    try:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder).resolve()
            if build:
                build()
            bpy.ops.wm.save_as_mainfile(filepath=str(work / "asset.blend"))
            if brief is not None:
                (work / "brief.json").write_text(json.dumps(brief), encoding="utf-8")
            for step in steps:
                errors = run_step(step, work)
                if errors:
                    break
    except Exception:
        errors = traceback.format_exc().strip().splitlines()
    print(f"{'FAIL' if errors else 'PASS'}: {name}")
    for line in errors:
        print(f"    {line}")
    return not errors


# --- brief ---------------------------------------------------------------------------

CHEST = {
    "name": "treasure-chest",
    "request": "I need a treasure chest, it should open",
    "answers": [{"question": "What wood?", "answer": "Dark oak, please."}],
    "route": "make",
    "use": "game",
    "size_m": [0.8, None, None],
    "size_tolerance": 0.05,
    "triangles_max": 5000,
    "export": "treasure-chest.glb",
    "parts": [
        {"name": "Body", "count": 1, "on": "ground", "closed": True, "visible": True, "closeup": False},
        {"name": "Lid", "count": 1, "on": "Body", "closed": True, "visible": True, "closeup": True},
    ],
    "items": [
        {"id": "R1", "kind": "said", "source": "Treasure-CHEST", "need": "The object is a treasure chest",
         "check": "picture", "view": "main", "pass": "Does the main view show a chest with a lid?"},
        {"id": "R2", "kind": "said", "source": "it should open", "need": "The lid can turn",
         "check": "exists", "pass": "Parts Body and Lid both exist"},
        {"id": "R3", "kind": "said", "source": "dark oak", "need": "It is dark oak",
         "check": "user", "pass": "Is this the wood you meant?"},
        {"id": "R4", "kind": "assumed", "source": "R2", "need": "The lid turns at the back edge",
         "check": "facts", "pass": "Origin of Lid on the back top edge of Body, within 5 mm"},
        {"id": "R5", "kind": "assumed", "source": "none", "need": "It is for a game",
         "check": "export", "pass": "One GLB that opens again with the same size"},
    ],
}


def chest(change: Callable[[dict], object]) -> dict:
    brief = copy.deepcopy(CHEST)
    change(brief)
    return brief


def listed(words: str) -> Callable[[Path], None]:
    def after(work: Path) -> None:
        lines = json.loads((work / "brief-report.json").read_text(encoding="utf-8"))["results"]
        got = [line["value"] for line in lines if line["check"] == "coverage"]
        assert got == [words], f"leftover words {got}, expected {words!r}"
    return after


def refused(check: str) -> list[Step]:
    return [Step(["brief"], exit=3, expect={check: "problem"})]


# --- check ---------------------------------------------------------------------------

def mesh_object(name: str, verts, faces, location=(0, 0, 0), collection=None, edges=()):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([tuple(v) for v in verts], list(edges), faces)
    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    (collection or bpy.context.scene.collection).objects.link(obj)
    return obj


BOX_FACES = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]


def corners(size):
    x, y, z = (s / 2 for s in size)
    return [(-x, -y, -z), (x, -y, -z), (x, y, -z), (-x, y, -z),
            (-x, -y, z), (x, -y, z), (x, y, z), (-x, y, z)]


def box(name: str, size, at, faces=BOX_FACES, collection=None):
    """A box with its true size in the mesh, so that the object scale stays 1."""
    return mesh_object(name, corners(size), faces, at, collection)


def sphere(name: str, radius: float, at):
    mesh = bpy.data.meshes.new(name)
    made = bmesh.new()
    bmesh.ops.create_icosphere(made, subdivisions=3, radius=radius)
    made.to_mesh(mesh)
    made.free()
    obj = bpy.data.objects.new(name, mesh)
    obj.location = at
    bpy.context.scene.collection.objects.link(obj)
    return obj


def camera(at=(2.5, -3.5, 2.2), target=(0, 0, 0.4)):
    data = bpy.data.cameras.new("Camera")
    obj = bpy.data.objects.new("Camera", data)
    obj.location = at
    obj.rotation_euler = (Vector(target) - Vector(at)).to_track_quat("-Z", "Y").to_euler()
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.scene.camera = obj
    # And a sun, so that only the cases about light get the "no light" warning.
    sun = bpy.data.objects.new("Sun", bpy.data.lights.new("Sun", "SUN"))
    sun.rotation_euler = (0.7, 0, 0.5)
    bpy.context.scene.collection.objects.link(sun)


def material(obj, space: str = "", socket: str = "Base Color", path: str = ""):
    made = bpy.data.materials.new("Paint")
    if space:
        image = bpy.data.images.new("Wood", 4, 4)
        if path:
            image.source = "FILE"
            image.filepath = path
        else:
            image.pack()
        image.colorspace_settings.name = space
        nodes = made.node_tree.nodes
        texture = nodes.new("ShaderNodeTexImage")
        texture.image = image
        shader = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
        made.node_tree.links.new(texture.outputs["Color"], shader.inputs[socket])
    obj.data.materials.append(made)
    return made


def part(name: str, count: int = 1, on: str | None = None, closed: bool = True, visible: bool = True) -> dict:
    return {"name": name, "count": count, "on": on, "closed": closed, "visible": visible, "closeup": False}


def asset(*parts: dict, size=(None, None, None), use: str = "game", triangles: int | None = 5000) -> dict:
    return {
        "name": "thing", "request": "a thing", "answers": [], "route": "make", "use": use,
        "size_m": list(size), "size_tolerance": 0.05, "triangles_max": triangles, "export": "thing.glb",
        "parts": list(parts),
        "items": [{"id": "R1", "kind": "said", "source": "thing", "need": "A thing",
                   "check": "exists", "pass": "It exists"}],
    }


LEGS = [(x, y) for x in (-0.55, 0.55) for y in (-0.35, 0.35)]


def table(legs: int = 4, lift: float = 0) -> None:
    """1.2 x 0.8 x 0.75 m. The first leg can stop short of the ground by 'lift' metres."""
    camera()
    box("Top", (1.2, 0.8, 0.05), (0, 0, 0.725))
    for i, (x, y) in enumerate(LEGS[:legs]):
        short = lift if i == 0 else 0
        box("Leg", (0.08, 0.08, 0.7 - short), (x, y, 0.35 + short / 2))


TABLE = asset(part("Top", on="Leg"), part("Leg", 4, on="ground"), size=(1.2, 0.8, 0.75))


def table_with_preview() -> None:
    table()
    preview = bpy.data.collections.new("Preview")
    bpy.context.scene.collection.children.link(preview)
    box("Ground", (20, 20, 0.1), (0, 0, -0.05), collection=preview)
    box("Figure", (0.4, 0.3, 1.75), (1.5, 0.5, 1.9), collection=preview)


def report_of(work: Path, number: int | str = 1) -> dict:
    return json.loads((work / "rounds" / str(number) / "report.json").read_text(encoding="utf-8"))


def table_report(work: Path) -> None:
    report = report_of(work)
    passed = {line["check"] for line in report["results"] if line["state"] == "pass"}
    wanted = {"exists", "count", "size", "contact", "frame", "hidden", "buried", "faces", "scale",
              "loose", "images", "triangles", "pictures", "brightness"}
    assert passed == wanted, f"not passed: {wanted - passed}"
    facts = report["facts"]
    leg = facts["objects"]["Leg"]
    got = tuple(leg[key] for key in ("triangles", "tri_faces", "quads", "ngons", "uv_maps"))
    assert got == (12, 0, 6, 0, 0), leg
    assert [round(v, 2) for v in leg["size_m"]] == [0.08, 0.08, 0.7], leg
    assert facts["totals"]["objects"] == 5 and facts["totals"]["triangles"] == 60, facts["totals"]
    assert facts["blender"] == bpy.app.version_string and facts["unit_scale"] == 1.0, facts


def two_balls() -> None:
    camera()
    sphere("Shell", 0.5, (0, 0, 0.5))
    sphere("Core", 0.1, (0, 0, 0.5))


def joined_balls() -> None:
    camera()
    meshes = bmesh.new()
    for radius in (0.5, 0.1):
        bmesh.ops.create_icosphere(meshes, subdivisions=3, radius=radius)
    mesh = bpy.data.meshes.new("Balls")
    meshes.to_mesh(mesh)
    meshes.free()
    obj = bpy.data.objects.new("Balls", mesh)
    obj.location = (0, 0, 0.5)
    bpy.context.scene.collection.objects.link(obj)
    half = len(mesh.vertices) // 2
    obj.vertex_groups.new(name="Shell").add(list(range(half)), 1, "REPLACE")
    obj.vertex_groups.new(name="Core").add(list(range(half, 2 * half)), 1, "REPLACE")


BALLS = asset(part("Shell"), part("Core"))


def cube(faces=BOX_FACES, size=(1, 1, 1), at=(0, 0, 0.5)) -> Callable[[], None]:
    def build() -> None:
        camera()
        box("Cube", size, at, faces)
    return build


CUBE = asset(part("Cube", on="ground"))


def mirrored() -> None:
    cube()()
    bpy.data.objects["Cube"].scale = (1, 1, -1)


def behind() -> None:
    camera(at=(0, -5, 0.5), target=(0, 0, 0.5))
    box("Wall", (1, 0.2, 1), (0, 0, 0.5))
    box("Cube", (0.2, 0.2, 0.2), (0, 1, 0.3))


def missing_picture() -> None:
    cube()()
    material(bpy.data.objects["Cube"], "sRGB", path="//no-such-picture.png")


def bait() -> None:
    camera()
    lower = box("Lower", (0.5, 0.5, 0.3), (0, 0, 0.15))
    upper = box("Upper", (0.3, 0.3, 0.3), (0, 0, 0.45))
    shared = material(lower, "sRGB")
    upper.data.materials.append(shared)
    mesh_object("Leaf", [(0, 0, 0), (0.3, 0, 0), (0.3, 0, 0.2), (0, 0, 0.2)], [(0, 1, 2, 3)], (0.4, -0.3, 0))


BAIT = asset(part("Lower", on="ground"), part("Upper", on="Lower"), part("Leaf", on="ground", closed=False))


def bevelled_bait() -> None:
    bait()
    bevel = bpy.data.objects["Upper"].modifiers.new("Bevel", "BEVEL")
    bevel.width, bevel.segments = 0.01, 2


def bevel_in_facts(work: Path) -> None:
    got = report_of(work)["facts"]["objects"]["Upper"]["modifiers"]
    assert got == [{"name": "Bevel", "type": "BEVEL", "width": 0.01, "segments": 2}], got


def behind_flat() -> None:
    """As "behind", seen through a camera without perspective."""
    behind()
    bpy.context.scene.camera.data.type = "ORTHO"
    bpy.context.scene.camera.data.ortho_scale = 2


def faults_that_warn() -> None:
    camera()
    box("Base", (1, 1, 0.4), (0, 0, 0.2))
    # Sunk: 0.3 of its 0.4 m are inside Base.
    box("Knob", (0.2, 0.2, 0.4), (-0.3, -0.3, 0.3))
    # Uneven scale, and no top face.
    open_top = [f for f in BOX_FACES if f != (4, 5, 6, 7)]
    box("Cup", (0.2, 0.2, 0.2), (0.25, -0.2, 0.55), open_top).scale = (1, 1, 1.5)
    mesh_object("Dirt", [(0, 0, 0), (0, 0, 0.1), (0.1, 0, 0)], [], (0, 0.3, 0.4), edges=[(0, 1)])
    material(bpy.data.objects["Base"], "Non-Color")
    material(bpy.data.objects["Knob"], "sRGB", "Roughness")


WARNED = asset(part("Base", on="ground"), part("Knob", on="Base"), part("Cup", on="Base"), triangles=10)


def lines_of(check: str, state: str, parts: list[str]) -> Callable[[Path], None]:
    def after(work: Path) -> None:
        got = sorted(line["part"] for line in report_of(work)["results"]
                     if line["check"] == check and line["state"] == state)
        assert got == parts, f"{check} {state} names {got}, expected {parts}"
    return after


def instanced_legs() -> None:
    """Four legs made by instancing one object on four points, so only one real object."""
    camera()
    box("Top", (1.2, 0.8, 0.05), (0, 0, 0.725))
    points = mesh_object("Points", [(x, y, 0.35) for x, y in LEGS], [])
    box("Leg", (0.08, 0.08, 0.7), (0, 0, 0)).parent = points
    points.instance_type = "VERTS"


def load_script():
    spec = importlib.util.spec_from_file_location("check_asset", SCRIPT)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    return script


def check_that_raises() -> None:
    script = load_script()
    box("Cube", (1, 1, 1), (0, 0, 0.5))

    def broken(*_):
        raise RuntimeError("no such thing")

    script.MEASUREMENTS["size"] = broken
    states = {line["check"]: (line["state"], line["say"])
              for line in script.measure(bpy.context.scene, CUBE)[0]}
    assert states["size"][0] == "not run" and "no such thing" in states["size"][1], states["size"]
    assert states["exists"][0] == "pass", states["exists"]


# --- pictures and rounds -------------------------------------------------------------

def closeups(brief: dict, *names: str) -> dict:
    brief = copy.deepcopy(brief)
    for entry in brief["parts"]:
        entry["closeup"] = entry["name"] in names
    return brief


def table_without_light() -> None:
    table()
    bpy.data.objects.remove(bpy.data.objects["Sun"])


def remember(work: Path) -> None:
    shutil.copyfile(work / "asset.blend", work / "first.blend")


PICTURES = ["1_main.png", "2_front.png", "3_right.png", "4_back.png", "5_left.png", "6_top.png",
            "7_close_Top.png", "8_close_Leg.png"]


def pictures_taken(work: Path) -> None:
    folder = work / "rounds" / "1"
    assert sorted(p.name for p in folder.glob("*.png")) == PICTURES, list(folder.iterdir())
    assert report_of(work)["pictures"] == PICTURES, report_of(work)["pictures"]
    for name in PICTURES:
        image = bpy.data.images.load(str(folder / name))
        # The scene is 1920 by 1080, and the main picture keeps that proportion.
        wanted = (1280, 720) if name == "1_main.png" else (1024, 768)
        assert tuple(image.size) == wanted, f"{name} is {tuple(image.size)}"
        pixels = list(image.pixels)
        colours = {round(v, 2) for v in pixels[::image.channels]}
        assert len(colours) > 1, f"{name} shows one flat colour"
        bpy.data.images.remove(image)
    assert (work / "asset.blend").read_bytes() == (work / "first.blend").read_bytes()
    assert (folder / "asset.blend").read_bytes() == (work / "first.blend").read_bytes()


def glowing(colour: float, strength: float) -> Callable[[], None]:
    def build() -> None:
        camera(at=(0, 0, 3), target=(0, 0, 0))
        plane = mesh_object("Plane", [(-0.5, -0.5, 0), (0.5, -0.5, 0), (0.5, 0.5, 0), (-0.5, 0.5, 0)],
                            [(0, 1, 2, 3)])
        made = bpy.data.materials.new("Glow")
        nodes = made.node_tree.nodes
        emission = nodes.new("ShaderNodeEmission")
        emission.inputs["Color"].default_value = (colour, colour, colour, 1)
        emission.inputs["Strength"].default_value = strength
        output = next(n for n in nodes if n.type == "OUTPUT_MATERIAL")
        made.node_tree.links.new(emission.outputs["Emission"], output.inputs["Surface"])
        plane.data.materials.append(made)
    return build


PLANE = asset(part("Plane", closed=False))


def rounds_are(*wanted: int | str) -> Callable[[Path], None]:
    def after(work: Path) -> None:
        record = json.loads((work / "record.json").read_text(encoding="utf-8"))
        assert [entry["round"] for entry in record] == list(wanted), record
        folders = sorted(p.name for p in (work / "rounds").iterdir())
        assert folders == sorted({str(n) for n in wanted}), folders
        for number in set(wanted):
            saved = {p.name for p in (work / "rounds" / str(number)).iterdir()}
            assert {"asset.blend", "report.json", "1_main.png"} <= saved, saved
        assert set(record[-1]) >= {"time", "mode", "blend_hash", "brief_hash", "states", "pictures"}
        assert record[-1]["states"]["exists"] == "pass", record[-1]["states"]
    return after


def changed(change: Callable[[], None]) -> Callable[[Path], None]:
    def before(work: Path) -> None:
        bpy.ops.wm.open_mainfile(filepath=str(work / "asset.blend"))
        change()
        bpy.ops.wm.save_as_mainfile(filepath=str(work / "asset.blend"))
    return before


def move(name: str, x: float = 0, z: float = 0) -> Callable[[], None]:
    def change() -> None:
        obj = bpy.data.objects[name]
        obj.location.x += x
        obj.location.z += z
    return change


def first_again(work: Path) -> None:
    shutil.copyfile(work / "first.blend", work / "asset.blend")


ROUND_STEPS = [
    Step(["check"], before=remember, after=rounds_are(1)),
    Step(["check"], after=rounds_are(1, 1)),
    Step(["check"], before=changed(move("Cube", x=0.01)), after=rounds_are(1, 1, 2)),
    Step(["check"], before=first_again, after=rounds_are(1, 1, 2, 1)),
    Step(["check", "--stage", "blockout"], before=changed(move("Cube", x=0.02)),
         after=rounds_are(1, 1, 2, 1, "blockout")),
]


def screen(*wanted: str) -> Callable[[Path], None]:
    """Runs check once more on the same file and looks for the lines in what it prints."""
    def after(work: Path) -> None:
        done = subprocess.run(command(["check"], work), capture_output=True, text=True)
        lines = done.stdout.splitlines()
        for start in wanted:
            assert any(line.startswith(start) for line in lines), f"no line {start!r} in {lines}"
    return after


# One problem in round 1 (a floating leg), two in rounds 2 and 3 (and a missing one).
def lift_leg() -> None:
    bpy.data.objects["Leg"].location.z += 0.05


def drop_a_leg() -> None:
    bpy.data.objects.remove(bpy.data.objects["Leg.003"])


THREE_ROUNDS = [
    Step(["check"], expect={"contact": "problem"}, before=changed(lift_leg),
         after=screen("Next: fix the problems")),
    Step(["check"], expect={"contact": "problem", "count": "problem"}, before=changed(drop_a_leg)),
    Step(["check"], expect={"contact": "problem", "count": "problem"}, before=changed(move("Top", x=0.01)),
         after=screen("Next: stop repairing; hand over round 1,")),
]


def judged_items() -> dict:
    brief = closeups(TABLE, "Leg")
    brief["items"] += [
        {"id": "R2", "kind": "assumed", "source": "R1", "need": "It looks like a table", "check": "picture",
         "view": "main", "pass": "Is it a table?"},
        {"id": "R3", "kind": "assumed", "source": "R1", "need": "The top is thin", "check": "facts",
         "pass": "Top is under 0.1 m high"},
        {"id": "R4", "kind": "assumed", "source": "R1", "need": "The top is flat", "check": "picture",
         "view": "Leg", "pass": "Is the leg straight?"},
        {"id": "R5", "kind": "taste", "source": "R1", "need": "It looks nice", "check": "user",
         "pass": "Do you like it?"},
    ]
    return brief


def closeup_from_the_open_side() -> None:
    """A wall right in front of a box: the close-up has to look from behind it."""
    script = load_script()
    box("Cube", (0.4, 0.4, 0.4), (0, 0, 0.2))
    box("Wall", (2, 0.1, 2), (0, -0.3, 1))
    box("Ground", (10, 10, 0.1), (0, 0, -0.05))
    data = script.collect(bpy.context.scene)
    way = script.closeup_direction(data, script.part_units(data, "Cube"), True, 10, 1.0)  # distance, unit
    assert way.y > 0 and way.z > 0, way


def no_rendering() -> None:
    script = load_script()
    camera()
    box("Cube", (1, 1, 1), (0, 0, 0.5))

    def broken(*_):
        raise RuntimeError("no graphics here")

    script.render = broken
    model = script.measure(bpy.context.scene, CUBE)[2]
    with tempfile.TemporaryDirectory() as folder:
        names, lines = script.take_pictures(model, CUBE, Path(folder))
    states = {line["check"]: line["state"] for line in lines}
    assert names == [] and states == {"pictures": "not run", "brightness": "not run"}, (names, lines)


def shown_text() -> None:
    """A cube with a text in front of it, both in the picture."""
    cube()()
    text = bpy.data.curves.new("Label", "FONT")
    text.body, text.size, text.extrude = "AB", 0.3, 0.02
    obj = bpy.data.objects.new("Label", text)
    obj.location, obj.rotation_euler = (-0.3, -0.7, 0.3), (1.5708, 0, 0)
    bpy.context.scene.collection.objects.link(obj)


def text_counted_once(work: Path) -> None:
    facts = report_of(work)["facts"]
    assert facts["objects"]["Label"]["instances"] == 1 and facts["totals"]["objects"] == 2, facts


def checked(build: Callable[[], None], brief: dict, expect: dict[str, str],
            after: Callable[[Path], None] | None = None) -> tuple:
    return build, brief, [Step(["check"], expect=expect, after=after)]


CHECK_CASES = [
    ("check-clean-table", *checked(table_with_preview, TABLE, {}, table_report)),
    ("check-buried-object", *checked(two_balls, BALLS, {"buried": "problem", "hidden": "problem"},
                                     lines_of("buried", "problem", ["Core"]))),
    ("check-buried-group", *checked(joined_balls, BALLS, {"buried": "problem", "hidden": "problem"},
                                    lines_of("buried", "problem", ["Core"]))),
    ("check-clean-cube", *checked(cube(), CUBE, {})),
    ("check-cut-by-frame", *checked(cube(at=(1.7, 0, 0.5)), CUBE, {"frame": "problem"})),
    ("check-behind", *checked(behind, asset(part("Wall", on="ground"), part("Cube")),
                              {"hidden": "problem"}, lines_of("hidden", "problem", ["Cube"]))),
    ("check-leg-floating", *checked(lambda: table(lift=0.05), TABLE, {"contact": "problem"},
                                    lines_of("contact", "problem", ["Leg"]))),
    ("check-face-flipped", *checked(cube([BOX_FACES[0][::-1], *BOX_FACES[1:]]), CUBE, {"faces": "problem"})),
    ("check-inside-out", *checked(cube([f[::-1] for f in BOX_FACES]), CUBE, {"faces": "problem"})),
    ("check-mirrored", *checked(mirrored, CUBE, {"scale": "problem"})),
    ("check-mirrored-picture", *checked(mirrored, asset(part("Cube", on="ground"), use="picture"), {})),
    ("check-half-size", *checked(cube(size=(0.5, 0.5, 0.5), at=(0, 0, 0.25)),
                                 asset(part("Cube", on="ground"), size=(1, 1, 1)), {"size": "problem"})),
    ("check-missing-picture", *checked(missing_picture, CUBE, {"images": "problem"})),
    ("check-three-legs", *checked(lambda: table(legs=3), TABLE, {"count": "problem"})),
    ("check-missing-part", *checked(cube(), asset(part("Cube", on="ground"), part("Lid", on="Cube")),
                                    {"exists": "problem"}, lines_of("exists", "problem", ["Lid"]))),
    ("check-instanced-legs", *checked(instanced_legs, TABLE, {})),
    ("check-bait", *checked(bevelled_bait, BAIT, {}, bevel_in_facts)),
    ("check-behind-ortho", *checked(behind_flat, asset(part("Wall", on="ground"), part("Cube")),
                                    {"hidden": "problem"}, lines_of("hidden", "problem", ["Cube"]))),
    ("check-empty-scene", *checked(None, CUBE, {"exists": "problem", "camera": "warning",
                                                 "light": "warning"})),
    ("check-warnings", *checked(faults_that_warn, WARNED,
                                {"contact": "warning", "faces": "warning", "scale": "warning",
                                 "loose": "warning", "images": "warning", "triangles": "warning"})),
    ("check-no-camera", *checked(lambda: box("Cube", (1, 1, 1), (0, 0, 0.5)), CUBE,
                                 {"camera": "warning", "light": "warning"})),
    ("check-pictures", table_without_light, closeups(TABLE, "Top", "Leg"),
     [Step(["check"], expect={"light": "warning"}, before=remember, after=pictures_taken)]),
    ("check-overexposed", *checked(glowing(1, 100), PLANE, {"brightness": "warning"})),
    ("check-grey-plane", *checked(glowing(0.3, 1), PLANE, {})),
    ("check-rounds", cube(), CUBE, ROUND_STEPS),
    ("check-three-rounds", table, TABLE, THREE_ROUNDS),
    ("check-screen", table, judged_items(),
     [Step(["check"], expect={}, after=screen(
         "R2: open 1_main.png", "R3: quote", "R4: open 7_close_Leg.png", "Only you can judge: R5",
         "Next: write answers.json"))]),
    ("check-closeup-direction", closeup_from_the_open_side, None, []),
    ("check-no-rendering", no_rendering, None, []),
    ("check-brief-broken", cube(), {"name": "thing"}, [Step(["check"], exit=3, expect={"fields": "problem"})]),
    ("check-that-raises", check_that_raises, None, []),
    ("check-text-once", *checked(shown_text, asset(part("Cube", on="ground"), part("Label", closed=False)), {},
                                 text_counted_once)),
]


CASES = [
    ("brief-sound", None, CHEST, [Step(["brief"], expect={})]),
    ("brief-words-not-said", None,
     chest(lambda b: b["items"][1].update(source="it should close")),
     # The wrong quote covers nothing, so "open" is listed too.
     [Step(["brief"], exit=3, expect={"quotes": "problem", "coverage": "warning"})]),
    ("brief-assumed-from-nothing", None,
     chest(lambda b: b["items"][3].update(source="R9")), refused("quotes")),
    ("brief-item-without-pass", None,
     chest(lambda b: b["items"][1].pop("pass")), refused("fields")),
    ("brief-unknown-check", None,
     chest(lambda b: b["items"][1].update(check="looks")), refused("fields")),
    ("brief-picture-without-view", None,
     chest(lambda b: b["items"][0].pop("view")), refused("fields")),
    ("brief-export-is-a-path", None,
     chest(lambda b: b.update(export="../chest.glb")), refused("fields")),
    ("brief-part-on-nothing", None,
     chest(lambda b: b["parts"][1].update(on="Box")), refused("parts")),
    ("brief-word-not-quoted", None,
     chest(lambda b: b.update(request="I need a treasure chest with brass corners, it should open")),
     [Step(["brief"], expect={"coverage": "warning"}, after=listed("brass, corners"))]),
    ("brief-missing", None, None, refused("fields")),
    *CHECK_CASES,
]


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1:]
    cases = [c for c in CASES if not argv or c[0] in argv[1:]]
    if (argv and argv[0] != "--only") or not cases:
        sys.exit(f"No case to run for: {' '.join(argv)}")
    passed = [run_case(*case) for case in cases]
    print(f"{sum(passed)} of {len(passed)} cases passed")
    sys.exit(0 if all(passed) else 1)


if __name__ == "__main__":
    main()
