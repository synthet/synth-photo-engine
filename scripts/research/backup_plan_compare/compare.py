"""Differences between two plans from plans.ts (af-wipho). No GPU, no database.

    python scripts/research/backup_plan_compare/compare.py --dir <frozen> --base stored --new formula
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def compare(folder: Path, base_name: str, new_name: str) -> dict:
    photos = {p["id"]: p for p in json.loads((folder / "photos.json").read_text(encoding="utf-8"))}
    picks = {r["id"] for r in json.loads((folder / "db.json").read_text())
             if r["pick"] == 1 or ((r["pick"] or 0) == 0 and r["label"] in ("Green", "Blue", "Purple"))}
    flagged = {r["id"] for r in json.loads((folder / "db.json").read_text()) if r["pick"] == 1}
    edited = {e[0] for e in json.loads((folder / "edits.json").read_text())}
    base, new = (json.loads((folder / f"plan-{n}.json").read_text()) for n in (base_name, new_name))

    def size(ids) -> dict:
        ids = list(ids)
        return {"photos": len(ids), "gib": round(sum(photos[i]["sourceSize"] + photos[i]["sourceXmpSize"] for i in ids) / 2**30, 2)}

    was, now = ({int(i): t for i, t in plan["tiers"].items()} for plan in (base, new))
    left = {i for i in was if was[i] == "mirror" != now[i]}
    entered = {i for i in was if now[i] == "mirror" != was[i]}
    moved = {i for i in was if was[i] != now[i] and was[i].startswith("drive") and now[i].startswith("drive")}
    stacks = {photos[i]["stackId"] for i in left | entered}
    result = {"mirrored_before": size(i for i in was if was[i] == "mirror"), "left_mirror": size(left),
              "entered_mirror": size(entered), "stacks_with_mirror_change": len(stacks),
              "single_copy_photos": size(i for i in was if was[i].startswith("drive")), "single_copy_changed_drive": size(moved),
              "flagged_pick_left_mirror": len(left & flagged), "pick_or_label_left_mirror": len(left & picks),
              "hand_edited_left_mirror": sorted(left & edited), "drives": {}}
    copies_was, copies_now = ({i: 0 for i in photos} for _ in range(2))
    for a, b in zip(base["drives"], new["drives"], strict=True):
        for held, count in ((a["held"], copies_was), (b["held"], copies_now)):
            for i in held:
                count[i] += 1
        keys = {}
        for key in ("copies", "removals", "omitted", "omittedWanted"):
            x, y = set(a[key]), set(b[key])
            keys[key] = {"base": size(x), "new": size(y), "only_new": size(y - x), "only_base": size(x - y)}
        result["drives"][a["name"]] = keys | {"held_only_new": size(set(b["held"]) - set(a["held"])),
                                              "held_only_base": size(set(a["held"]) - set(b["held"]))}
    fewer = {i for i in photos if copies_now[i] < copies_was[i]}
    result["copies_after_next_backup"] = {
        "base": {n: sum(c == n and was[i] != "rejected" for i, c in copies_was.items()) for n in range(4)},
        "new": {n: sum(c == n and now[i] != "rejected" for i, c in copies_now.items()) for n in range(4)},
        "photos_with_fewer_copies": size(fewer), "flagged_picks_with_fewer_copies": len(fewer & flagged),
        "hand_edited_with_fewer_copies": sorted(fewer & edited),
        "left_with_no_copy": size(i for i in fewer if copies_now[i] == 0 and now[i] != "rejected")}
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    ap.add_argument("--dir", type=Path, required=True)
    ap.add_argument("--base", default="stored")
    ap.add_argument("--new", required=True)
    args = ap.parse_args()
    print(json.dumps(compare(args.dir, args.base, args.new), indent=1))


if __name__ == "__main__":
    main()
