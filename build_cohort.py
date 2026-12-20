import csv
import gzip
import hashlib
import json
import math
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from statistics import median


ROOT = Path(__file__).resolve().parent
RULES = json.loads((ROOT / "work-type-rules.json").read_text(encoding="utf-8"))
START = date.fromisoformat(RULES["issue_window_start_inclusive"])
END = date.fromisoformat(RULES["issue_window_end_exclusive"])
BOROUGHS = {"Bronx", "Brooklyn", "Manhattan", "Queens", "Staten Island"}
PERMITS = set(RULES["permit_types"])
WORK = RULES["main_work_types"]
MASONRY_TAGS = {label.lower() for labels in WORK.values() for label in labels}
IGNORED_TAGS = {label.lower() for label in RULES["ignored_work_types"]}
RECONSTRUCTION = RULES["facade_reconstruction_work_type"].lower()
TRUNCATED_AT = RULES["truncated_worktypes_at_characters"]
MINIMUM_DURATIONS = RULES["minimum_reliable_duration_count"]
SCOPES = ("masonry_only", "mixed")
COMPOUNDS = defaultdict(list)
for label in RULES["compound_work_types"]:
    parts = [part.strip().lower() for part in label.split(",")]
    COMPOUNDS[parts[0]].append(parts)
for options in COMPOUNDS.values():
    options.sort(key=len, reverse=True)

FIELDS = (
    "permit_number", "docket", "source_row", "borough", "block", "lot", "landmark_or_district",
    "community_board", "received_date", "issued_date", "calendar_days_received_to_issued",
    "duration_quality", "permit_type", "work_groups", "matched_official_work_labels",
    "scope", "truncated", "worktypes_parsed", "worktypes_raw",
)


def parse_date(value):
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def period(row):
    return "2025" if row["issued_date"].startswith("2025") else "2026_Jan_Nov"


def percentile_90(values):
    return sorted(values)[math.ceil(len(values) * 0.90) - 1] if values else None


def stats(rows):
    durations = [row["calendar_days_received_to_issued"] for row in rows if row["duration_quality"] == "usable"]
    return {
        "permits": len(rows),
        "unique_dockets": len({row["docket"] for row in rows if row["docket"]}),
        "duration_rows": len(durations),
        "median_calendar_days": median(durations) if durations else None,
        "p90_calendar_days": percentile_90(durations),
        "median_reliable": len(durations) >= MINIMUM_DURATIONS,
        "truncated": sum(row["truncated"] == "true" for row in rows),
        "permit_types": dict(sorted(Counter(row["permit_type"] for row in rows).items())),
    }


def parse_worktypes(value):
    fragments = [part.strip() for part in value.split(",") if part.strip()]
    keys = [part.lower() for part in fragments]
    labels = []
    index = 0
    while index < len(fragments):
        options = COMPOUNDS.get(keys[index], ())
        compound = next((parts for parts in options if keys[index:index + len(parts)] == parts), ())
        stop = index + (len(compound) or 1)
        label = ", ".join(fragments[index:stop])
        if label.lower() not in IGNORED_TAGS:
            labels.append(label)
        index = stop
    return labels


def normalize(row, issue_day):
    received_day = parse_date(row["received_date"])
    days = (issue_day - received_day).days if received_day else None
    quality = "usable"
    if days is None:
        quality = "received_date_missing_or_invalid"
    elif days < 0:
        quality = "received_after_issue"

    parsed = parse_worktypes(row["worktypes"])
    tags = {tag.lower() for tag in parsed}
    groups = [group for group, labels in WORK.items() if any(label.lower() in tags for label in labels)]
    matched = sorted({label for labels in WORK.values() for label in labels if label.lower() in tags})
    landmark = row["lmnametype"].strip()
    for dash in ("\u2013", "\u2014"):
        landmark = landmark.replace(f" {dash} ", ", ").replace(dash, "-")
    return {
        "permit_number": row["regulation_number"].strip().upper(),
        "docket": row["docket"].strip().upper(),
        "source_row": row["source_row"],
        "borough": " ".join(row["borough"].split()).title(),
        "block": row["block"],
        "lot": row["lot"],
        "landmark_or_district": landmark,
        "community_board": row["communityboard"].strip(),
        "received_date": received_day.isoformat() if received_day else "",
        "issued_date": issue_day.isoformat(),
        "calendar_days_received_to_issued": days if quality == "usable" else None,
        "duration_quality": quality,
        "permit_type": row["regulation_type"].strip(),
        "work_groups": "|".join(groups),
        "matched_official_work_labels": "|".join(matched),
        "scope": "mixed" if tags - MASONRY_TAGS else "masonry_only",
        "truncated": "true" if len(row["worktypes"]) >= TRUNCATED_AT else "false",
        "worktypes_parsed": json.dumps(parsed, ensure_ascii=False, separators=(",", ":")),
        "worktypes_raw": row["worktypes"],
        "facade_reconstruction": RECONSTRUCTION in tags,
    }


def build(dataset):
    records = defaultdict(list)
    raw_boroughs, raw_annual, quality = Counter(), Counter(), Counter()
    for row in dataset:
        issue_day = parse_date(row["issue_date"])
        raw_boroughs[" ".join(row["borough"].split()).title() or "Unknown"] += 1
        raw_annual[issue_day.year if issue_day else "missing_or_invalid"] += 1
        truncated = len(row["worktypes"]) >= TRUNCATED_AT
        quality["source_rows_truncated"] += truncated
        if not issue_day or not START <= issue_day < END:
            continue
        quality["raw_rows_in_issue_window"] += 1
        quality["issue_window_rows_truncated"] += truncated
        if row["regulation_type"].strip() not in PERMITS:
            quality["other_regulation_types"] += 1
            continue
        item = normalize(row, issue_day)
        if item["borough"] not in BOROUGHS:
            quality["approved_rows_missing_standard_borough"] += 1
        if not item["permit_number"]:
            quality["approved_rows_missing_permit_number"] += 1
            continue
        records[item["permit_number"]].append(item)

    approved = []
    conflicting_numbers = []
    for number, rows in records.items():
        first = rows[0]
        comparable = {tuple(row[key] for key in FIELDS if key != "source_row") for row in rows}
        if len(comparable) > 1:
            conflicting_numbers.append(number)
            quality["approved_rows_in_conflicting_duplicates"] += len(rows)
            continue
        quality["exact_repeat_rows"] += len(rows) - 1
        approved.append(first)
    approved.sort(key=lambda row: (row["issued_date"], row["permit_number"]))
    for row in approved:
        quality[f"approved_duration_{row['duration_quality']}"] += 1
    quality["approved_permits_truncated"] = sum(row["truncated"] == "true" for row in approved)
    return approved, quality, conflicting_numbers, raw_boroughs, raw_annual


def by_scope(rows):
    return {scope: stats([row for row in rows if row["scope"] == scope]) for scope in SCOPES}


def subset_summary(rows):
    return {
        "total": stats(rows),
        "by_scope": by_scope(rows),
        "by_permit_type_and_scope": {
            permit_type: by_scope([row for row in rows if row["permit_type"] == permit_type])
            for permit_type in sorted(PERMITS)
        },
        "by_issue_period": {p: stats([row for row in rows if period(row) == p]) for p in ("2025", "2026_Jan_Nov")},
        "by_work_group": {
            group: stats([row for row in rows if group in row["work_groups"].split("|")])
            for group in WORK
        },
    }


def work_baseline(rows):
    return {
        "all_four_types": stats(rows),
        "without_expedited_cne": stats([
            row for row in rows if row["permit_type"] != RULES["expedited_permit_type"]
        ]),
    }


def save_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main():
    manifest = json.loads((ROOT / "source-manifest.json").read_text(encoding="utf-8"))
    path = ROOT / manifest["snapshot_file"]
    if hashlib.sha256(path.read_bytes()).hexdigest() != manifest["snapshot_sha256"]:
        raise ValueError("Source archive SHA-256 does not match the collection manifest")
    with gzip.open(path, "rt", encoding="utf-8", newline="") as stream:
        approved, quality, conflicts, boroughs, years = build(csv.DictReader(stream))
    if sum(boroughs.values()) != manifest["downloaded_unique_rows"]:
        raise ValueError("The archive row count differs from the source manifest")
    covered = [row for row in approved if row["work_groups"] and not row["facade_reconstruction"]]
    brooklyn = [row for row in covered if row["borough"] == "Brooklyn"]
    reconstruction = [row for row in approved if row["facade_reconstruction"]]
    brooklyn_reconstruction = [row for row in reconstruction if row["borough"] == "Brooklyn"]
    quality["main_permits_truncated"] = sum(row["truncated"] == "true" for row in covered)
    quality["brooklyn_main_permits_truncated"] = sum(row["truncated"] == "true" for row in brooklyn)
    save_csv(ROOT / "nyc-facade-masonry-permits.csv", covered)
    save_csv(ROOT / "brooklyn-facade-masonry-permits.csv", brooklyn)
    profile = {
        "source_update_utc": manifest["rows_updated_utc"],
        "source_rows": manifest["downloaded_unique_rows"],
        "source_rows_by_borough": dict(boroughs.most_common()),
        "source_rows_by_issue_year": {str(k): v for k, v in sorted(years.items(), key=lambda pair: str(pair[0]))},
        "issue_window_start_inclusive": START.isoformat(),
        "issue_window_end_exclusive": END.isoformat(),
        "unit": "One issued permit number, counted once. One docket can contain different permits.",
        "qualifying_permit_types": sorted(PERMITS),
        "rules_file": "work-type-rules.json",
        "official_work_tags": WORK,
        "work_group_counting": "Permits can have multiple groups. Brownstone replacement is part of stone work.",
        "scope_definition": "Masonry-only permits have no visible work label outside the listed masonry labels after ignoring Filing any work. Mixed permits have at least one other visible label.",
        "duration_definition": "Calendar days between the recorded receipt and issue dates for permits that were issued.",
        "minimum_reliable_duration_count": MINIMUM_DURATIONS,
        "truncated_worktypes_at_characters": TRUNCATED_AT,
        "approved_window_all_work": stats(approved),
        "all_work_baseline": {
            "nyc": work_baseline(approved),
            "brooklyn": work_baseline([row for row in approved if row["borough"] == "Brooklyn"]),
        },
        "facade_reconstruction": {
            "nyc": stats(reconstruction),
            "brooklyn": stats(brooklyn_reconstruction),
            "excluded_main_tag_overlap": {
                "nyc": sum(bool(row["work_groups"]) for row in reconstruction),
                "brooklyn": sum(bool(row["work_groups"]) for row in brooklyn_reconstruction),
            },
        },
        "quality_counts": dict(quality),
        "conflicting_permit_numbers_excluded": conflicts,
        "nyc_facade_masonry": subset_summary(covered),
        "brooklyn_facade_masonry": subset_summary(brooklyn),
        "facade_masonry_by_borough": {
            b: stats([row for row in covered if row["borough"] == b]) for b in sorted(BOROUGHS)
        },
    }
    (ROOT / "data-profile.json").write_text(json.dumps(profile, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Archive: {profile['source_rows']:,} source rows; {len(approved):,} distinct permits in scope by date and type")
    for name, subset in (("NYC", covered), ("Brooklyn", brooklyn)):
        key = "nyc_facade_masonry" if name == "NYC" else "brooklyn_facade_masonry"
        summary = profile[key]["by_scope"]
        print(f"{name}: {len(subset):,} masonry permits; "
              f"{summary['masonry_only']['permits']:,} masonry-only; {summary['mixed']['permits']:,} mixed")
    print(f"Facade reconstruction, separate: {len(reconstruction):,} NYC; {len(brooklyn_reconstruction):,} Brooklyn")
    print(f"Truncated WorkTypes in main cohort: {quality['main_permits_truncated']} NYC; "
          f"{quality['brooklyn_main_permits_truncated']} Brooklyn")


if __name__ == "__main__":
    main()
