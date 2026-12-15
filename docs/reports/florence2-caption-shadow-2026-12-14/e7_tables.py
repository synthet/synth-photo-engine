"""Print the E7 report tables from e7_results.json (standard library only).

Usage: python e7_tables.py e7_results.json
"""
from __future__ import annotations

import json
import re
import sys

ARMS = [("blip_base", "BLIP-base (production)"), ("f2_caption", "Florence-2-base <CAPTION>"),
        ("f2_detailed", "Florence-2-base <DETAILED_CAPTION>")]
SEAGULL = re.compile(r"\bseagulls?\b", re.I)  # post-hoc: missed by the pre-registered \bgull\b


def main() -> None:
    d = json.load(open(sys.argv[1], encoding="utf-8"))
    rows = d["images"]
    birds = [r for r in rows if r["has_bird"]]
    print(f"images {d['n_images']}, bird {len(birds)}, non-bird {d['n_images'] - len(birds)}, "
          f"word list sha256 {d['word_list_sha256'][:12]}, load_s {d['load_s']}, peak_alloc_mb {d['peak_alloc_mb']}")
    print("\n| Captioner | Bird images mentioning a bird | Non-bird images mentioning a bird | "
          "Bird images naming a type | Mean words | GPU ms median / p95 |")
    print("|---|---|---|---|---|---|")
    for arm, label in ARMS:
        s = d["summary"][arm]
        print(f"| {label} | {s['bird_images_mentioning_bird']}/{s['bird_images']} | "
              f"{s['non_bird_images_mentioning_bird']}/{s['non_bird_images']} | "
              f"{s['bird_images_naming_a_type']}/{s['bird_images']} | {s['mean_words']} | "
              f"{s['ms_median']} / {s['ms_p95']} |")

    print("\nNon-bird images counted as mentioning a bird:")
    for arm, _ in ARMS:
        print(f"- {arm}: " + ", ".join(r["id"] for r in rows if not r["has_bird"] and r[arm]["mentions_bird"]))
    print("Bird images not mentioning a bird:")
    for arm, _ in ARMS:
        print(f"- {arm}: " + ", ".join(r["id"] for r in birds if not r[arm]["mentions_bird"]))

    print("\nPost-hoc (seagull added): bird images naming a type: " + ", ".join(
        f"{arm} {sum(bool(r[arm]['bird_types']) or bool(SEAGULL.search(r[arm]['text'])) for r in birds)}"
        for arm, _ in ARMS))

    print("\n| Image | Type named in the detailed caption | Owner: correct / wrong / vague |")
    print("|---|---|---|")
    for r in birds:
        types = list(r["f2_detailed"]["bird_types"])
        if SEAGULL.search(r["f2_detailed"]["text"]):
            types.append("seagull (post-hoc)")
        if types:
            print(f"| {r['id']} | {', '.join(types)} | |")


if __name__ == "__main__":
    main()
