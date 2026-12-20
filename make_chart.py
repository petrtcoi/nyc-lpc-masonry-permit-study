"""Build the shareable Brooklyn LPC timing chart from data-profile.json.

Writes an SVG and a 2x PNG into the site's public data folder. Every number in
the chart is read from the computed profile, so the image cannot drift from the
tables. Requires rsvg-convert for the PNG.
"""
import json
import subprocess
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SITE_OUT = ROOT.parents[2] / "app" / "brownstone-restoration-ny" / "public" / "data" / "research" / "lpc-permits-2026-12"
# Inside the website repository the chart goes to the public data folder; in a standalone copy it goes to ./chart.
OUT = SITE_OUT if SITE_OUT.parent.parent.is_dir() else ROOT / "chart"
NAME = "brooklyn-lpc-masonry-permit-timelines-chart"
URL = "brownstonecontractorcheck.com/guides/brooklyn-lpc-masonry-permit-timelines"

BLUE = "#2536d4"    # masonry only (site accent)
OCHRE = "#c9772b"   # other work also listed
INK = "#111111"
MUTED = "#6b6b6b"
RULE = "#dddddd"
FONT = "Helvetica, Arial, sans-serif"

W, H = 1200, 675
LEFT, BAR_X, BAR_MAX_X = 64, 440, 1060
SCALE_MAX = 80  # days at BAR_MAX_X
BAR_H, BAR_GAP, GROUP_GAP = 24, 2, 44


def fmt(value):
    return f"{value:g}"


def load_groups():
    profile = json.loads((ROOT / "data-profile.json").read_text(encoding="utf-8"))
    brooklyn = profile["brooklyn_facade_masonry"]
    by_type = brooklyn["by_permit_type_and_scope"]
    rows = [
        ("All permit types", brooklyn["by_scope"]),
        ("Permit for Minor Work", by_type["Permit for Minor Work"]),
        ("Certificate of No Effect", by_type["Certificate of No Effect"]),
    ]
    groups = []
    for label, scopes in rows:
        only, mixed = scopes["masonry_only"], scopes["mixed"]
        groups.append({
            "label": label,
            "counts": f"{only['permits']:,} and {mixed['permits']:,} permits",
            "bars": [
                ("Only masonry work listed", BLUE, only["median_calendar_days"], only["permits"]),
                ("Other work also listed", OCHRE, mixed["median_calendar_days"], mixed["permits"]),
            ],
        })
    assert max(bar[2] for group in groups for bar in group["bars"]) <= SCALE_MAX
    return groups


def bar_path(x, y, width, height, radius=4):
    """Square at the baseline, 4px rounded data end."""
    r = min(radius, width / 2)
    return (f"M{x},{y} H{x + width - r} A{r},{r} 0 0 1 {x + width},{y + r} "
            f"V{y + height - r} A{r},{r} 0 0 1 {x + width - r},{y + height} H{x} Z")


def svg(groups):
    px_per_day = (BAR_MAX_X - BAR_X) / SCALE_MAX
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
        f'role="img" aria-labelledby="t d" font-family="{FONT}">',
        '<title id="t">Brooklyn LPC masonry permits: median calendar days from receipt to issuance</title>',
        '<desc id="d">Permits listing only masonry work had a median of '
        f'{fmt(groups[0]["bars"][0][2])} days; permits that also listed other work had a median of '
        f'{fmt(groups[0]["bars"][1][2])} days. Source: {escape(URL)}</desc>',
        f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
        f'<text x="{LEFT}" y="84" font-size="36" font-weight="700" fill="{INK}">LPC masonry permits in Brooklyn</text>',
        f'<text x="{LEFT}" y="124" font-size="21" fill="{MUTED}">Median calendar days from recorded receipt to issuance, '
        'permits issued January 2025 through November 2026</text>',
    ]
    legend_y = 172
    lx = LEFT
    for name, color in (("Only masonry work listed", BLUE), ("Other work also listed", OCHRE)):
        parts.append(f'<rect x="{lx}" y="{legend_y - 14}" width="16" height="16" rx="3" fill="{color}"/>')
        parts.append(f'<text x="{lx + 26}" y="{legend_y}" font-size="20" fill="{INK}">{name}</text>')
        lx += 330

    y = 224
    top = y
    for group in groups:
        block = BAR_H * 2 + BAR_GAP
        parts.append(f'<text x="{LEFT}" y="{y + 20}" font-size="22" font-weight="700" fill="{INK}">{group["label"]}</text>')
        parts.append(f'<text x="{LEFT}" y="{y + 46}" font-size="18" fill="{MUTED}">{group["counts"]}</text>')
        for index, (name, color, value, count) in enumerate(group["bars"]):
            by = y + index * (BAR_H + BAR_GAP)
            width = value * px_per_day
            parts.append(
                f'<path d="{bar_path(BAR_X, by, width, BAR_H)}" fill="{color}">'
                f'<title>{group["label"]}, {name.lower()}: median {fmt(value)} days, {count:,} permits</title></path>'
            )
            parts.append(f'<text x="{BAR_X + width + 10}" y="{by + 18}" font-size="20" fill="{INK}">{fmt(value)} days</text>')
        y += block + GROUP_GAP
    bottom = y - GROUP_GAP
    parts.append(f'<line x1="{BAR_X}" y1="{top - 8}" x2="{BAR_X}" y2="{bottom + 8}" stroke="{INK}" stroke-width="1"/>')

    parts.append(f'<line x1="{LEFT}" y1="{H - 104}" x2="{W - LEFT}" y2="{H - 104}" stroke="{RULE}" stroke-width="1"/>')
    parts.append(f'<text x="{LEFT}" y="{H - 70}" font-size="17" fill="{MUTED}">Source: Brownstone Contractor Check analysis of '
                 'NYC Open Data LPC permit records, updated December 7, 2026. CC BY 4.0.</text>')
    parts.append(f'<text x="{LEFT}" y="{H - 42}" font-size="17" font-weight="700" fill="{INK}">{URL}</text>')
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    svg_path = OUT / f"{NAME}.svg"
    png_path = OUT / f"{NAME}.png"
    svg_path.write_text(svg(load_groups()), encoding="utf-8")
    subprocess.run(["rsvg-convert", "--zoom", "2", "--output", str(png_path), str(svg_path)], check=True)
    print(svg_path)
    print(png_path)


if __name__ == "__main__":
    main()
