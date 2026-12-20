import csv
import gzip
import hashlib
import json
import sqlite3
from collections import defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parent


def load_inputs(db, archive, rules):
    with gzip.open(archive, "rt", encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream)
        columns = next(reader)
        db.execute(f"CREATE TABLE source ({', '.join(columns)})")
        db.executemany(f"INSERT INTO source VALUES ({', '.join('?' for _ in columns)})", reader)

    db.execute("CREATE TEMP TABLE compounds (prefix TEXT PRIMARY KEY)")
    db.executemany("INSERT INTO compounds VALUES (?)", (
        (",".join(part.strip().lower() for part in label.split(",")),)
        for label in rules["compound_work_types"]
    ))
    db.execute("CREATE TEMP TABLE ignored (label TEXT PRIMARY KEY)")
    db.executemany("INSERT INTO ignored VALUES (?)", ((label.lower(),) for label in rules["ignored_work_types"]))
    db.execute("CREATE TEMP TABLE masonry (label TEXT, name TEXT, work_group TEXT, position INTEGER)")
    db.executemany("INSERT INTO masonry VALUES (?, ?, ?, ?)", (
        (name.lower(), name, group, position)
        for position, (group, labels) in enumerate(rules["main_work_types"].items())
        for name in labels
    ))


def load_approved(db, rules):
    permit_types = rules["permit_types"]
    db.execute(
        f"""
        CREATE TEMP TABLE candidates AS
        SELECT UPPER(TRIM(regulation_number)) AS number, source_row, UPPER(TRIM(docket)) AS docket,
               LOWER(TRIM(borough)) AS borough, block, lot,
               REPLACE(REPLACE(REPLACE(REPLACE(TRIM(lmnametype), ' ' || CHAR(8211) || ' ', ', '),
                               CHAR(8211), '-'), ' ' || CHAR(8212) || ' ', ', '), CHAR(8212), '-') AS landmark_or_district,
               TRIM(communityboard) AS community_board, TRIM(regulation_type) AS permit_type,
               SUBSTR(received_date, 1, 10) AS received, SUBSTR(issue_date, 1, 10) AS issued,
               CAST(JULIANDAY(SUBSTR(issue_date, 1, 10)) - JULIANDAY(SUBSTR(received_date, 1, 10)) AS INTEGER) AS elapsed,
               LENGTH(worktypes) >= ? AS truncated, worktypes,
               ROW_NUMBER() OVER (PARTITION BY UPPER(TRIM(regulation_number)) ORDER BY rowid) AS version
        FROM source
        WHERE issue_date >= ? AND issue_date < ? AND TRIM(regulation_number) <> ''
          AND TRIM(regulation_type) IN ({', '.join('?' for _ in permit_types)})
        """,
        [rules["truncated_worktypes_at_characters"], rules["issue_window_start_inclusive"],
         rules["issue_window_end_exclusive"], *permit_types],
    )
    db.executescript(
        """
        CREATE TEMP TABLE conflicting AS
        SELECT number FROM (
            SELECT DISTINCT number, docket, borough, block, lot, landmark_or_district, community_board,
                            permit_type, received, issued, worktypes FROM candidates
        ) GROUP BY number HAVING COUNT(*) > 1;

        CREATE TEMP TABLE approved AS
        SELECT *, CASE WHEN elapsed >= 0 THEN elapsed END AS days
        FROM candidates
        WHERE version = 1 AND number NOT IN (SELECT number FROM conflicting);
        """
    )


def classify(db, rules):
    # Split the raw text into trimmed fragments and recombine registered prefixes inside SQLite.
    # The longest complete prefix wins when two vocabulary entries have the same start.
    db.executescript(
        """
        CREATE TEMP TABLE labels AS
        WITH RECURSIVE fragments (number, trimmed, rest) AS (
            SELECT number, '', worktypes || ',' FROM approved
            UNION ALL
            SELECT number, trimmed ||
                   CASE WHEN TRIM(SUBSTR(rest, 1, INSTR(rest, ',') - 1), CHAR(9, 10, 13, 32)) <> ''
                        THEN TRIM(SUBSTR(rest, 1, INSTR(rest, ',') - 1), CHAR(9, 10, 13, 32)) || ','
                        ELSE '' END,
                   SUBSTR(rest, INSTR(rest, ',') + 1)
            FROM fragments WHERE rest <> ''
        ), parsed (number, position, label, rest) AS (
            SELECT number, 0, '', trimmed FROM fragments WHERE rest = ''
            UNION ALL
            SELECT parsed.number, parsed.position + 1,
                   REPLACE(SUBSTR(rest, 1, COALESCE(LENGTH(compound.prefix), INSTR(rest, ',') - 1)), ',', ', '),
                   SUBSTR(rest, COALESCE(LENGTH(compound.prefix), INSTR(rest, ',') - 1) + 2)
            FROM parsed
            LEFT JOIN compounds AS compound
                ON LOWER(SUBSTR(rest, 1, LENGTH(compound.prefix) + 1)) = compound.prefix || ','
            LEFT JOIN compounds AS longer
                ON LENGTH(longer.prefix) > LENGTH(compound.prefix)
               AND LOWER(SUBSTR(rest, 1, LENGTH(longer.prefix) + 1)) = longer.prefix || ','
            WHERE rest <> '' AND longer.prefix IS NULL
        )
        SELECT number, position, label FROM parsed
        WHERE position > 0 AND LOWER(label) NOT IN (SELECT label FROM ignored);

        CREATE INDEX labels_by_number ON labels (number);
        """
    )
    db.execute(
        """
        CREATE TEMP TABLE classified AS
        SELECT approved.*, COALESCE(flags.masonry, 0) AS is_masonry,
               COALESCE(flags.reconstruction, 0) AS is_reconstruction,
               CASE WHEN flags.other = 1 THEN 'mixed' ELSE 'masonry_only' END AS scope
        FROM approved LEFT JOIN (
            SELECT labels.number,
                   MAX(masonry.label IS NOT NULL) AS masonry,
                   MAX(LOWER(labels.label) = ?) AS reconstruction,
                   MAX(masonry.label IS NULL) AS other
            FROM labels LEFT JOIN (SELECT DISTINCT label FROM masonry) AS masonry
                ON LOWER(labels.label) = masonry.label
            GROUP BY labels.number
        ) AS flags USING (number)
        """,
        (rules["facade_reconstruction_work_type"].lower(),),
    )
    db.execute("CREATE TEMP VIEW main_cohort AS SELECT * FROM classified WHERE is_masonry AND NOT is_reconstruction")


def measured_stats(db, rules, relation, where="1", params=()):
    permits, dockets, truncated = db.execute(
        f"SELECT COUNT(*), COUNT(DISTINCT NULLIF(docket, '')), COALESCE(SUM(truncated), 0) FROM {relation} WHERE {where}",
        params,
    ).fetchone()
    count, p50, p90 = db.execute(
        f"""
        WITH ranked AS (
            SELECT days, ROW_NUMBER() OVER (ORDER BY days) AS position, COUNT(*) OVER () AS total
            FROM {relation} WHERE ({where}) AND days IS NOT NULL
        )
        SELECT COUNT(*),
               AVG(CASE WHEN position IN ((total + 1) / 2, (total + 2) / 2) THEN days END),
               MAX(CASE WHEN position = (9 * total + 9) / 10 THEN days END)
        FROM ranked
        """,
        params,
    ).fetchone()
    types = dict(db.execute(
        f"SELECT permit_type, COUNT(*) FROM {relation} WHERE {where} GROUP BY permit_type", params
    ))
    return {
        "permits": permits, "unique_dockets": dockets, "duration_rows": count,
        "median_calendar_days": p50, "p90_calendar_days": p90,
        "median_reliable": count >= rules["minimum_reliable_duration_count"],
        "truncated": truncated, "permit_types": types,
    }


def verify_summary(db, rules, profile):
    for area, predicate in (("nyc", "1"), ("brooklyn", "borough = 'brooklyn'")):
        saved = profile[f"{area}_facade_masonry"]
        assert saved["total"] == measured_stats(db, rules, "main_cohort", predicate), area
        for scope in ("masonry_only", "mixed"):
            condition = f"{predicate} AND scope = ?"
            assert saved["by_scope"][scope] == measured_stats(db, rules, "main_cohort", condition, (scope,)), (area, scope)
            for permit_type in rules["permit_types"]:
                assert saved["by_permit_type_and_scope"][permit_type][scope] == measured_stats(
                    db, rules, "main_cohort", f"{condition} AND permit_type = ?", (scope, permit_type)
                ), (area, permit_type, scope)
        for period, year in (("2025", "2025"), ("2026_Jan_Nov", "2026")):
            assert saved["by_issue_period"][period] == measured_stats(
                db, rules, "main_cohort", f"{predicate} AND SUBSTR(issued, 1, 4) = ?", (year,)
            ), (area, period)
        for group in rules["main_work_types"]:
            assert saved["by_work_group"][group] == measured_stats(
                db, rules, "main_cohort",
                f"{predicate} AND number IN (SELECT labels.number FROM labels JOIN masonry "
                "ON LOWER(labels.label) = masonry.label WHERE masonry.work_group = ?)", (group,)
            ), (area, group)
        all_work = profile["all_work_baseline"][area]
        assert all_work["all_four_types"] == measured_stats(db, rules, "classified", predicate), area
        assert all_work["without_expedited_cne"] == measured_stats(
            db, rules, "classified", f"{predicate} AND permit_type <> ?", (rules["expedited_permit_type"],)
        ), area
        reconstruction = profile["facade_reconstruction"]
        assert reconstruction[area] == measured_stats(
            db, rules, "classified", f"{predicate} AND is_reconstruction"
        ), area
        overlaps = db.execute(
            f"SELECT COUNT(*) FROM classified WHERE {predicate} AND is_reconstruction AND is_masonry"
        ).fetchone()[0]
        assert reconstruction["excluded_main_tag_overlap"][area] == overlaps, area

    for borough, expected in profile["facade_masonry_by_borough"].items():
        assert expected == measured_stats(db, rules, "main_cohort", "borough = ?", (borough.lower(),)), borough


def verify_quality(db, rules, profile):
    quality = profile["quality_counts"]
    end = rules["issue_window_end_exclusive"]
    start = rules["issue_window_start_inclusive"]
    length = rules["truncated_worktypes_at_characters"]
    assert quality["source_rows_truncated"] == db.execute(
        "SELECT COUNT(*) FROM source WHERE LENGTH(worktypes) >= ?", (length,)
    ).fetchone()[0]
    assert (quality["raw_rows_in_issue_window"], quality["issue_window_rows_truncated"]) == db.execute(
        "SELECT COUNT(*), SUM(LENGTH(worktypes) >= ?) FROM source WHERE issue_date >= ? AND issue_date < ?",
        (length, start, end),
    ).fetchone()
    assert quality["approved_permits_truncated"] == db.execute(
        "SELECT SUM(truncated) FROM classified"
    ).fetchone()[0]
    assert quality["main_permits_truncated"] == db.execute(
        "SELECT SUM(truncated) FROM main_cohort"
    ).fetchone()[0]
    assert quality["brooklyn_main_permits_truncated"] == db.execute(
        "SELECT SUM(truncated) FROM main_cohort WHERE borough = 'brooklyn'"
    ).fetchone()[0]
    conflicts = {number for number, in db.execute("SELECT number FROM conflicting")}
    assert conflicts == set(profile["conflicting_permit_numbers_excluded"])
    assert quality["exact_repeat_rows"] == db.execute(
        "SELECT COUNT(*) FROM candidates WHERE version > 1 AND number NOT IN (SELECT number FROM conflicting)"
    ).fetchone()[0]


def verify_exports(db):
    labels, matched, groups = defaultdict(list), defaultdict(list), defaultdict(list)
    for number, tag in db.execute(
        "SELECT labels.number, labels.label FROM labels JOIN main_cohort USING (number) ORDER BY labels.number, position"
    ):
        labels[number].append(tag)
    for number, tag in db.execute(
        "SELECT DISTINCT labels.number, masonry.name FROM labels JOIN main_cohort USING (number) "
        "JOIN masonry ON LOWER(labels.label) = masonry.label ORDER BY labels.number, masonry.name"
    ):
        matched[number].append(tag)
    for number, group in db.execute(
        "SELECT DISTINCT labels.number, masonry.work_group FROM labels JOIN main_cohort USING (number) "
        "JOIN masonry ON LOWER(labels.label) = masonry.label ORDER BY labels.number, masonry.position"
    ):
        groups[number].append(group)

    db.row_factory = sqlite3.Row
    for filename, predicate in (
        ("nyc-facade-masonry-permits.csv", "1"),
        ("brooklyn-facade-masonry-permits.csv", "borough = 'brooklyn'"),
    ):
        expected = {row["number"]: row for row in db.execute(f"SELECT * FROM main_cohort WHERE {predicate}")}
        with (ROOT / filename).open(newline="", encoding="utf-8") as stream:
            exported = list(csv.DictReader(stream))
        assert [row["permit_number"] for row in exported] == sorted(
            expected, key=lambda number: (expected[number]["issued"], number)
        ), f"Permit IDs or ordering differ in {filename}"
        for row in exported:
            number = row["permit_number"]
            source = expected[number]
            quality = "usable"
            if source["elapsed"] is None:
                quality = "received_date_missing_or_invalid"
            elif source["elapsed"] < 0:
                quality = "received_after_issue"
            assert row == {
                "permit_number": number, "docket": source["docket"], "source_row": source["source_row"],
                "borough": source["borough"].title(), "block": source["block"], "lot": source["lot"],
                "landmark_or_district": source["landmark_or_district"], "community_board": source["community_board"],
                "received_date": source["received"], "issued_date": source["issued"],
                "calendar_days_received_to_issued": str(source["days"]) if source["days"] is not None else "",
                "duration_quality": quality, "permit_type": source["permit_type"],
                "work_groups": "|".join(groups[number]), "matched_official_work_labels": "|".join(matched[number]),
                "scope": source["scope"], "truncated": "true" if source["truncated"] else "false",
                "worktypes_parsed": json.dumps(labels[number], ensure_ascii=False, separators=(",", ":")),
                "worktypes_raw": source["worktypes"],
            }, (filename, number)
        print(f"{filename}: {len(exported):,} rows match SQLite, including parsed labels, scope, and truncation")


def main():
    if not __debug__:
        raise RuntimeError("Run verification with Python assertions enabled")
    manifest = json.loads((ROOT / "source-manifest.json").read_text(encoding="utf-8"))
    profile = json.loads((ROOT / "data-profile.json").read_text(encoding="utf-8"))
    rules = json.loads((ROOT / "work-type-rules.json").read_text(encoding="utf-8"))
    for key in ("issue_window_start_inclusive", "issue_window_end_exclusive", "minimum_reliable_duration_count",
                "truncated_worktypes_at_characters"):
        assert profile[key] == rules[key], key
    assert profile["qualifying_permit_types"] == sorted(rules["permit_types"])
    assert profile["official_work_tags"] == rules["main_work_types"]
    archive = ROOT / manifest["snapshot_file"]
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == manifest["snapshot_sha256"], "Archive checksum mismatch"
    with sqlite3.connect(":memory:") as db:
        load_inputs(db, archive, rules)
        rows, distinct = db.execute("SELECT COUNT(*), COUNT(DISTINCT source_row) FROM source").fetchone()
        assert rows == distinct == manifest["reported_rows"] == profile["source_rows"], "Raw row count mismatch"
        load_approved(db, rules)
        classify(db, rules)
        assert profile["approved_window_all_work"] == measured_stats(db, rules, "classified")
        verify_summary(db, rules, profile)
        verify_quality(db, rules, profile)
        print(f"Archive: {rows:,} unique source rows; SHA-256 verified")
        verify_exports(db)
    print("Scope, permit-type and period tables, all-work baselines, reconstruction, and truncation counts verified")


if __name__ == "__main__":
    main()
