"""Cases for skills/3d-asset/check_asset.py. Started by run-asset-check.sh, inside Blender.

Each case builds a scene with one planted fault, or none, and runs the script on it the
way the command does: one new background Blender per step.
"""

import copy
import json
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import bpy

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
