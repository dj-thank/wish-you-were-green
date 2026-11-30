"""Offline evaluation of provenance decisions on the published evidence cards."""
import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
VOCAB = {
    "observation": ("distinct", "same_exposure", "unreported"),
    "calibration": ("independent", "shared", "unverified"),
    "colour": ("independently_confirmed", "conditional", "unestablished"),
    "feature": ("reproduced", "not_reproduced", "unassessed"),
}


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)


def evidence():
    archive = read_json(HERE / "archive.json")
    cases = read_json(HERE / "cases.json")
    if len({case["id"] for case in cases}) != len(cases):
        raise ValueError("duplicate case ID")
    if {c["target"] for c in cases} != set(archive):
        raise ValueError("case and archive target sets differ")
    return {c["id"]: {**c, "metadata": archive[c["target"]]} for c in cases}


def baseline(card):
    # A metadata-only comparator deliberately leaves the Na judgement to a reader.
    meta = card["metadata"]
    result = dict(observation="unreported", calibration="unverified",
                  colour="unestablished", feature="unassessed")
    if "original_desi" in meta:
        if meta["original_desi"] == meta["desi"]:
            result.update(observation="same_exposure", calibration="shared")
    elif "desi" in meta and "xshooter" in meta:
        result["observation"] = "distinct"
    elif "products" in meta:
        a, b = meta["products"]
        if a["source_id"] == b["source_id"] and {a["kind"], b["kind"]} == {"DESI", "Gaia_XP"}:
            result["observation"] = "distinct"
            if a["cal_system"] and a["cal_system"] == b["cal_system"]:
                result["calibration"] = "shared"
            if all(p.get("duv") for p in (a, b)):
                result["colour"] = "conditional"
    return result


def validate(data, ids):
    if not isinstance(data, dict) or set(data) != set(ids):
        raise ValueError("provide exactly one decision for every case ID")
    for case_id, row in data.items():
        if not isinstance(row, dict) or set(row) != set(VOCAB):
            raise ValueError(f"{case_id}: expected {', '.join(VOCAB)}")
        for axis, allowed in VOCAB.items():
            if row[axis] not in allowed:
                raise ValueError(f"{case_id}.{axis}: expected one of {allowed}")


def score(reference, predictions):
    validate(reference, reference)
    validate(predictions, reference)
    by_axis = {axis: 0 for axis in VOCAB}
    errors = {}
    overclaims = {"distinct": 0, "independent": 0, "independently_confirmed": 0}
    for case_id, expected in reference.items():
        for axis, truth in expected.items():
            guess = predictions[case_id][axis]
            if truth == guess:
                by_axis[axis] += 1
            else:
                errors.setdefault(case_id, {})[axis] = {"expected": truth, "predicted": guess}
                if guess in overclaims:
                    overclaims[guess] += 1
    return {"cases": len(reference), "exact_cases": len(reference) - len(errors),
            "correct_by_axis": by_axis, "unsupported_claim_counts": overclaims, "errors": errors}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--inputs", action="store_true", help="emit source cards and allowed labels")
    mode.add_argument("--baseline", action="store_true", help="emit metadata-only predictions")
    mode.add_argument("--score", type=Path, help="score an external predictions JSON file")
    args = p.parse_args()
    cards = evidence()
    if args.inputs:
        output = {"allowed": VOCAB, "references": read_json(HERE / "sources.json")["references"],
                  "cards": cards}
    elif args.baseline:
        output = {k: baseline(v) for k, v in cards.items()}
    else:
        reference = read_json(HERE / "labels.json")
        validate(reference, cards)
        predictions = (read_json(args.score) if args.score is not None
                       else {k: baseline(v) for k, v in cards.items()})
        output = score(reference, predictions)
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as error:
        sys.exit(str(error))
