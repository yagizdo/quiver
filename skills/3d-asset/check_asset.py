"""Checks an asset for /quiver:3d-asset. Runs inside Blender:

    blender --background ... --python check_asset.py -- brief --dir <work folder>

Exit 0: ran, read the result file. Exit 3: refused, the last lines say what is missing.
Exit 1: the script itself failed.
"""

import argparse
import json
import math
import re
import sys
import unicodedata
from pathlib import Path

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


def result(check: str, state: str, say: str, part: str = "", value: str = "", limit: str = "") -> dict:
    """One result line, as report.json and the screen show it."""
    return {"check": check, "state": state, "part": part, "value": value, "limit": limit, "say": say}


def report(results: list[dict], path: Path, next_step: str) -> None:
    path.write_text(json.dumps({"results": results}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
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


def run_brief(work: Path) -> int:
    try:
        brief = json.loads((work / "brief.json").read_text(encoding="utf-8"))
        if not isinstance(brief, dict):
            raise ValueError("the file does not hold one object")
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


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="check_asset.py")
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("brief").add_argument("--dir", type=Path, required=True)
    args = parser.parse_args(argv)
    return run_brief(args.dir)


if __name__ == "__main__":
    sys.exit(main(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []))
