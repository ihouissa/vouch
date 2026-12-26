"""Projections of a complete cage and its selected bar mark."""
from __future__ import annotations

from itertools import product
import json
import math

from .analysis import AnalysisError
from ._analysis_bars import _path
from ._analysis_bar_clearance import shift
from ._analysis_loads import fingerprint
from ._analysis_views import _display_text, _Sheet
from ._exchange_geometry import solid


def _sample(pieces, step):
    points = [pieces[0].start]
    for piece in pieces:
        n = max(1, math.ceil(math.degrees(piece.angle)/step))
        points.extend(piece.at(i/n)[0] for i in range(1, n+1))
    return points


def _fit(project, points, cx, cy, width, height):
    xs, ys = zip(*(project(p) for p in points))
    scale = min(width/max(max(xs)-min(xs), 1e-12), height/max(max(ys)-min(ys), 1e-12))
    x0, y0 = (min(xs)+max(xs))/2, (min(ys)+max(ys))/2

    def place(point):
        x, y = project(point)
        return cx+scale*(x-x0), cy+scale*(y-y0)
    return place


def bar_sheet(request, report, mark=None, canvas=None):
    """Show a full local-axis view, then a projection of the selected path."""
    from .drawings import INK, PAPER, FILL, DIM, LINE

    data = report["result"]
    if report["input_sha256"] != fingerprint(request):
        raise AnalysisError("Stale reinforcement study")
    marks = data["schedule"]
    if mark is None:
        mark = max(sorted(marks), key=lambda k: len(marks[k]["bends"]))
    if not isinstance(mark, str) or mark not in marks:
        raise AnalysisError("Select a known bar mark")
    details = marks[mark]
    groups = data.get("groups") or request["input"]["groups"]
    host = solid(request["input"]["host"])
    sheet = _Sheet(report, "Projected bar paths. Independent review required.", canvas)
    line, text = sheet.line, sheet.text
    line([(10, 10), (584, 10), (584, 410), (10, 410)], INK, LINE["edge"], fill=PAPER)
    for y in (39, 352, 385):
        line([(10, y), (584, y)], DIM, LINE["edge"])
    line([(380, 39), (380, 352)], DIM, LINE["edge"])
    line([(10, 230), (380, 230)], DIM, LINE["edge"])
    text(18, 28, "VOUCH   /   Reinforcement paths", 8, bold=True)
    text(576, 27, "Mark   " + _display_text(mark, 34), 6, anchor="end")
    text(18, 53, "Host   " + _display_text(host.id, 24), 5.4, bold=True)
    text(372, 53, "Local XYZ   /   "+" x ".join(f"{d:.5g}" for d in host.size)+" m", anchor="end")

    def oblique(p):
        x, y, z = p
        return .86602540378*(x-y), .5*(x+y)-z

    corners = list(product(*[(0., d) for d in host.size]))
    parts = {key: _path(row, row["diameter_m"])[0] for key, row in groups.items()}
    paths = {key: _sample(pieces, 9.) for key, pieces in parts.items()}
    moved = {key: [shift(p, bar["offset_m"]) for p in paths[bar["mark"]]]
             for key, bar in data["bars"].items()}
    place = _fit(oblique, corners+[p for path in moved.values() for p in path], 195, 133, 331, 142)
    for corner in corners:
        for i in range(3):
            if corner[i] == 0.:
                far = list(corner)
                far[i] = host.size[i]
                line([place(corner), place(far)], DIM, LINE["grid"])
    for opening in host.voids:
        x, y, u, v = opening.rect
        if opening.centre is None:
            pts = [(x, y), (x, v), (u, v), (u, y)]
        else:
            a, b = opening.centre
            r = opening.size[0]/2
            pts = [(a+r*math.cos(n*math.pi/24), b+r*math.sin(n*math.pi/24)) for n in range(48)]
        for z in (0., host.size[2]):
            line([place((i, j, z)) for i, j in pts], DIM, LINE["edge"], fill=FILL)
    affected = set(data["affected_bars"])
    for uid, bar in sorted(data["bars"].items(), key=lambda row: (row[1]["mark"] == mark, row[0])):
        active = mark == bar["mark"]
        warning = uid in affected
        line([place(p) for p in moved[uid]], INK if active or warning else DIM,
             LINE["cut"]*1.35 if active else LINE["edge"], dashed=warning, close=False,
             **{"data-bar": json.dumps(uid, ensure_ascii=True)[1:-1]})
    text(18, 221, "Heavy lines show the selected mark. Dashed lines show bars that need review.")
    pieces = parts[mark]
    points = _sample(pieces, 3.)
    ranks = sorted(range(3), key=lambda n: max(p[n] for p in points)-min(p[n] for p in points), reverse=True)
    i, j = ranks[:2]
    text(18, 244, "First bar   /   " + "XYZ"[i] + " and " + "XYZ"[j] + " projection", 5.3, bold=True)
    text(372, 244, "Circles indicate bends. The square marks the start.", anchor="end")
    detail = _fit(lambda p: (p[i], -p[j]), points, 195, 290, 320, 70)
    line([detail(p) for p in points], INK, LINE["cut"]*1.8, close=False)
    x, y = detail(points[0])
    line([(x-1.8,y-1.8), (x+1.8,y-1.8), (x+1.8,y+1.8), (x-1.8,y+1.8)], INK, LINE["edge"], fill=INK)
    for p in pieces:
        if p.angle:
            sheet.circle(*detail(p.at(.5)[0]), 1.7, INK, LINE["cut"], PAPER)
    text(18, 341, "Widths are diagrammatic. Check all dimensions on the local 3D path.")
    text(390, 53, "Bar schedule   /   geometric length", 5.3, bold=True)

    def millimetres(value):
        return "-" if value is None else f"{1000*value:.7g}"

    rows = [
        ("Material", _display_text(details["material"], 19)),
        ("Count", str(details["bar_count"])),
        ("Diameter (mm)", millimetres(details["diameter_m"])),
        ("Centre step (mm)", millimetres(details["spacing_m"])),
        ("Minimum outer cover (mm)", millimetres(details["minimum_cover_m"])),
        ("Minimum inside radius (mm)", millimetres(details["minimum_inside_radius_m"])),
        ("Straight length (mm)", millimetres(details["straight_m"])),
        ("Bend length (mm)", millimetres(details["curved_m"])),
        ("Length per bar (mm)", millimetres(details["cut_length_m"])),
        ("Total length (m)", f"{details['total_m']:.7g}"),
        ("Total mass (kg)", f"{details['mass_kg']:.7g}"),
    ]
    for idx, (label, value) in enumerate(rows):
        y = 70+12*idx
        text(390, y, label, colour=DIM)
        text(575, y, value, anchor="end", bold=True)
        line([(390, y+3), (575, y+3)], DIM, LINE["grid"])
    bends = details["bends"]
    text(390, 207, f"Signed bends   /   {len(bends)} total", 5., bold=True)
    runs = [f"{b['angle_deg']:+.4g}" for b in bends]
    for i in (0, 8):
        if i < len(runs):
            text(390, 219+i*1.3, "   ".join(runs[i:i+8])+"   deg", 3.8)
    stock = ("No stock length supplied." if not data["stock_checked"] else
             "This bar exceeds stock length." if details["exceeds_stock_length"] else
             "Within the stated stock length.")
    text(390, 244, stock, bold=details["exceeds_stock_length"])
    text(390, 263, f"All marks   /   {data['total_bars']} bars", 5.1, bold=True)
    text(390, 276, f"{sum(data['counts'].values())} warnings on {len(affected)} bars", bold=bool(affected))
    gap = data["minimum_bar_gap"]
    if gap:
        text(390, 289, f"Bar gap bound   {millimetres(gap['measured_m'])} to {millimetres(gap['upper_m'])} mm")
    if data["minimum_opening_cover"]:
        text(390, 302, "Opening cover bound   "+millimetres(data["minimum_opening_cover"]["measured_m"])+" mm")
    text(390, 318, "No splice, anchorage or resistance check.")
    text(390, 333, "Source   " + _display_text(details["source"], 35), 4., colour=DIM)
    text(18, 366, "Source    " + _display_text(report["source"], 68))
    text(576, 366, "Revision    " + _display_text(report["revision"], 28), anchor="end")
    text(18, 377, "Input SHA-256    " + report["input_sha256"], 3.8, colour=DIM)
    text(576, 377, "Host    " + data["host_sha256"][:20], 3.8, anchor="end", colour=DIM)
    text(18, 400, "Review only. Independent engineering review required.", 5.4, bold=True)
    text(576, 400, "A2    /    Diagram only    /    BAR-02", anchor="end")
    return sheet.finish()
