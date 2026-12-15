"""E7 (#421): Florence-2-base caption shadow trial against BLIP-base.

Captions every image of a labelled set with three captioners and times each on the GPU:
  * blip_base   - Salesforce/blip-image-captioning-base with the production generate settings
                  (modules/tagging.py: num_beams=3, repetition_penalty=1.5, no_repeat_ngram_size=2,
                  max_new_tokens=50), fp32.
  * f2_caption  - florence-community/Florence-2-base, task <CAPTION>, num_beams=3, fp32.
  * f2_detailed - the same model, task <DETAILED_CAPTION>.

Nothing is written to the database, image descriptions or XMP. The word lists below were fixed
before the run; their SHA-256 is stored in the result so they can't be tuned afterwards.

Usage (gpu-shell):
  python e7_caption_shadow.py --data-dir <field_eye_v1> --out <result.json>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
import time
from pathlib import Path

GENERIC = ["bird", "birds"]
BIRD_TYPES = sorted(set("""
anhinga albatross avocet bittern blackbird bluebird bobwhite bunting buzzard cardinal catbird
chickadee chicken cockatoo condor coot cormorant cowbird crane creeper crow cuckoo curlew dove
duck dunlin eagle egret falcon finch flamingo flicker flycatcher gallinule gannet gnatcatcher
goldfinch goose grackle grebe grosbeak grouse gull harrier hawk heron hen hummingbird ibis jay
junco kestrel killdeer kingbird kingfisher kinglet kite kiwi lark limpkin loon magpie mallard
meadowlark merganser merlin mockingbird moorhen nighthawk nuthatch oriole osprey ostrich
owl parakeet parrot partridge peacock pelican penguin pheasant phoebe pigeon pipit plover puffin
quail raven redstart roadrunner robin rooster sanderling sandpiper shrike skimmer snipe
sparrow spoonbill starling stilt stork swallow swan tanager teal tern thrasher thrush
titmouse towhee turkey vireo vulture wagtail warbler waxwing woodpecker wren yellowlegs
""".split()))
LIST_SHA256 = hashlib.sha256(json.dumps({"generic": GENERIC, "types": BIRD_TYPES}).encode()).hexdigest()

_TYPE_RE = re.compile(r"\b(" + "|".join(BIRD_TYPES) + r")(e?s)?\b", re.I)
_GENERIC_RE = re.compile(r"\bbirds?\b", re.I)


def bird_types(text: str) -> list[str]:
    return sorted({m.group(1).lower() for m in _TYPE_RE.finditer(text)})


def mentions_bird(text: str) -> bool:
    return bool(_GENERIC_RE.search(text)) or bool(bird_types(text))


def load_labels(data_dir: Path) -> list[dict]:
    excluded = set()
    for line in open(data_dir / "labels.jsonl", encoding="utf-8"):
        r = json.loads(line)
        if r.get("excluded"):
            excluded.add(r["image_id"])
    subjects: dict[str, list[str]] = {}
    for line in open(data_dir / "subjects.jsonl", encoding="utf-8"):
        r = json.loads(line)
        subjects.setdefault(r["image_id"], []).append(r["subject"])
    out = []
    for p in sorted((data_dir / "renditions").glob("*.jpg")):
        iid = p.stem
        if iid in excluded:
            continue
        subj = subjects.get(iid, [])
        out.append({"id": iid, "path": str(p), "has_bird": "bird" in subj, "n_subjects": len(subj)})
    return out


def timed(fn, sync):
    sync()
    t0 = time.perf_counter()
    text = fn()
    sync()
    return text, (time.perf_counter() - t0) * 1000.0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--warmup", type=int, default=2)
    args = ap.parse_args()

    import torch
    from PIL import Image
    from transformers import (AutoProcessor, BlipForConditionalGeneration, BlipProcessor,
                              Florence2ForConditionalGeneration)

    dev = "cuda"
    sync = torch.cuda.synchronize
    items = load_labels(Path(args.data_dir))

    blip_name = "Salesforce/blip-image-captioning-base"
    f2_name = "florence-community/Florence-2-base"
    t0 = time.perf_counter()
    blip_proc = BlipProcessor.from_pretrained(blip_name)
    blip = BlipForConditionalGeneration.from_pretrained(blip_name).to(dev).eval()
    blip_load = time.perf_counter() - t0
    t0 = time.perf_counter()
    f2_proc = AutoProcessor.from_pretrained(f2_name)
    f2 = Florence2ForConditionalGeneration.from_pretrained(f2_name, dtype=torch.float32).to(dev).eval()
    f2_load = time.perf_counter() - t0

    def run_blip(img):
        inputs = blip_proc(img, return_tensors="pt").to(dev)
        ids = blip.generate(**inputs, max_new_tokens=50, num_beams=3, repetition_penalty=1.5,
                            no_repeat_ngram_size=2)
        return blip_proc.decode(ids[0], skip_special_tokens=True).strip()

    def run_f2(img, task):
        inputs = f2_proc(text=task, images=img, return_tensors="pt").to(dev)
        ids = f2.generate(**inputs, max_new_tokens=256, num_beams=3)
        raw = f2_proc.batch_decode(ids, skip_special_tokens=False)[0]
        parsed = f2_proc.post_process_generation(raw, task=task, image_size=img.size)
        return str(parsed[task]).strip()

    arms = {
        "blip_base": run_blip,
        "f2_caption": lambda im: run_f2(im, "<CAPTION>"),
        "f2_detailed": lambda im: run_f2(im, "<DETAILED_CAPTION>"),
    }

    torch.cuda.reset_peak_memory_stats()
    with torch.inference_mode():
        warm = Image.open(items[0]["path"]).convert("RGB")
        for _ in range(args.warmup):
            for fn in arms.values():
                fn(warm)
        rows = []
        for it in items:
            img = Image.open(it["path"]).convert("RGB")
            row = {"id": it["id"], "has_bird": it["has_bird"], "n_subjects": it["n_subjects"],
                   "w": img.width, "h": img.height}
            for arm, fn in arms.items():
                text, ms = timed(lambda: fn(img), sync)
                row[arm] = {"text": text, "ms": round(ms, 2), "mentions_bird": mentions_bird(text),
                            "bird_types": bird_types(text), "words": len(text.split())}
            rows.append(row)

    birds = [r for r in rows if r["has_bird"]]
    others = [r for r in rows if not r["has_bird"]]
    summary = {}
    for arm in arms:
        summary[arm] = {
            "bird_images_mentioning_bird": sum(r[arm]["mentions_bird"] for r in birds),
            "bird_images": len(birds),
            "non_bird_images_mentioning_bird": sum(r[arm]["mentions_bird"] for r in others),
            "non_bird_images": len(others),
            "bird_images_naming_a_type": sum(bool(r[arm]["bird_types"]) for r in birds),
            "mean_words": round(statistics.mean(r[arm]["words"] for r in rows), 2),
            "ms_median": round(statistics.median(r[arm]["ms"] for r in rows), 2),
            "ms_p95": round(sorted(r[arm]["ms"] for r in rows)[int(0.95 * (len(rows) - 1))], 2),
        }

    out = {
        "host": "RTX 3070 8 GB, image-scoring-gpu-shell",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "models": {"blip_base": blip_name, "florence2_base": f2_name},
        "load_s": {"blip_base": round(blip_load, 2), "florence2_base": round(f2_load, 2)},
        "peak_alloc_mb": round(torch.cuda.max_memory_allocated() / 2**20),
        "word_list_sha256": LIST_SHA256,
        "n_images": len(rows),
        "summary": summary,
        "images": rows,
    }
    Path(args.out).write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("n_images", "load_s", "peak_alloc_mb", "summary")}, indent=2))


if __name__ == "__main__":
    main()
