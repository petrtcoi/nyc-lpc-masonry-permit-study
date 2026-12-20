import csv
import gzip
import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


SOURCE = "https://data.cityofnewyork.us/resource/dpm2-m9mq.json"
METADATA = "https://data.cityofnewyork.us/api/views/dpm2-m9mq.json"
WHEN = "2016-01-01T00:00:00"
FILTER = f"received_date >= '{WHEN}' OR issue_date >= '{WHEN}'"
FIELDS = (
    "docket", "regulation_number", "borough", "block", "lot", "lmnametype",
    "communityboard", "received_date", "issue_date", "regulation_type", "worktypes",
)
PAGE_SIZE = 10000


def get_json(base, params=None):
    url = f"{base}?{urlencode(params)}" if params else base
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "BrownstoneContractorCheck-research/1"})
    for attempt in range(3):
        try:
            with urlopen(request, timeout=40) as response:
                return json.load(response), url
        except HTTPError as error:
            if error.code not in {429, 500, 502, 503, 504} or attempt == 2:
                raise
            retry_after = error.headers.get("Retry-After", "")
            time.sleep(min(40, int(retry_after)) if retry_after.isdigit() else 3 * (attempt + 1))
        except URLError:
            if attempt == 2:
                raise
            time.sleep(3 * (attempt + 1))


def main():
    started = datetime.now(timezone.utc)
    metadata, _ = get_json(METADATA)
    version = metadata["rowsUpdatedAt"]
    expected_fields = {column["fieldName"] for column in metadata["columns"]}
    if set(FIELDS) - expected_fields:
        raise ValueError(f"Fields missing in source: {sorted(set(FIELDS) - expected_fields)}")

    counts, count_url = get_json(SOURCE, {"$where": FILTER, "$select": "count(*) as n"})
    expected = int(counts[0]["n"])
    print(f"Source count: {expected:,}. Downloading selected public fields.", flush=True)
    seen_ids = set()
    queries = [count_url]
    temporary = Path("source.csv.gz.partial")
    target = Path("source.csv.gz")
    with gzip.open(temporary, "wt", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=("source_row", *FIELDS))
        writer.writeheader()
        for offset in range(0, expected, PAGE_SIZE):
            page, page_url = get_json(SOURCE, {
                "$where": FILTER, "$select": ",".join((":id as source_row", *FIELDS)),
                "$order": ":id ASC", "$limit": PAGE_SIZE, "$offset": offset,
            })
            if len(page) != min(PAGE_SIZE, expected - offset):
                raise ValueError(f"Incorrect page length at offset {offset}: {len(page)}")
            for row in page:
                row_id = row["source_row"]
                if row_id in seen_ids:
                    raise ValueError(f"Source row repeated: {row_id}")
                seen_ids.add(row_id)
            writer.writerows(page)
            queries.append(page_url)
            print(f"Retrieved {len(seen_ids):,} / {expected:,}", flush=True)

    final_metadata, _ = get_json(METADATA)
    if final_metadata.get("rowsUpdatedAt") != version:
        raise ValueError("The source version changed during collection. Run the collector again.")
    if len(seen_ids) != expected:
        raise ValueError("The downloaded row count differs from the count reported by the source.")
    temporary.replace(target)
    manifest = {
        "dataset": "NYC Landmarks Preservation Commission Permit Application Information (dpm2-m9mq)",
        "dataset_url": "https://data.cityofnewyork.us/d/dpm2-m9mq",
        "metadata_url": METADATA,
        "rows_updated_utc": datetime.fromtimestamp(version, timezone.utc).isoformat(),
        "collection_started_utc": started.isoformat(timespec="seconds"),
        "collection_finished_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "citywide_filter": FILTER,
        "reported_rows": expected,
        "downloaded_unique_rows": len(seen_ids),
        "snapshot_file": target.name,
        "snapshot_sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        "fields": ["source_row", *FIELDS],
        "queries": queries,
    }
    Path("source-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
