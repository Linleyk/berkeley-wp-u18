#!/usr/bin/env python3
"""Build the team site and calendar feed from data/schedule.csv.

To update the schedule: edit data/schedule.csv, then run
    python3 build.py
which rewrites index.html and schedule.ics. Upload both files (and
schedule.ics must stay at the same path as index.html).

CSV columns: date (YYYY-MM-DD), title, start (HH:MM, 24h, optional),
end (HH:MM, optional). Leave start and end blank for all-day events.
Times are Pacific time.
"""
import csv
import hashlib
import html
import pathlib
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

TEAM = "Berkeley Water Polo U18"
PACIFIC = ZoneInfo("America/Los_Angeles")
HERE = pathlib.Path(__file__).resolve().parent
UTC = timezone.utc


def load_events():
    events = []
    with open(HERE / "data" / "schedule.csv", newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            d = date.fromisoformat(row["date"].strip())
            title = row["title"].strip()
            start = (row.get("start") or "").strip()
            end = (row.get("end") or "").strip()
            if start:
                s = datetime.combine(d, datetime.strptime(start, "%H:%M").time(), PACIFIC)
                e = datetime.combine(d, datetime.strptime(end, "%H:%M").time(), PACIFIC)
                events.append({"date": d, "title": title, "start": s, "end": e, "allday": False})
            else:
                events.append({"date": d, "title": title, "start": None, "end": None, "allday": True})
    events.sort(key=lambda ev: (ev["date"], ev["start"] or datetime.min.replace(tzinfo=PACIFIC)))
    return events


def category(title):
    t = title.lower()
    if t.startswith(("legends", "bwp u18")):
        return "Practice"
    if t.startswith(("fly", "drive")):
        return "Travel"
    if "training" in t:
        return "Training"
    return "Tournament"


def ics_escape(text):
    return (text.replace("\\", "\\\\").replace(";", "\\;")
                .replace(",", "\\,").replace("\n", "\\n"))


def fold(line):
    """Fold a content line to 75 octets per RFC 5545."""
    out = []
    while len(line.encode("utf-8")) > 75:
        cut = 75
        while len(line[:cut].encode("utf-8")) > 75:
            cut -= 1
        out.append(line[:cut])
        line = " " + line[cut:]
    out.append(line)
    return "\r\n".join(out)


def build_ics(events):
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:-//{TEAM}//Team Schedule//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{ics_escape(TEAM)}",
        "X-WR-TIMEZONE:America/Los_Angeles",
        "REFRESH-INTERVAL;VALUE=DURATION:PT6H",
        "X-PUBLISHED-TTL:PT6H",
    ]
    for ev in events:
        key = f"{ev['date'].isoformat()}|{ev['title']}|{ev['start'] or ''}"
        uid = hashlib.sha1(key.encode("utf-8")).hexdigest()[:20] + "@berkeley-wp-u18"
        lines.append("BEGIN:VEVENT")
        lines.append(f"UID:{uid}")
        lines.append(f"DTSTAMP:{stamp}")
        if ev["allday"]:
            lines.append(f"DTSTART;VALUE=DATE:{ev['date'].strftime('%Y%m%d')}")
            nxt = ev["date"] + timedelta(days=1)
            lines.append(f"DTEND;VALUE=DATE:{nxt.strftime('%Y%m%d')}")
        else:
            lines.append("DTSTART:" + ev["start"].astimezone(UTC).strftime("%Y%m%dT%H%M%SZ"))
            lines.append("DTEND:" + ev["end"].astimezone(UTC).strftime("%Y%m%dT%H%M%SZ"))
        lines.append("SUMMARY:" + ics_escape(ev["title"]))
        lines.append("CATEGORIES:" + category(ev["title"]))
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(l) for l in lines) + "\r\n"


def time_label(ev):
    if ev["allday"]:
        return "All day"
    return f"{ev['start']:%-I:%M} – {ev['end']:%-I:%M %p}".replace(":00", "")


def build_html(events):
    now = datetime.now(PACIFIC)
    months = {}
    for ev in events:
        months.setdefault(ev["date"].strftime("%B %Y"), []).append(ev)

    sections = []
    for month, evs in months.items():
        items = []
        for ev in evs:
            cat = category(ev["title"]).lower()
            items.append(
                f'<li class="{cat}">'
                f'<span class="when">{ev["date"]:%a %b} {ev["date"].day}</span>'
                f'<span class="time">{html.escape(time_label(ev))}</span>'
                f'<span class="what">{html.escape(ev["title"])}</span>'
                f'<span class="tag">{category(ev["title"])}</span>'
                f"</li>"
            )
        sections.append(f"<h2>{month}</h2>\n<ul>\n" + "\n".join(items) + "\n</ul>")

    body = "\n".join(sections)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(TEAM)} – Schedule</title>
<style>
  body {{ font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; margin: 0; background: #f4f7fa; color: #1b2a38; }}
  header {{ background: #0b4f6c; color: #fff; padding: 2rem 1rem; text-align: center; }}
  header h1 {{ margin: 0 0 .4rem; font-size: 1.8rem; }}
  header p {{ margin: 0; opacity: .85; }}
  main {{ max-width: 720px; margin: 0 auto; padding: 1.5rem 1rem 3rem; }}
  .subscribe {{ display: flex; gap: .75rem; flex-wrap: wrap; justify-content: center; margin: 1.25rem 0 .5rem; }}
  .subscribe a {{ background: #0b4f6c; color: #fff; text-decoration: none; padding: .6rem 1.1rem; border-radius: 999px; font-weight: 600; }}
  .subscribe a.alt {{ background: #fff; color: #0b4f6c; border: 1px solid #0b4f6c; }}
  .hint {{ text-align: center; font-size: .9rem; color: #52606d; margin-bottom: 1.5rem; }}
  h2 {{ margin: 2rem 0 .5rem; font-size: 1.2rem; color: #0b4f6c; border-bottom: 2px solid #d6e2ea; padding-bottom: .3rem; }}
  ul {{ list-style: none; padding: 0; margin: 0; }}
  li {{ display: grid; grid-template-columns: 6.5rem 9.5rem 1fr auto; gap: .5rem; align-items: center;
        background: #fff; padding: .6rem .8rem; margin-bottom: .4rem; border-radius: 8px; border-left: 4px solid #9fb3c2; }}
  li.practice {{ border-left-color: #2a9d8f; }}
  li.tournament {{ border-left-color: #e76f51; }}
  li.travel {{ border-left-color: #8d6cab; }}
  li.training {{ border-left-color: #f4a261; }}
  .when {{ font-weight: 600; }}
  .time {{ color: #52606d; font-size: .92rem; }}
  .tag {{ font-size: .75rem; text-transform: uppercase; letter-spacing: .05em; color: #52606d; }}
  footer {{ text-align: center; font-size: .85rem; color: #52606d; padding: 1rem; }}
  @media (max-width: 560px) {{
    li {{ grid-template-columns: 1fr; gap: .15rem; }}
    .tag {{ justify-self: start; }}
  }}
</style>
</head>
<body>
<header>
  <h1>{html.escape(TEAM)}</h1>
  <p>Practice and game schedule · Times are Pacific</p>
</header>
<main>
  <div class="subscribe">
    <a id="sub" href="#">Subscribe to calendar</a>
    <a class="alt" href="schedule.ics">Download .ics</a>
  </div>
  <p class="hint">Subscribing keeps your calendar updated automatically. Google Calendar may take several hours to pick up changes.</p>
  {body}
</main>
<footer>Last updated {now:%B} {now.day}, {now:%Y}</footer>
<script>
  // Build a webcal:// link that points at schedule.ics next to this page,
  // so calendar apps subscribe instead of downloading once.
  (function () {{
    var base = location.pathname.replace(/[^\\/]*$/, "");
    document.getElementById("sub").href = "webcal://" + location.host + base + "schedule.ics";
  }})();
</script>
</body>
</html>
"""


def main():
    events = load_events()
    (HERE / "schedule.ics").write_bytes(build_ics(events).encode("utf-8"))
    (HERE / "index.html").write_text(build_html(events), encoding="utf-8")
    print(f"Built {len(events)} events -> index.html, schedule.ics")


if __name__ == "__main__":
    main()
