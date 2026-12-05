#!/usr/bin/env python3
"""
Zero-dependency GitHub GraphQL Telemetry Updater for Maropion03.
Fetches real account stats, language byte ratios, and monthly contribution cadence,
then regenerates:
  - assets/02-telemetry.svg
  - assets/stamp-04-github.svg

Auth:
  - In GitHub Actions: reads GITHUB_TOKEN environment variable (automatically provided).
  - Locally: reads GITHUB_TOKEN env var, or falls back to `gh auth token`.
"""

import calendar
import json
import os
import subprocess
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

USERNAME = os.environ.get("GH_USERNAME", "Maropion03")
REPO_ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = REPO_ROOT / "assets"

SANS_STACK = "'Space Grotesk', 'SF Pro Display', 'Segoe UI', 'Helvetica Neue', Arial, sans-serif"
MONO_STACK = "'IBM Plex Mono', 'SFMono-Regular', ui-monospace, Consolas, Menlo, monospace"

QUERY = """
query($login: String!) {
  user(login: $login) {
    repositories(first: 100, ownerAffiliations: OWNER, isFork: false) {
      totalCount
      nodes {
        name
        stargazerCount
        isPrivate
        languages(first: 6, orderBy: {field: SIZE, direction: DESC}) {
          edges {
            size
            node { name }
          }
        }
      }
    }
    contributionsCollection {
      totalCommitContributions
      totalPullRequestContributions
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            contributionCount
            date
          }
        }
      }
    }
  }
}
"""


def get_token() -> str:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        return token.strip()
    return subprocess.check_output(["gh", "auth", "token"], text=True).strip()


def fetch_github_stats(username: str) -> dict:
    token = get_token()
    payload = json.dumps({"query": QUERY, "variables": {"login": username}}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "maropion-constructivist-telemetry",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = json.loads(resp.read().decode("utf-8"))
    if "errors" in raw:
        raise RuntimeError(f"GraphQL errors: {raw['errors']}")
    return raw["data"]["user"]


def digit_reel(x: float, y: float, digit: int, delay_s: float, clip_id: str, fill: str = "#111111") -> str:
    step = 48
    target_ty = -(digit * step)
    digits_svg = "".join(
        f'<text x="{x}" y="{y + 38 + i * step}" class="sans" font-size="42" font-weight="700" fill="{fill}">{i}</text>'
        for i in range(10)
    )
    anim = ""
    if digit > 0:
        anim = (
            f'<animateTransform attributeName="transform" type="translate" '
            f'values="0 0;0 {target_ty}" keyTimes="0;1" calcMode="spline" '
            f'keySplines="0.16 1 0.3 1" begin="{delay_s:.2f}s" dur="1.05s" fill="freeze"/>'
        )
    return (
        f'<g clip-path="url(#{clip_id})">'
        f'<g transform="translate(0 {target_ty})">'
        f'{anim}'
        f'{digits_svg}'
        f'</g></g>'
    )


def render_number_reels(num: int, start_x: float, y: float, base_delay: float, clip_id: str, min_digits: int = 2) -> tuple[str, float]:
    s = str(max(0, num)).zfill(min_digits)
    parts = []
    dx = 24.5 if len(s) <= 3 else 22.0
    for i, ch in enumerate(s):
        parts.append(digit_reel(start_x + i * dx, y, int(ch), base_delay + i * 0.08, clip_id))
    end_x = start_x + len(s) * dx
    return "\n  ".join(parts), end_x


def build_telemetry_svg(user: dict) -> tuple[str, int]:
    repos = user["repositories"]["nodes"]
    total_repos = user["repositories"]["totalCount"]

    pub_repos = [r for r in repos if not r["isPrivate"]]
    pub_count = len(pub_repos)
    star_list = sorted((r["stargazerCount"] for r in pub_repos), reverse=True)
    total_stars = sum(star_list)
    top_stars_label = (
        f"TOP: {star_list[0]}★ / {star_list[1]}★"
        if len(star_list) >= 2
        else (f"TOP: {star_list[0]}★" if star_list else "OPEN SOURCE")
    )

    # Language percentages across public owned repos
    lang_bytes: dict[str, int] = {}
    for r in pub_repos:
        for edge in r["languages"]["edges"]:
            name = edge["node"]["name"]
            lang_bytes[name] = lang_bytes.get(name, 0) + edge["size"]

    total_bytes = sum(lang_bytes.values()) or 1
    sorted_langs = sorted(lang_bytes.items(), key=lambda kv: -kv[1])
    top5 = sorted_langs[:5]
    other_bytes = sum(v for _, v in sorted_langs[5:])

    short_map = {
        "TypeScript": "TS",
        "JavaScript": "JS",
        "Jupyter Notebook": "JUPYTER",
        "Python": "PYTHON",
        "HTML": "HTML",
    }
    palette = ["#111111", "#D62828", "#5C5852", "#847E75", "#B4AEA2", "#DDD6C5"]

    lang_segments = []
    for i, (name, sz) in enumerate(top5):
        pct = round(sz * 100.0 / total_bytes, 1)
        lang_segments.append((short_map.get(name, name.upper()[:8]), pct, palette[i]))
    other_pct = round(max(0.0, 100.0 - sum(p for _, p, _ in lang_segments)), 1)
    if other_bytes > 0 or other_pct > 0:
        lang_segments.append(("OTHER", other_pct, palette[5]))

    # Contributions & current streak
    contrib = user["contributionsCollection"]
    total_actions = contrib["contributionCalendar"]["totalContributions"]
    total_commits = contrib["totalCommitContributions"]
    total_prs = contrib["totalPullRequestContributions"]

    days = [d for w in contrib["contributionCalendar"]["weeks"] for d in w["contributionDays"]]
    cur_streak = 0
    for d in reversed(days):
        if d["contributionCount"] > 0:
            cur_streak += 1
        elif cur_streak == 0:
            continue
        else:
            break

    # Aggregate into latest 11 calendar months (skipping leading empty pre-signup months if < 11 active)
    month_totals: dict[str, int] = {}
    for d in days:
        ym = d["date"][:7]
        month_totals[ym] = month_totals.get(ym, 0) + d["contributionCount"]

    ordered_yms = sorted(month_totals.keys())
    first_nz = next((i for i, ym in enumerate(ordered_yms) if month_totals[ym] > 0), 0)
    active_yms = ordered_yms[first_nz:]
    if len(active_yms) > 12:
        active_yms = active_yms[-12:]

    monthly_data = []
    for ym in active_yms:
        m_num = int(ym.split("-")[1])
        monthly_data.append((calendar.month_abbr[m_num].upper(), month_totals[ym]))

    max_m = max((v for _, v in monthly_data), default=1) or 1
    peak_idx = max(range(len(monthly_data)), key=lambda i: monthly_data[i][1])
    peak_mon, peak_val = monthly_data[peak_idx]

    # Build monthly bars (evenly spaced across 508..872 for up to 12 months)
    n_bars = len(monthly_data)
    step_x = 33.0 if n_bars <= 11 else 30.5
    bar_w = 20 if n_bars <= 11 else 18
    monthly_bars_svg = []
    peak_bar_x = 508
    peak_bar_y = 134

    for idx, (mon, val) in enumerate(monthly_data):
        bx = round(508 + idx * step_x, 1)
        bh = max(4, round((val / max_m) * 122)) if val > 0 else 2
        by = 256 - bh
        is_peak = idx == peak_idx and val > 0
        if is_peak:
            bar_fill = "#D62828"
            peak_bar_x = bx + bar_w / 2 - 3
            peak_bar_y = max(92, by - 20)
        elif val >= max_m * 0.45:
            bar_fill = "#111111"
        elif val >= max_m * 0.22:
            bar_fill = "#5C5852"
        elif val > 0:
            bar_fill = "#9A948A"
        else:
            bar_fill = "#D4CCB9"

        delay = 0.08 + idx * 0.045
        # Use SMIL animate on height/y for 100% reliable bar growth in GitHub <img> SVG without CSS transform-origin bugs
        monthly_bars_svg.append(
            f'<g>'
            f'<rect x="{bx}" y="{by}" width="{bar_w}" height="{bh}" fill="{bar_fill}">'
            f'<animate attributeName="height" from="0" to="{bh}" begin="{delay:.2f}s" dur="0.55s" fill="freeze"/>'
            f'<animate attributeName="y" from="256" to="{by}" begin="{delay:.2f}s" dur="0.55s" fill="freeze"/>'
            f'</rect>'
            f'<text x="{bx + bar_w / 2}" y="273" text-anchor="middle" class="mono" font-size="8.2" font-weight="700" fill="{"#D62828" if is_peak else "#5C5852"}">{mon}</text>'
            f'</g>'
        )
        if is_peak or val >= max_m * 0.5:
            monthly_bars_svg.append(
                f'<text x="{bx + bar_w / 2}" y="{by - 6}" text-anchor="middle" class="mono" font-size="9" font-weight="700" fill="{"#D62828" if is_peak else "#111111"}">{val}</text>'
            )

    monthly_bars_svg.append(
        f'<rect x="{peak_bar_x}" y="{peak_bar_y}" width="6" height="6" fill="#D62828" class="peak-pulse"/>'
    )

    # Y-axis reference labels
    y_top = max(1, round(max_m * 0.93))
    y_mid = max(1, round(max_m * 0.65))
    y_low = max(1, round(max_m * 0.33))

    # Build language bar segments
    lang_bar_parts = []
    cur_x = 28.0
    total_w = 422.0
    for idx, (_, pct, color) in enumerate(lang_segments):
        w = round(total_w * pct / 100.0, 1)
        if idx == len(lang_segments) - 1:
            w = round(28.0 + total_w - cur_x, 1)
        if w > 0:
            lang_bar_parts.append(
                f'<rect x="{cur_x}" y="226" width="{w}" height="20" fill="{color}" stroke="#F2ECE0" stroke-width="1.5"/>'
            )
            cur_x = round(cur_x + w, 1)

    # Legend (2 rows)
    legend_coords = [
        (28, 262), (132, 262), (248, 262), (342, 262),
        (28, 282), (132, 282),
    ]
    legend_parts = []
    for idx, (lname, pct, color) in enumerate(lang_segments[:6]):
        lx, ly = legend_coords[idx]
        bold = ' font-weight="700"' if idx < 2 else ""
        tfill = "#111111" if idx < 4 else "#5C5852"
        stroke = ' stroke="#5C5852" stroke-width="0.6"' if idx == 5 else ""
        label_txt = f"{lname} {pct:.1f}%"
        legend_parts.append(
            f'<rect x="{lx}" y="{ly}" width="8" height="8" fill="{color}"{stroke}/>'
            f'<text x="{lx + 13}" y="{ly + 8}"{bold} fill="{tfill}">{label_txt}</text>'
        )

    stars_svg, stars_end = render_number_reels(total_stars, 28, 80, 0.04, "c1", min_digits=2)
    repos_svg, _ = render_number_reels(pub_count, 144, 80, 0.12, "c2", min_digits=2)
    actions_svg, _ = render_number_reels(total_actions, 260, 80, 0.18, "c3", min_digits=3)
    streak_svg, _ = render_number_reels(cur_streak, 386, 80, 0.26, "c4", min_digits=2)

    year_now = datetime.now(timezone.utc).year
    svg = f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 318" width="900" height="318" role="img" aria-label="GitHub Telemetry for {USERNAME}">
  <title>02 / GitHub Telemetry — {USERNAME}</title>
  <defs>
    <style>
      .sans {{ font-family: {SANS_STACK}; }}
      .mono {{ font-family: {MONO_STACK}; }}
      .peak-pulse {{ animation: pulse 1.4s steps(2, end) infinite; }}
      @keyframes pulse {{ 0%, 49% {{ opacity: 1; }} 50%, 100% {{ opacity: 0.2; }} }}
      @media (prefers-reduced-motion: reduce) {{
        * {{ animation: none !important; }}
      }}
    </style>

    <clipPath id="c1"><rect x="28" y="80" width="96" height="48"/></clipPath>
    <clipPath id="c2"><rect x="142" y="80" width="96" height="48"/></clipPath>
    <clipPath id="c3"><rect x="256" y="80" width="116" height="48"/></clipPath>
    <clipPath id="c4"><rect x="384" y="80" width="84" height="48"/></clipPath>
    <clipPath id="lang-reveal">
      <rect x="28" y="226" width="422" height="20">
        <animate attributeName="width" from="0" to="422" begin="0.15s" dur="0.9s" fill="freeze"/>
      </rect>
    </clipPath>
  </defs>

  <rect x="0" y="0" width="900" height="318" fill="#F2ECE0"/>

  <rect x="0" y="0" width="900" height="36" fill="#E6DEC9"/>
  <rect x="0" y="0" width="38" height="36" fill="#111111"/>
  <text x="19" y="22" text-anchor="middle" class="mono" font-size="11" font-weight="700" fill="#F2ECE0">02</text>
  <text x="54" y="23" class="sans" font-size="13.5" font-weight="700" letter-spacing="1.8" fill="#111111">GITHUB TELEMETRY</text>
  <text x="228" y="22" class="mono" font-size="10.2" letter-spacing="0.7" fill="#5C5852">OPEN-SOURCE METRICS &amp; CADENCE</text>
  <text x="876" y="22" text-anchor="end" class="mono" font-size="9.8" letter-spacing="0.9" fill="#5C5852">GRAPHQL · {USERNAME.upper()} · {year_now}</text>
  <line x1="0" y1="36" x2="900" y2="36" stroke="#111111" stroke-width="2"/>

  <rect x="38" y="34.5" width="46" height="3" fill="#D62828">
    <animate attributeName="x" values="38;854;38" dur="9s" repeatCount="indefinite"/>
  </rect>

  <line x1="478" y1="36" x2="478" y2="318" stroke="#111111" stroke-width="1.5"/>

  <!-- KPI 1: Stars -->
  <line x1="28" y1="54" x2="124" y2="54" stroke="#111111" stroke-width="2.5"/>
  <text x="28" y="72" class="mono" font-size="9.3" font-weight="700" letter-spacing="0.9" fill="#5C5852">TOTAL STARS</text>
  {stars_svg}
  <text x="{stars_end + 4}" y="106" class="sans" font-size="19" font-weight="700" fill="#D62828">★</text>
  <text x="28" y="148" class="mono" font-size="8.8" fill="#5C5852">{top_stars_label}</text>

  <!-- KPI 2: Public Repos -->
  <line x1="136" y1="54" x2="136" y2="154" stroke="#D4CCB9" stroke-width="1"/>
  <line x1="144" y1="54" x2="242" y2="54" stroke="#111111" stroke-width="2.5"/>
  <text x="144" y="72" class="mono" font-size="9.3" font-weight="700" letter-spacing="0.9" fill="#5C5852">PUBLIC REPOS</text>
  {repos_svg}
  <text x="144" y="148" class="mono" font-size="8.8" fill="#5C5852">{total_repos} TOTAL REPOS</text>

  <!-- KPI 3: Actions -->
  <line x1="252" y1="54" x2="252" y2="154" stroke="#D4CCB9" stroke-width="1"/>
  <line x1="260" y1="54" x2="368" y2="54" stroke="#111111" stroke-width="2.5"/>
  <text x="260" y="72" class="mono" font-size="9.3" font-weight="700" letter-spacing="0.9" fill="#5C5852">{year_now} ACTIONS</text>
  {actions_svg}
  <text x="260" y="148" class="mono" font-size="8.8" fill="#5C5852">{total_commits} COMM · {total_prs} PR</text>

  <!-- KPI 4: Streak -->
  <line x1="378" y1="54" x2="378" y2="154" stroke="#D4CCB9" stroke-width="1"/>
  <line x1="386" y1="54" x2="450" y2="54" stroke="#111111" stroke-width="2.5"/>
  <text x="386" y="72" class="mono" font-size="9.3" font-weight="700" letter-spacing="0.9" fill="#5C5852">STREAK</text>
  {streak_svg}
  <text x="386" y="148" class="mono" font-size="8.8" fill="#5C5852">DAYS ACTIVE</text>

  <line x1="0" y1="174" x2="478" y2="174" stroke="#CFC7B8" stroke-width="1.2"/>

  <!-- Language Spectrum -->
  <text x="28" y="200" class="mono" font-size="9.8" font-weight="700" letter-spacing="1.3" fill="#111111">LANGUAGE SPECTRUM</text>
  <text x="450" y="200" text-anchor="end" class="mono" font-size="8.8" fill="#5C5852">BY BYTE VOLUME</text>

  <rect x="28" y="226" width="422" height="20" fill="#E6DEC9"/>
  <g clip-path="url(#lang-reveal)">
    {"".join(lang_bar_parts)}
  </g>
  <rect x="28" y="226" width="422" height="20" fill="none" stroke="#111111" stroke-width="1.5"/>

  <g class="mono" font-size="9" fill="#111111">
    {"".join(legend_parts)}
  </g>

  <!-- Monthly Cadence Chart -->
  <text x="506" y="68" class="mono" font-size="9.8" font-weight="700" letter-spacing="1.3" fill="#111111">{year_now} MONTHLY CADENCE</text>
  <text x="874" y="68" text-anchor="end" class="mono" font-size="9.3" font-weight="700" fill="#D62828">PEAK {peak_mon} · {peak_val}</text>

  <g stroke="#CFC7B8" stroke-width="1" stroke-dasharray="3 4">
    <line x1="506" y1="134" x2="874" y2="134"/>
    <line x1="506" y1="175" x2="874" y2="175"/>
    <line x1="506" y1="216" x2="874" y2="216"/>
  </g>
  <text x="499" y="137" text-anchor="end" class="mono" font-size="8.4" fill="#5C5852">{y_top}</text>
  <text x="499" y="178" text-anchor="end" class="mono" font-size="8.4" fill="#5C5852">{y_mid}</text>
  <text x="499" y="219" text-anchor="end" class="mono" font-size="8.4" fill="#5C5852">{y_low}</text>

  {"".join(monthly_bars_svg)}

  <line x1="502" y1="256" x2="874" y2="256" stroke="#111111" stroke-width="2"/>
  <text x="506" y="296" class="mono" font-size="8.8" fill="#5C5852">SOURCE: LIVE GITHUB GRAPHQL ACTIVITY · TOTAL {total_actions}</text>

  <rect x="1" y="1" width="898" height="316" fill="none" stroke="#111111" stroke-width="2"/>
</svg>
"""
    return svg, pub_count


def update_github_stamp(pub_count: int) -> None:
    stamp_path = ASSETS_DIR / "stamp-04-github.svg"
    label = f"{pub_count} PUBLIC REPOS ↗"
    svg = f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 218 56" width="218" height="56" role="img" aria-label="{label}">
  <title>{label}</title>
  <rect x="0" y="0" width="218" height="56" fill="#F2ECE0"/>
  <text x="14" y="20" font-family="{MONO_STACK}" font-size="8.6" font-weight="700" letter-spacing="0.9" fill="#5C5852">CODE // GITHUB</text>
  <text x="14" y="42" font-family="{SANS_STACK}" font-size="13.2" font-weight="700" fill="#111111">{label}</text>
  <rect x="1" y="1" width="216" height="54" fill="none" stroke="#111111" stroke-width="2"/>
</svg>
"""
    stamp_path.write_text(svg, encoding="utf-8")


def main() -> None:
    user = fetch_github_stats(USERNAME)
    svg, pub_count = build_telemetry_svg(user)
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = ASSETS_DIR / "02-telemetry.svg"
    out_path.write_text(svg, encoding="utf-8")
    update_github_stamp(pub_count)
    print(f"Updated {out_path} and stamp-04-github.svg ({pub_count} public repos)")


if __name__ == "__main__":
    main()
