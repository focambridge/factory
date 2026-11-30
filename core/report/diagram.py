"""The functional diagram: boxes and labelled arrows, laid out top to bottom.

A small layered layout, so no Graphviz or browser is needed: each box goes in
the row after the boxes that point at it, rows are reordered to reduce
crossings, arrows that point back up go round the right-hand side. The result
is a reportlab Drawing that the PDF places like a picture.
"""
from __future__ import annotations

from dataclasses import dataclass

from reportlab.graphics.shapes import Drawing, Ellipse, Line, Path, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.pdfbase.pdfmetrics import stringWidth

FONT, BOLD = "Helvetica", "Helvetica-Bold"
STYLE = {   # kind: (fill, border, caption)
    "actor": ("#FFF4E6", "#E8590C", "person"),
    "ui": ("#E7F5FF", "#1C7ED6", "screen"),
    "component": ("#EDF2FF", "#4263EB", "code"),
    "service": ("#F3F0FF", "#7048E8", "service"),
    "data": ("#EBFBEE", "#2F9E44", "data"),
    "external": ("#F1F3F5", "#868E96", "outside"),
    "output": ("#FFF9DB", "#E67700", "output"),
}
INK = colors.HexColor("#343A40")
EDGE = colors.HexColor("#5C677D")


@dataclass
class Box:
    id: str
    label: str
    kind: str
    layer: int = 0
    order: float = 0.0
    x: float = 0.0
    y: float = 0.0          # top edge, measured downwards from the top of the drawing
    w: float = 0.0
    h: float = 0.0
    lines: tuple = ()


def wrap(label: str, width: float, size: float, font: str = BOLD, max_lines: int = 3) -> list:
    words, lines, line = label.split(), [], ""
    for word in words:
        trial = f"{line} {word}".strip()
        if stringWidth(trial, font, size) <= width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        while lines[-1] and stringWidth(lines[-1] + "...", font, size) > width:
            lines[-1] = lines[-1][:-1]
        lines[-1] += "..."
    return lines or [""]


def layers(nodes: list, edges: list) -> dict:
    """node id -> row, with cycles broken (arrows back up do not push boxes down)."""
    ids = [n["id"] for n in nodes]
    out = {i: [e["to"] for e in edges if e["from"] == i] for i in ids}
    kind = {n["id"]: n["kind"] for n in nodes}
    order = sorted(ids, key=lambda i: (kind[i] != "actor", ids.index(i)))
    state: dict = {}
    forward = set()

    def visit(i):
        state[i] = 1
        for j in out[i]:
            if state.get(j) is None:
                forward.add((i, j))
                visit(j)
            elif state[j] == 2:
                forward.add((i, j))
            # state 1: a back arrow, ignored for rows
        state[i] = 2

    for i in order:
        if state.get(i) is None:
            visit(i)
    row = {i: 0 for i in ids}
    for _ in range(len(ids)):
        changed = False
        for a, b in forward:
            if row[b] < row[a] + 1:
                row[b] = row[a] + 1
                changed = True
        if not changed:
            break
    return row


DUMMY_W = 12.0


def layout(diagram: dict, width: float) -> tuple:
    """(boxes by id, chains, back arrows, height). Positions in points, y from the top.

    An arrow that skips rows gets an invisible waypoint in each row it crosses
    (kind "dummy"), so it is routed through a gap instead of over a box.
    chains: [(edge, [node ids from start to end])] for arrows going down.
    """
    nodes, edges = diagram.get("nodes") or [], diagram.get("edges") or []
    row = layers(nodes, edges)
    boxes = {n["id"]: Box(n["id"], n["label"], n["kind"], row[n["id"]], i) for i, n in enumerate(nodes)}
    chains, back = [], []
    for e in edges:
        a, b = row[e["from"]], row[e["to"]]
        if b > a:
            path = [e["from"]]
            for r in range(a + 1, b):
                did = f"~{len(boxes)}"
                boxes[did] = Box(did, "", "dummy", r, boxes[e["from"]].order)
                path.append(did)
            chains.append((e, path + [e["to"]]))
        else:
            back.append(e)
    rows: dict = {}
    for b in boxes.values():
        rows.setdefault(b.layer, []).append(b)
    neighbours: dict = {i: [] for i in boxes}
    for _, path in chains:
        for u, v in zip(path, path[1:]):
            neighbours[u].append(v)
            neighbours[v].append(u)
    # Reduce crossings: order each row by the average position of its neighbours, a few sweeps.
    for sweep in range(6):
        for r in (sorted(rows) if sweep % 2 == 0 else sorted(rows, reverse=True)):
            for b in rows[r]:
                ns = [boxes[n].order for n in neighbours[b.id] if boxes[n].layer != r]
                b.order = sum(ns) / len(ns) if ns else b.order
            rows[r].sort(key=lambda b: b.order)
            for k, b in enumerate(rows[r]):
                b.order = k
    gap, lane = 16.0, 34.0                      # lane: room on the right for arrows going back up
    usable = width - lane
    size = 8.5
    y = 6.0
    for r in sorted(rows):
        items = rows[r]
        real = [b for b in items if b.kind != "dummy"]
        dummies = len(items) - len(real)
        bw = min(118.0, (usable - gap * (len(items) - 1) - DUMMY_W * dummies) / max(1, len(real)))
        for b in items:
            b.w = DUMMY_W if b.kind == "dummy" else bw
            b.lines = () if b.kind == "dummy" else tuple(wrap(b.label, bw - 12, size))
        bh = max([26.0 + 10.0 * (len(b.lines) - 1) + 9 for b in real] or [26.0])
        total = sum(b.w for b in items) + gap * (len(items) - 1)
        x = (usable - total) / 2
        for b in items:
            b.x, b.y, b.h = x, y, bh
            x += b.w + gap
        y += bh + 46.0
    return boxes, chains, back, y - 46.0 + 8.0


def _arrowhead(d: Drawing, x: float, y: float, dx: float, dy: float, colour) -> None:
    length = (dx * dx + dy * dy) ** 0.5 or 1.0
    ux, uy = dx / length, dy / length
    size = 5.5
    left = (x - ux * size - uy * size * 0.55, y - uy * size + ux * size * 0.55)
    right = (x - ux * size + uy * size * 0.55, y - uy * size - ux * size * 0.55)
    d.add(Polygon([x, y, left[0], left[1], right[0], right[1]], fillColor=colour, strokeColor=colour,
                  strokeWidth=0.5))


def _label(d: Drawing, x: float, y: float, text: str) -> None:
    if not text:
        return
    size = 6.8
    w = stringWidth(text, FONT, size) + 6
    d.add(Rect(x - w / 2, y - 4.5, w, 10, rx=3, ry=3, fillColor=colors.white,
               strokeColor=colors.HexColor("#DEE2E6"), strokeWidth=0.5))
    d.add(String(x, y - 1.8, text, fontName=FONT, fontSize=size, fillColor=EDGE, textAnchor="middle"))


def drawing(diagram: dict, width: float = 480.0) -> Drawing:
    boxes, chains, back, height = layout(diagram, width)
    real = [b for b in boxes.values() if b.kind != "dummy"]
    kinds_used = sorted({b.kind for b in real}, key=lambda k: list(STYLE).index(k) if k in STYLE else 99)
    legend_h = 18.0
    d = Drawing(width, height + legend_h)
    top = height + legend_h

    def Y(y):  # top-down to reportlab's bottom-up
        return top - y

    # Ports: spread several arrows along a box's bottom (leaving) or top (arriving) edge.
    outs: dict = {}
    ins: dict = {}
    for e, path in chains:
        outs.setdefault(path[0], []).append((path[1], e["to"], id(e)))
        ins.setdefault(path[-1], []).append((path[-2], e["from"], id(e)))

    def port(box_id, group, key, bottom):
        box = boxes[box_id]
        items = sorted(group, key=lambda x: (boxes[x[0]].x, boxes[x[1]].x))
        k = [x[2] for x in items].index(key)
        return box.x + box.w * (k + 1) / (len(items) + 1), box.y + (box.h if bottom else 0)

    label_spots = []
    for e, path in chains:
        x1, y1 = port(path[0], outs[path[0]], id(e), True)
        x2, y2 = port(path[-1], ins[path[-1]], id(e), False)
        y2 -= 1.5
        points = [(x1, y1)]
        for did in path[1:-1]:
            w = boxes[did]
            points += [(w.x + w.w / 2, w.y), (w.x + w.w / 2, w.y + w.h)]
        points.append((x2, y2))
        p = Path(strokeColor=EDGE, strokeWidth=0.9, fillColor=None)
        p.moveTo(points[0][0], Y(points[0][1]))
        for k in range(0, len(points) - 1, 2):
            (ax, ay), (bx, by) = points[k], points[k + 1]
            mid = (ay + by) / 2
            p.curveTo(ax, Y(mid), bx, Y(mid), bx, Y(by))
            if k + 2 < len(points):
                p.lineTo(points[k + 2][0], Y(points[k + 2][1]))
        d.add(p)
        _arrowhead(d, x2, Y(y2), 0, -1, EDGE)
        (ax, ay), (bx, by) = points[0], points[1]
        label_spots.append(((ax + bx) / 2, Y((ay + by) / 2), e.get("label", "")))

    lane_x = max((b.x + b.w for b in boxes.values()), default=width) + 12

    def rightmost(box):
        return not any(o.layer == box.layer and o.kind != "dummy" and o.x > box.x for o in boxes.values())

    for n, e in enumerate(back, start=1):
        # Back up (or sideways), round the right-hand side. A box with another box to its right
        # is left from its top (and entered from its bottom), so the arrow never crosses a box.
        a, b = boxes[e["from"]], boxes[e["to"]]
        lx = min(width - 4, lane_x + 7 * (n - 1))
        p = Path(strokeColor=EDGE, strokeWidth=0.9, fillColor=None, strokeDashArray=[3, 2])
        if rightmost(a):
            y1 = a.y + a.h * 0.62
            p.moveTo(a.x + a.w, Y(y1))
        else:
            sx, y1 = a.x + a.w * 0.82, a.y - 13 - 3 * n
            p.moveTo(sx, Y(a.y))
            p.lineTo(sx, Y(y1))
        p.lineTo(lx, Y(y1))
        if rightmost(b):
            y2 = b.y + b.h * 0.38
            p.lineTo(lx, Y(y2))
            p.lineTo(b.x + b.w + 1.5, Y(y2))
            d.add(p)
            _arrowhead(d, b.x + b.w + 1.5, Y(y2), -1, 0, EDGE)
        else:
            tx, y2 = b.x + b.w * 0.82, b.y + b.h + 13 + 3 * n
            p.lineTo(lx, Y(y2))
            p.lineTo(tx, Y(y2))
            p.lineTo(tx, Y(b.y + b.h + 1.5))
            d.add(p)
            _arrowhead(d, tx, Y(b.y + b.h + 1.5), 0, 1, EDGE)
        label_spots.append((lx, Y((y1 + y2) / 2), e.get("label", "")))

    for b in real:
        fill, border, caption = STYLE.get(b.kind, STYLE["component"])
        fill, border = colors.HexColor(fill), colors.HexColor(border)
        if b.kind == "data":
            rx = 7
            d.add(Rect(b.x, Y(b.y + b.h - rx / 2), b.w, b.h - rx, fillColor=fill, strokeColor=None))
            d.add(Line(b.x, Y(b.y + rx / 2), b.x, Y(b.y + b.h - rx / 2), strokeColor=border, strokeWidth=1))
            d.add(Line(b.x + b.w, Y(b.y + rx / 2), b.x + b.w, Y(b.y + b.h - rx / 2), strokeColor=border,
                       strokeWidth=1))
            d.add(Ellipse(b.x + b.w / 2, Y(b.y + b.h - rx / 2), b.w / 2, rx / 2, fillColor=fill, strokeColor=border,
                          strokeWidth=1))
            d.add(Ellipse(b.x + b.w / 2, Y(b.y + rx / 2), b.w / 2, rx / 2, fillColor=fill, strokeColor=border,
                          strokeWidth=1))
        else:
            r = b.h / 2 if b.kind == "actor" else 5
            d.add(Rect(b.x, Y(b.y + b.h), b.w, b.h, rx=min(r, 13), ry=min(r, 13), fillColor=fill,
                       strokeColor=border, strokeWidth=1.6 if b.kind == "output" else 1))
        n = len(b.lines)
        first = b.y + b.h / 2 - (n - 1) * 5 + (-1.5 if b.kind == "data" else 1.5)
        for k, line in enumerate(b.lines):
            d.add(String(b.x + b.w / 2, Y(first + k * 10) - 2, line, fontName=BOLD, fontSize=8.5, fillColor=INK,
                         textAnchor="middle"))
        d.add(String(b.x + b.w / 2, Y(b.y + b.h) + (6.5 if b.kind == "data" else 3), caption, fontName=FONT,
                     fontSize=5.5, fillColor=border, textAnchor="middle"))

    for x, y, text in label_spots:
        _label(d, x, y, text)

    x = 0.0
    for k in kinds_used:
        fill, border, caption = STYLE.get(k, STYLE["component"])
        d.add(Rect(x, 4, 10, 8, rx=2, ry=2, fillColor=colors.HexColor(fill), strokeColor=colors.HexColor(border),
                   strokeWidth=0.8))
        d.add(String(x + 13, 5.5, caption, fontName=FONT, fontSize=7, fillColor=INK))
        x += 22 + stringWidth(caption, FONT, 7)
    if back:
        d.add(Line(x + 4, 8, x + 18, 8, strokeColor=EDGE, strokeWidth=0.9, strokeDashArray=[3, 2]))
        d.add(String(x + 22, 5.5, "goes back to", fontName=FONT, fontSize=7, fillColor=INK))
    return d
