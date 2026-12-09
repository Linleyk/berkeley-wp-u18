#!/usr/bin/env python3
"""Build the team site and calendar feed from schedule.csv.

To update the schedule, edit schedule.csv on GitHub and commit. The
"Build site" GitHub Action runs this script and commits the regenerated
index.html and schedule.ics, and Cloudflare then deploys them.
To build by hand instead, run
    python3 build.py

CSV columns: date (YYYY-MM-DD), title, start (HH:MM, 24h, optional),
end (HH:MM, optional), location (optional). Leave start and end blank
for all-day events. Times are Pacific time.
"""
import csv
import hashlib
import html
import pathlib
import sys
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

TEAM = "Berkeley Water Polo U18"
PACIFIC = ZoneInfo("America/Los_Angeles")
HERE = pathlib.Path(__file__).resolve().parent
UTC = timezone.utc
SCHEDULE = HERE / "schedule.csv"
REQUIRED_COLUMNS = ("date", "title", "start", "end")


def load_events():
    events = []
    errors = []
    # utf-8-sig tolerates the byte-order mark that Excel adds to CSV files.
    with open(SCHEDULE, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        columns = [c.strip().lower() for c in (reader.fieldnames or [])]
        missing = [c for c in REQUIRED_COLUMNS if c not in columns]
        if missing:
            sys.exit(f"{SCHEDULE.name}: missing column(s): {', '.join(missing)}")
        reader.fieldnames = columns
        for line, raw in enumerate(reader, start=2):
            row = {k: (v or "").strip() for k, v in raw.items() if k}
            if not any(row.values()):
                continue  # skip blank lines
            try:
                d = date.fromisoformat(row["date"])
                title = row["title"]
                if not title:
                    raise ValueError("title is empty")
                start, end = row["start"], row["end"]
                location = row.get("location", "")
                if start or end:
                    if not (start and end):
                        raise ValueError("give both start and end, or neither for an all-day event")
                    s = datetime.combine(d, datetime.strptime(start, "%H:%M").time(), PACIFIC)
                    e = datetime.combine(d, datetime.strptime(end, "%H:%M").time(), PACIFIC)
                    if e <= s:
                        raise ValueError("end must be after start")
                    events.append({"date": d, "title": title, "location": location,
                                   "start": s, "end": e, "allday": False})
                else:
                    events.append({"date": d, "title": title, "location": location,
                                   "start": None, "end": None, "allday": True})
            except ValueError as exc:
                errors.append(f"{SCHEDULE.name} line {line}: {exc}")
    if errors:
        sys.exit("\n".join(errors))
    if not events:
        sys.exit(f"{SCHEDULE.name}: no events found")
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
        if ev["location"]:
            lines.append("LOCATION:" + ics_escape(ev["location"]))
        lines.append("CATEGORIES:" + category(ev["title"]))
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(l) for l in lines) + "\r\n"


def time_label(ev):
    if ev["allday"]:
        return "All day"
    return f"{ev['start']:%-I:%M} – {ev['end']:%-I:%M %p}".replace(":00", "")


def display_title(title):
    """Drop the team prefix on the team's own page: "BWP U18 Practice" -> "Practice"."""
    for prefix in ("BWP U18 ", "Berkeley Water Polo U18 "):
        if title.startswith(prefix) and len(title) > len(prefix):
            return title[len(prefix):]
    return title


def group_events(events):
    """Merge back-to-back all-day events with the same title into one date range."""
    groups = []
    for ev in events:
        last = groups[-1] if groups else None
        if (last and ev["allday"] and last["allday"] and ev["title"] == last["title"]
                and ev["location"] == last["location"]
                and ev["date"] == last["last"] + timedelta(days=1)):
            last["last"] = ev["date"]
            continue
        groups.append({**ev, "first": ev["date"], "last": ev["date"]})
    return groups


def long_date(g):
    a, b = g["first"], g["last"]
    if a == b:
        return f"{a:%A, %B} {a.day}"
    if a.month == b.month:
        return f"{a:%A, %B} {a.day} – {b:%A} {b.day}"
    return f"{a:%A, %B} {a.day} – {b:%A, %B} {b.day}"


def ends_at(g):
    """The moment the event is over, as Unix milliseconds, so the page can hide it."""
    if g["allday"]:
        end = datetime.combine(g["last"] + timedelta(days=1), datetime.min.time(), PACIFIC)
    else:
        end = g["end"]
    return int(end.timestamp() * 1000)


def map_url(location):
    return "https://www.google.com/maps/search/?api=1&query=" + quote_plus(location)


def build_html(events):
    now = datetime.now(PACIFIC)
    groups = group_events(events)
    first_year, last_year = events[0]["date"].year, events[-1]["date"].year
    season = f"{first_year}–{str(last_year)[2:]}" if last_year != first_year else str(first_year)

    months = {}
    for g in groups:
        months.setdefault(g["first"].strftime("%B %Y"), []).append(g)

    sections = []
    for month, gs in months.items():
        items = []
        for g in gs:
            cat = category(g["title"])
            title = display_title(g["title"])
            a, b = g["first"], g["last"]
            if a == b:
                dow, day = f"{a:%a}", str(a.day)
            elif a.month == b.month:
                dow, day = f"{a:%a}–{b:%a}", f"{a.day}–{b.day}"
            else:
                dow, day = f"{a:%a}–{b:%a}", f"{a.day}–{b:%b} {b.day}"
            day_cls = "day" if a == b else ("day range long" if a.month != b.month else "day range")

            when = "" if a != b else time_label(g)
            place = g["location"].split(",")[0].strip() if g["location"] else ""
            meta = []
            if cat != "Practice":
                meta.append(f'<span class="cat">{cat}</span>')
            if when:
                meta.append(html.escape(when if cat == "Practice" or not g["allday"] else when.lower()))
            if place:
                meta.append(f'<span title="{html.escape(g["location"])}">{html.escape(place)}</span>')
            meta_html = ", ".join(meta)

            attrs = (f'data-until="{ends_at(g)}" data-title="{html.escape(title)}" '
                     f'data-date="{html.escape(long_date(g))}" '
                     f'data-time="{html.escape(time_label(g) if a == b else "")}" '
                     f'data-place="{html.escape(place)}" '
                     f'data-map="{html.escape(map_url(g["location"])) if g["location"] else ""}"')
            items.append(
                f'<li class="{cat.lower()}" {attrs}>'
                f'<time class="date" datetime="{a.isoformat()}"><span class="dow">{dow}</span>'
                f'<span class="{day_cls}">{day}</span></time>'
                f'<div class="info"><p class="title">{html.escape(title)}</p>'
                f'<p class="meta">{meta_html}</p></div>'
                f"</li>"
            )
        sections.append(f'<section class="month"><h2>{month}</h2>\n<ul>\n'
                        + "\n".join(items) + "\n</ul></section>")

    body = "\n".join(sections)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#0e3557">
<title>{html.escape(TEAM)} – Schedule</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@600;700&family=Barlow:wght@400;500;600&display=swap">
<style>
  :root {{
    --navy: #0e3557; --pool: #1d6aa5; --lane: #f2c230;
    --ink: #17232e; --muted: #5a6875; --line: #e3e8ed; --wash: #f3f6f9;
    --cond: "Barlow Condensed", "Arial Narrow", sans-serif;
    --body: "Barlow", system-ui, -apple-system, "Segoe UI", sans-serif;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font: 400 1rem/1.5 var(--body); color: var(--ink); background: #fff; }}
  a {{ color: var(--pool); text-underline-offset: .15em; }}
  a:focus-visible, .button:focus-visible {{ outline: 3px solid var(--lane); outline-offset: 2px; border-radius: 4px; }}
  .wrap {{ max-width: 40rem; margin: 0 auto; padding: 0 1.25rem; }}

  header {{ padding: 2.5rem 0 1.5rem; }}
  h1 {{ font: 700 2.4rem/1 var(--cond); color: var(--navy); margin: 0; letter-spacing: -.01em; }}
  .sub {{ margin: .4rem 0 1.25rem; color: var(--muted); }}
  .actions {{ display: flex; flex-wrap: wrap; align-items: center; gap: .5rem 1.25rem; }}
  .button {{ display: inline-block; background: var(--navy); color: #fff; text-decoration: none;
             font-weight: 600; padding: .65rem 1.2rem; border-radius: 6px; }}
  .button:hover {{ background: var(--pool); }}
  .actions a:not(.button) {{ font-size: .95rem; }}
  .note {{ font-size: .875rem; color: var(--muted); margin: .75rem 0 0; }}

  .next {{ background: var(--navy); color: #fff; border-radius: 10px; overflow: hidden; margin: .5rem 0 2rem; }}
  .next::before {{ content: ""; display: block; height: 6px;
                   background: repeating-linear-gradient(90deg, var(--lane) 0 18px, var(--pool) 18px 36px); }}
  .next-body {{ padding: 1.1rem 1.25rem 1.25rem; }}
  .next h2 {{ font: 500 .95rem/1.2 var(--body); color: #c9d8e6; margin: 0 0 .35rem; }}
  .next-title {{ font: 700 2rem/1.05 var(--cond); margin: 0 0 .5rem; }}
  .next p {{ margin: 0; }}
  .next a {{ color: #fff; font-weight: 600; }}
  .next .when {{ color: #e6eef5; }}

  .month h2 {{ font: 600 1.3rem/1.2 var(--cond); color: var(--navy); margin: 2rem 0 .25rem;
              padding-bottom: .4rem; border-bottom: 2px solid var(--navy); }}
  ul {{ list-style: none; margin: 0; padding: 0; }}
  li {{ display: grid; grid-template-columns: 4.5rem 1fr; gap: 1rem; align-items: center;
        padding: .8rem 0; border-bottom: 1px solid var(--line); }}
  .date {{ display: flex; flex-direction: column; line-height: 1; }}
  .dow {{ font-size: .8rem; color: var(--muted); margin-bottom: .2rem; }}
  .day {{ font: 600 1.7rem/1 var(--cond); color: var(--navy); }}
  .day.range {{ font-size: 1.35rem; white-space: nowrap; }}
  .day.long {{ font-size: 1.05rem; }}
  .title {{ margin: 0; font-weight: 500; }}
  .meta {{ margin: .1rem 0 0; font-size: .925rem; color: var(--muted); }}
  .cat {{ color: var(--pool); font-weight: 600; }}
  li:not(.practice) .title {{ font-weight: 600; color: var(--navy); }}
  li:not(.practice) {{ background: var(--wash); margin: 0 -.75rem; padding-left: .75rem; padding-right: .75rem;
                       border-radius: 6px; border-bottom-color: #fff; }}

  .empty {{ color: var(--muted); padding: 2rem 0; }}
  footer {{ color: var(--muted); font-size: .85rem; padding: 2.5rem 0 3rem; }}
  [hidden] {{ display: none !important; }}

  @media (max-width: 30rem) {{
    h1 {{ font-size: 2rem; }}
    li {{ grid-template-columns: 4rem 1fr; gap: .75rem; }}
  }}
</style>
</head>
<body>
<div class="wrap">
<header>
  <h1>{html.escape(TEAM)}</h1>
  <p class="sub">{season} season schedule. All times are Pacific.</p>
  <div class="actions">
    <a class="button" id="sub" href="schedule.ics">Subscribe to calendar</a>
    <a href="schedule.ics" download>Download .ics file</a>
  </div>
  <p class="note">Subscribed calendars update on their own when the schedule changes.</p>
</header>

<main>
  <section class="next" id="next" aria-labelledby="next-h" hidden>
    <div class="next-body">
      <h2 id="next-h">Up next</h2>
      <p class="next-title" id="next-title"></p>
      <p class="when" id="next-when"></p>
      <p id="next-place" hidden><a id="next-map" href="#"></a></p>
    </div>
  </section>
  {body}
  <p class="empty" id="empty" hidden>The season is over. Check back for next season's schedule.</p>
</main>

<footer>Last updated {now:%B} {now.day}, {now:%Y}</footer>
</div>
<script>
  (function () {{
    // Subscribe with webcal:// so calendar apps follow the feed instead of importing it once.
    var base = location.pathname.replace(/[^\\/]*$/, "");
    document.getElementById("sub").href = "webcal://" + location.host + base + "schedule.ics";

    // Hide events that are over, and feature the next one.
    var now = Date.now(), next = null;
    document.querySelectorAll("li[data-until]").forEach(function (li) {{
      if (Number(li.dataset.until) <= now) {{ li.hidden = true; }}
      else if (!next) {{ next = li; li.hidden = true; }}
    }});
    document.querySelectorAll(".month").forEach(function (m) {{
      if (!m.querySelector("li:not([hidden])")) m.hidden = true;
    }});
    if (!next) {{ document.getElementById("empty").hidden = false; return; }}
    var d = next.dataset;
    document.getElementById("next-title").textContent = d.title;
    document.getElementById("next-when").textContent = d.date + (d.time ? ", " + d.time : "");
    if (d.place) {{
      var a = document.getElementById("next-map");
      a.textContent = d.place;
      a.href = d.map;
      document.getElementById("next-place").hidden = false;
    }}
    document.getElementById("next").hidden = false;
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
