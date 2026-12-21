"""Lay out a report card as a PDF (A4, reportlab).

Order: header, at a glance, what is being built, how to use, the tickets in
this run, how it works (functional diagram, explanation, code map), each
ticket in detail, sections from the project's modules, run details. Every page
has a footer with the project, the run and the page number.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import (CondPageBreak, Flowable, Image, KeepTogether, ListFlowable, ListItem, PageBreak,
                                Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle)

from . import content as ct
from . import diagram as dg

PAGE_W, PAGE_H = A4
MARGIN_X, MARGIN_TOP, MARGIN_BOTTOM = 17 * mm, 15 * mm, 18 * mm
WIDTH = PAGE_W - 2 * MARGIN_X

NAVY = colors.HexColor("#1B2540")
ACCENT = colors.HexColor("#3D5AFE")
INK = colors.HexColor("#212529")
MUTED = colors.HexColor("#6C757D")
RULE = colors.HexColor("#DEE2E6")
PANEL = colors.HexColor("#F4F6FB")
USE_PANEL = colors.HexColor("#EEF6FF")
TONES = {   # tone: (background, text)
    "good": ("#E6F4EA", "#1E7B34"), "warn": ("#FFF4E0", "#9C5700"), "bad": ("#FDECEC", "#B42318"),
    "info": ("#E8EEFF", "#2B44C4"), "muted": ("#F1F3F5", "#495057"),
}
RESULT = {"pass": ("Passed", "good"), "fail": ("Failed", "bad"), "manual": ("Person checks", "warn"),
          "indirect": ("Passed (by test run)", "good"), "skipped": ("Skipped", "muted"),
          "timeout": ("Timed out", "bad"), "forbidden": ("Not allowed", "bad"), "-": ("Not run", "muted")}
REPLACE = {"→": "->", "←": "<-", "↔": "<->", "⇒": "=>", "≤": "<=", "≥": ">=",
           "≠": "!=", "✓": "yes", "✔": "yes", "✗": "no", "✘": "no", "−": "-",
           " ": " ", " ": " ", "​": "", "‑": "-", "‐": "-"}


# ------------------------------------------------------------------ text

def clean(value) -> str:
    """Text the built-in PDF fonts can show (they cover Western European characters)."""
    out = []
    for ch in str(value or ""):
        if ch in REPLACE:
            out.append(REPLACE[ch])
            continue
        try:
            ch.encode("cp1252")
            out.append(ch)
        except UnicodeEncodeError:
            plain = unicodedata.normalize("NFKD", ch).encode("ascii", "ignore").decode()
            out.append(plain or "?")
    return "".join(out)


def rich(value) -> str:
    """Escaped text with `code` and **bold** from Markdown."""
    s = escape(clean(value))
    s = re.sub(r"`([^`]+)`", r'<font face="Courier" size="8.6" color="#334155">\1</font>', s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", s)
    return s


def plain_markdown(value: str, limit: int = 900) -> str:
    """Markdown as one readable paragraph: headings, bullets and emphasis removed."""
    lines = []
    for line in str(value or "").splitlines():
        line = re.sub(r"^\s*(#+|[-*]|\d+\.)\s+", "", line).strip()
        if line:
            lines.append(line)
    s = " ".join(lines)
    return s if len(s) <= limit else s[:limit].rsplit(" ", 1)[0] + " ..."


def money(v) -> str:
    return f"${v:.2f}" if isinstance(v, (int, float)) and v else "-"


# ----------------------------------------------------------------- styles

def styles() -> dict:
    base = ParagraphStyle("body", fontName="Helvetica", fontSize=9.6, leading=13.8, textColor=INK,
                          alignment=TA_LEFT, splitLongWords=1)
    s = {"body": base}
    s["small"] = ParagraphStyle("small", parent=base, fontSize=8.4, leading=11.6)
    s["muted"] = ParagraphStyle("muted", parent=base, fontSize=8.6, leading=12, textColor=MUTED)
    s["lead"] = ParagraphStyle("lead", parent=base, fontSize=11, leading=16)
    s["h1"] = ParagraphStyle("h1", parent=base, fontName="Helvetica-Bold", fontSize=15, leading=19, textColor=NAVY,
                             spaceBefore=0, spaceAfter=0)
    s["h2"] = ParagraphStyle("h2", parent=base, fontName="Helvetica-Bold", fontSize=11.4, leading=15,
                             textColor=NAVY, spaceBefore=8, spaceAfter=3)
    s["h3"] = ParagraphStyle("h3", parent=base, fontName="Helvetica-Bold", fontSize=9.8, leading=13, textColor=NAVY,
                             spaceBefore=7, spaceAfter=2)
    s["label"] = ParagraphStyle("label", parent=base, fontName="Helvetica-Bold", fontSize=7.2, leading=10,
                                textColor=MUTED)
    s["cell"] = ParagraphStyle("cell", parent=base, fontSize=8.6, leading=11.8)
    s["cellb"] = ParagraphStyle("cellb", parent=s["cell"], fontName="Helvetica-Bold")
    s["code"] = ParagraphStyle("code", parent=base, fontName="Courier", fontSize=8.4, leading=11, textColor=INK)
    s["stat"] = ParagraphStyle("stat", parent=base, fontName="Helvetica-Bold", fontSize=15, leading=18, textColor=NAVY)
    s["statl"] = ParagraphStyle("statl", parent=base, fontSize=7.6, leading=10, textColor=MUTED)
    s["title"] = ParagraphStyle("title", parent=base, fontName="Helvetica-Bold", fontSize=22, leading=26,
                                textColor=colors.white)
    s["kicker"] = ParagraphStyle("kicker", parent=base, fontName="Helvetica-Bold", fontSize=8, leading=11,
                                 textColor=colors.HexColor("#9FB0FF"))
    s["onnavy"] = ParagraphStyle("onnavy", parent=base, fontSize=9.4, leading=13.5,
                                 textColor=colors.HexColor("#E3E8F7"))
    return s


ST = styles()


def P(text, style="body") -> Paragraph:
    return Paragraph(text, ST[style] if isinstance(style, str) else style)


class Chip(Flowable):
    """A small rounded label, e.g. a result or a status."""

    def __init__(self, text: str, tone: str = "muted", size: float = 7.6):
        super().__init__()
        self.text, self.tone, self.size = clean(text), tone, size
        self.width = stringWidth(self.text, "Helvetica-Bold", size) + 12
        self.height = size + 6

    def wrap(self, aw, ah):
        return self.width, self.height

    def draw(self):
        bg, fg = TONES.get(self.tone, TONES["muted"])
        c = self.canv
        c.setFillColor(colors.HexColor(bg))
        c.roundRect(0, 0, self.width, self.height, self.height / 2, stroke=0, fill=1)
        c.setFillColor(colors.HexColor(fg))
        c.setFont("Helvetica-Bold", self.size)
        c.drawCentredString(self.width / 2, 3.6, self.text)


class SectionTitle(Flowable):
    """A numbered section heading with an accent bar."""

    def __init__(self, number: str, text: str):
        super().__init__()
        self.number, self.text = number, clean(text)
        self.height = 26

    def wrap(self, aw, ah):
        self.width = aw
        return aw, self.height

    def draw(self):
        c = self.canv
        c.setFillColor(ACCENT)
        c.roundRect(0, 5, 4, 15, 1.5, stroke=0, fill=1)
        c.setFillColor(MUTED)
        c.setFont("Helvetica-Bold", 9)
        c.drawString(12, 9, self.number)
        c.setFillColor(NAVY)
        c.setFont("Helvetica-Bold", 15)
        c.drawString(12 + stringWidth(self.number, "Helvetica-Bold", 9) + 6, 8, self.text)
        c.setStrokeColor(RULE)
        c.setLineWidth(0.6)
        c.line(0, 1, self.width, 1)


def section(number: int, title: str) -> list:
    return [CondPageBreak(90), Spacer(1, 10), SectionTitle(str(number), title), Spacer(1, 6)]


def bullets(items: list, style: str = "body", start=None) -> ListFlowable | Spacer:
    items = [i for i in items if str(i).strip()]
    if not items:
        return Spacer(1, 0)
    flow = [ListItem(P(rich(i), style), leftIndent=12, value=k + 1 if start else None) for k, i in enumerate(items)]
    return ListFlowable(flow, bulletType="1" if start else "bullet", start=start, leftIndent=12, bulletFontSize=7,
                        bulletColor=MUTED, bulletOffsetY=-1 if not start else 0)


def grid(rows: list, widths: list, header: bool = True, zebra: bool = True, pad: float = 4.2) -> Table:
    t = Table(rows, colWidths=widths, repeatRows=1 if header else 0, hAlign="LEFT")
    style = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), pad),
             ("RIGHTPADDING", (0, 0), (-1, -1), pad), ("TOPPADDING", (0, 0), (-1, -1), 3.6),
             ("BOTTOMPADDING", (0, 0), (-1, -1), 4.2), ("LINEBELOW", (0, 0), (-1, -1), 0.4, RULE)]
    if header:
        style += [("BACKGROUND", (0, 0), (-1, 0), PANEL), ("LINEBELOW", (0, 0), (-1, 0), 0.8, RULE)]
    if zebra:
        for r in range(1 if header else 0, len(rows)):
            if (r - (1 if header else 0)) % 2 == 1:
                style.append(("BACKGROUND", (0, r), (-1, r), colors.HexColor("#FAFBFD")))
    t.setStyle(TableStyle(style))
    return t


def head(*names) -> list:
    return [P(escape(n.upper()), "label") for n in names]


INNER = WIDTH - 24     # usable width inside a panel


def code_box(command: str, width: float = INNER) -> Table:
    t = Table([[P(escape(clean(command)), "code")]], colWidths=[width], hAlign="LEFT")
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F1F3F8")),
                           ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#D9DEEA")),
                           ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                           ("TOPPADDING", (0, 0), (-1, -1), 3.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5)]))
    return t


def panel(flowables: list, background=PANEL, border=None) -> Table:
    """A shaded box. One row per flowable, so a long panel can continue on the next page."""
    rows = [[f] for f in flowables] or [[Spacer(1, 0)]]
    t = Table(rows, colWidths=[WIDTH], hAlign="LEFT")
    style = [("BACKGROUND", (0, 0), (-1, -1), background), ("LEFTPADDING", (0, 0), (-1, -1), 12),
             ("RIGHTPADDING", (0, 0), (-1, -1), 12), ("TOPPADDING", (0, 0), (-1, -1), 0),
             ("BOTTOMPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, 0), 9),
             ("BOTTOMPADDING", (0, -1), (-1, -1), 10)]
    if border is not None:
        style.append(("LINEBEFORE", (0, 0), (0, -1), 3, border))
    t.setStyle(TableStyle(style))
    return t


def result_chip(status: str) -> Chip:
    label, tone = RESULT.get(status or "-", (status, "muted"))
    return Chip(label, tone)


# ---------------------------------------------------------------- sections

def header(d: ct.ReportData, n: dict) -> list:
    subtitle = f"{d.unit_label}  |  {d.batch}  |  run {d.run_id}"
    left = [P("REPORT CARD", "kicker"), Spacer(1, 3), P(escape(clean(d.project_name.replace("_", " "))), "title"),
            Spacer(1, 4), P(escape(clean(subtitle)), "onnavy")]
    made = f"{d.generated:%a} {d.generated.day} {d.generated:%b %Y, %H:%M} {d.generated.tzname() or ''}".strip()
    right = [Chip(d.status_label, d.status_tone, 8.2), Spacer(1, 6),
             P(f'<font color="#9FB0FF">Report made</font><br/>{escape(made)}', "onnavy")]
    t = Table([[left, right]], colWidths=[WIDTH - 62 * mm, 62 * mm])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), NAVY), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("LEFTPADDING", (0, 0), (-1, -1), 14), ("RIGHTPADDING", (0, 0), (-1, -1), 14),
                           ("TOPPADDING", (0, 0), (-1, -1), 14), ("BOTTOMPADDING", (0, 0), (-1, -1), 16)]))
    out = [t, Spacer(1, 10)]
    if d.project_description:
        out.append(P(rich(d.project_description), "lead"))
    return out


def at_a_glance(d: ct.ReportData) -> list:
    counts = d.counts
    built = counts.get("done", 0) + counts.get("awaiting_approval", 0)
    in_run = len(d.tickets) - counts.get("merged", 0)
    passed, total = d.criteria_totals
    manual = sum(1 for t in d.tickets for c in t.criteria if c.result == "manual")
    attempts = sum(t.attempts for t in d.tickets if t.status != "merged")
    stats = [(f"{built} of {in_run}", "tickets built in this run"),
             (f"{passed} of {total - manual}" if total else "-", "automated checks passed"),
             (str(attempts), "build attempts"),
             (ct.duration(d.started, d.finished), "run time"),
             (money(d.cost_usd), "Claude usage")]
    cells = [[P(escape(v), "stat") for v, _ in stats], [P(escape(label), "statl") for _, label in stats]]
    t = Table(cells, colWidths=[WIDTH / 5] * 5, hAlign="LEFT")
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), PANEL), ("LEFTPADDING", (0, 0), (-1, -1), 10),
                           ("TOPPADDING", (0, 0), (-1, 0), 9), ("BOTTOMPADDING", (0, -1), (-1, -1), 9),
                           ("LINEAFTER", (0, 0), (-2, -1), 0.6, colors.white)]))
    lines = [d.status_help]
    if counts.get("merged"):
        lines.append(f"{counts['merged']} ticket(s) were already merged from an earlier run and were not built again.")
    if manual:
        lines.append(f"{manual} check(s) are for a person to make at an approval pause.")
    lines.append(f"Started {ct.when(d.started)}; finished {ct.when(d.finished)}.")
    return [Spacer(1, 8), t, Spacer(1, 5), P(rich(" ".join(lines)), "muted")]


def what_is_built(d: ct.ReportData, nar: dict, num: int) -> list:
    out = section(num, "What is being built")
    text = nar.get("what_is_built") or d.readme_intro or d.project_description
    for para in str(text).split("\n\n"):
        out.append(P(rich(para)))
        out.append(Spacer(1, 4))
    rows = [head("Part", "What it is", "Built with")]
    for u in d.units:
        rows.append([P(f"<b>{escape(u['label'])}</b><br/>"
                       f'<font size="7.6" color="#6C757D">{escape(u["path"])}</font>', "cell"),
                     P(rich(u["description"]), "cell"), P(rich(", ".join(u["stack"])) or "-", "cell")])
    out += [Spacer(1, 4), grid(rows, [44 * mm, WIDTH - 44 * mm - 52 * mm, 52 * mm])]
    return out


def how_to_use(d: ct.ReportData, nar: dict, num: int) -> list:
    use = nar.get("how_to_use") or {}
    rows = []          # each row stays on one page; a label shares its row with the first item

    def item(text_html, command=""):
        out = [P(text_html)]
        if command:
            out += [Spacer(1, 2), code_box(command)]
        return out + [Spacer(1, 5)]

    if use.get("audience"):
        rows.append([P(f"<b>Who uses it:</b> {rich(use['audience'])}"), Spacer(1, 6)])
    if use.get("prerequisites"):
        rows.append([P("YOU NEED", "label"), bullets(use["prerequisites"]), Spacer(1, 6)])
    for k, step in enumerate(use.get("steps") or [], start=1):
        row = item(f"<b>{k}.</b> {rich(step.get('text'))}", step.get("command", ""))
        rows.append(([P("STEPS", "label")] if k == 1 else []) + row)
    for k, ex in enumerate(use.get("examples") or []):
        row = item(rich(ex.get("text")), ex.get("command", ""))
        rows.append(([Spacer(1, 2), P("EXAMPLES", "label")] if k == 0 else []) + row)
    if use.get("notes"):
        rows.append([Spacer(1, 2), P("GOOD TO KNOW", "label"), bullets(use["notes"])])
    if not rows:
        rows = [[P("No instructions could be written for this run. See the project's README.", "muted")]]
    return section(num, "How to use it") + [panel(rows, USE_PANEL, ACCENT)]


DEMO_STATUS = {"pass": ("Passed", "good"), "problem": ("Problem", "warn"), "fail": ("Failed", "bad"),
               "not reached": ("Not reached", "muted")}
DEMO_SHOTS = 12


def demo_check(d: ct.ReportData, num: int) -> list:
    """The demo check: the app opened in Safari's engine and taken through its demo steps."""
    r = d.demo_check or {}
    browser = r.get("browser") or "WebKit (Safari's engine)"
    out = section(num, "Demo check in " + browser.split(" (")[0] + (" (Safari's engine)" if "Safari" in browser else ""))
    status = r.get("status")
    if status in ("skipped", None) or status == "error":
        out.append(panel([P(f"<b>Not checked.</b> {rich(r.get('reason') or 'The check did not run.')}", "small")],
                         colors.HexColor(TONES["muted"][0])))
        return out
    steps = r.get("steps") or []
    passed = sum(1 for x in steps if x.get("status") == "pass")
    if status == "pass":
        verdict = (f"<b>Passed.</b> The app opened in {escape(browser)} and went through all {len(steps)} demo "
                   f"step{'s' if len(steps) != 1 else ''} with no errors.")
        tone = "good"
    else:
        verdict = (f"<b>Found problems.</b> {passed} of {len(steps)} demo steps went through cleanly. Look at "
                   "these before you show the app.")
        tone = "bad"
    lines = [P(verdict, "small")]
    if not r.get("steps_file"):
        lines.append(P("The unit has no demo-steps.yaml yet, so only the first screen was checked.", "small"))
    for prob in (r.get("problems") or [])[:8]:
        lines.append(P(f"- {rich(prob)}", "small"))
    out.append(panel(lines, colors.HexColor(TONES[tone][0]), colors.HexColor(TONES[tone][1])))
    out.append(Spacer(1, 6))
    rows = [head("#", "Step", "Result", "Note")]
    for x in steps:
        label, chip_tone = DEMO_STATUS.get(x.get("status"), (x.get("status"), "muted"))
        rows.append([P(str(x.get("n", "")), "cell"), P(rich(x.get("say")), "cell"), Chip(label, chip_tone, 7),
                     P(rich(x.get("error") or ""), "cell")])
    if len(rows) > 1:
        out.append(grid(rows, [8 * mm, 62 * mm, 26 * mm, WIDTH - 96 * mm]))
    shots = [(x, Path(d.demo_dir) / x["screenshot"]) for x in steps if x.get("screenshot")]
    shots = [(x, f) for x, f in shots if f.is_file()][:DEMO_SHOTS]
    if shots:
        out.append(Spacer(1, 8))
        out.append(P("What the screen showed after each step:", "muted"))
        out.append(Spacer(1, 4))
        cell_w = (WIDTH - 8) / 2
        cells = []
        for x, f in shots:
            try:
                img = Image(str(f))
                img.drawWidth, img.drawHeight = cell_w, cell_w * img.imageHeight / max(1, img.imageWidth)
            except Exception:  # noqa: BLE001 - a broken picture is left out
                continue
            cells.append([img, P(f"<b>{x.get('n')}.</b> {rich(x.get('say'))}", "cell")])
        rows = [[cells[i], cells[i + 1] if i + 1 < len(cells) else ""] for i in range(0, len(cells), 2)]
        if rows:
            t = Table(rows, colWidths=[cell_w + 4, cell_w + 4], hAlign="LEFT")
            t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                   ("RIGHTPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
            out.append(t)
    return out


def run_table(d: ct.ReportData, num: int) -> list:
    out = section(num, "The tickets in this run")
    out.append(P("Each ticket is one small, testable piece of work. They were built in this order; each builds on "
                 "the one before. Details for every ticket follow later in this report.", "muted"))
    out.append(Spacer(1, 6))
    rows = [head("#", "Ticket", "What it contributes", "Result", "Checks passed")]
    for t in d.tickets:
        rows.append([P(str(t.sequence or ""), "cell"), P(f"<b>{escape(t.id)}</b><br/>{rich(t.title)}", "cell"),
                     P(rich(t.what), "cell"), Chip(t.status_label.split(" (")[0], t.status_tone, 7),
                     P(checks_summary(t), "cell")])
    out.append(grid(rows, [8 * mm, 44 * mm, WIDTH - 8 * mm - 44 * mm - 38 * mm - 24 * mm, 38 * mm, 24 * mm]))
    return out


def checks_summary(t: ct.TicketCard) -> str:
    """e.g. '4 of 4' or '4 of 4<br/>+ 1 by a person'."""
    if not t.criteria:
        return "-"
    manual = sum(c.method == "manual" for c in t.criteria)
    automated = len(t.criteria) - manual
    passed = sum(c.result in ("pass", "indirect") for c in t.criteria if c.method != "manual")
    text = f"{passed} of {automated}" if automated else "-"
    if manual:
        text += f'<br/><font size="7.4" color="#6C757D">+ {manual} by a person</font>'
    return text


def how_it_works(d: ct.ReportData, nar: dict, num: int) -> list:
    out = section(num, "How it works")
    diagram = nar.get("diagram") or {}
    if len(diagram.get("nodes") or []) >= 2:
        drawing = dg.drawing(diagram, WIDTH)
        title = diagram.get("title") or "How the parts work together"
        out += [KeepTogether([P(rich(title), "h3"), Spacer(1, 4), drawing]), Spacer(1, 6)]
    for sec in nar.get("how_it_works") or []:
        block = [CondPageBreak(90), P(rich(sec.get("heading")), "h2")]
        for para in str(sec.get("text") or "").split("\n\n"):
            block += [P(rich(para)), Spacer(1, 3)]
        out += block
    if nar.get("code_map"):
        rows = [head("Where", "What it does")] + [
            [P(f'<font face="Courier" size="8">{escape(clean(c["path"]))}</font>', "cell"), P(rich(c["role"]), "cell")]
            for c in nar["code_map"]]
        out += [CondPageBreak(90), P("Where things are in the code", "h2"), grid(rows, [62 * mm, WIDTH - 62 * mm])]
    if nar.get("limitations"):
        out += [CondPageBreak(70), P("Not done yet", "h2"), bullets(nar["limitations"])]
    return out


def ticket_detail(t: ct.TicketCard) -> list:
    meta = [t.type, f"size {t.size}" if t.size else "", f"risk {t.risk}",
            "needs a person's approval" if t.approval else "",
            f"waits for {', '.join(t.blocked_by)}" if t.blocked_by else ""]
    title = Table([[P(f'<font color="#6C757D">{escape(t.id)}</font>&nbsp;&nbsp;{rich(t.title)}', "h2"),
                    Chip(t.status_label, t.status_tone)]], colWidths=[WIDTH - 58 * mm, 58 * mm])
    title.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("ALIGN", (1, 0), (1, 0), "RIGHT"),
                               ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                               ("LINEBELOW", (0, 0), (-1, 0), 1.2, NAVY)]))
    out = [CondPageBreak(150), Spacer(1, 10), title, Spacer(1, 3),
           P(escape(" | ".join(m for m in meta if m)), "muted")]
    if t.built_in_run:
        out.append(P(f"Built and merged in an earlier run ({escape(t.built_in_run)}); its evidence from that run "
                     f"is shown.", "muted"))
    if t.description:
        out += [Spacer(1, 3), P(rich(t.description))]

    def kv(label, value):
        return [P(label.upper(), "label"), value]

    rows = [kv("Why", P(rich(t.why or "-"))), kv("What it contributes", P(rich(t.what or "-")))]
    if t.includes:
        rows.append(kv("What it includes", bullets(t.includes, "cell")))
    if t.excludes:
        rows.append(kv("Not included", bullets(t.excludes, "cell")))
    if t.notes:
        rows.append(kv("Notes", P(rich(t.notes), "cell")))
    kvt = Table(rows, colWidths=[34 * mm, WIDTH - 34 * mm], hAlign="LEFT")
    kvt.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                             ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                             ("TOPPADDING", (0, 0), (0, -1), 5)]))
    out += [Spacer(1, 4), kvt]

    if t.criteria:
        rows = [head("", "Given / when / then", "How it is checked", "Result")]
        for c in t.criteria:
            gwt = (f'<font color="#6C757D">Given</font> {rich(c.given)}<br/>'
                   f'<font color="#6C757D">When</font> {rich(c.when)}<br/>'
                   f'<font color="#6C757D">Then</font> <b>{rich(c.then)}</b>')
            how = {"new_test": "A new test", "existing_test": "An existing test", "static_check": "A command",
                   "manual": "A person, at approval"}.get(c.method, c.method)
            check = P(f"{escape(how)}" + (f'<br/><font face="Courier" size="7.4" color="#334155">'
                                          f'{escape(clean(c.reference))}</font>' if c.reference else ""), "cell")
            rows.append([P(f"<b>{escape(c.id)}</b>", "cell"), P(gwt, "cell"), check, result_chip(c.result)])
        out += [CondPageBreak(90), P("Validation: how “done” is proven", "h3"),
                grid(rows, [12 * mm, WIDTH - 12 * mm - 58 * mm - 30 * mm, 58 * mm, 30 * mm])]

    tests = []
    if t.commands:
        rows = [head("Check", "Command", "Result")] + [
            [P(f"<b>{escape(str(name))}</b>", "cell"),
             P(f'<font face="Courier" size="7.6">{escape(clean(cmd or ""))}</font>', "cell"), result_chip(st)]
            for name, cmd, st in t.commands]
        tests += [P("Run after every attempt, from the unit's folder; all must pass:", "small"), Spacer(1, 2),
                  grid(rows, [24 * mm, WIDTH - 24 * mm - 30 * mm, 30 * mm])]
    if t.tests_written:
        tests += [Spacer(1, 5), P("Test files written or changed:", "small"),
                  bullets([f"`{p}`" for p in t.tests_written], "small")]
    if t.checks:
        rows = [head("Check", "", "Detail", "Result")]
        for c in t.checks:
            rows.append([P(rich(c.get("label") or c.get("kind", "")), "cell"),
                         P(f"<b>{escape(str(c.get('id', '')))}</b>", "cell"),
                         P(rich(c.get("detail", "")) + (f'<br/><font size="7" color="#6C757D">'
                                                        f'{escape(clean(c["phase"]))}</font>' if c.get("phase") else ""),
                           "cell"), result_chip(c.get("status"))])
        tests += [Spacer(1, 5), P("Checks added by the project's modules:", "small"), Spacer(1, 2),
                  grid(rows, [34 * mm, 16 * mm, WIDTH - 50 * mm - 30 * mm, 30 * mm])]
    if tests:
        out += [CondPageBreak(90), P("Tests and checks", "h3")] + tests

    rules = [f"**{cat}**: {statement}" if cat else statement for cat, statement in t.constraints]
    if t.stack:
        rules.insert(0, f"**built with**: {', '.join(t.stack)}")
    if t.affected:
        rules.append("**may change only**: " + ", ".join(f"`{p}`" for p in t.affected))
    if t.protected:
        rules.append("**must not change**: " + ", ".join(f"`{p}`" for p in t.protected))
    if t.interfaces:
        rules.append("**creates or changes**: " + "; ".join(t.interfaces))
    if rules:
        out += [CondPageBreak(70), P("Coding constraints", "h3"), bullets(rules, "small")]

    build = [f"{t.attempts} attempt(s)" if t.attempts else "", f"Claude usage {money(t.cost_usd)}"
             if t.cost_usd else "", f"commit {t.commit[:10]}" if t.commit else "", t.stopped]
    facts = [x for x in build if x]
    if t.changed or facts:
        out += [CondPageBreak(60), P("What changed", "h3")]
        if facts:
            out.append(P(escape(clean(" | ".join(facts))), "small"))
        if t.changed:
            out += [Spacer(1, 2), P(", ".join(f'<font face="Courier" size="7.6">{escape(clean(p))}</font>'
                                              for p in t.changed), "small")]
        if t.builder_summary:
            out += [Spacer(1, 4), P(f'<font color="#6C757D">Claude\'s summary:</font> '
                                    f'{rich(plain_markdown(t.builder_summary))}', "small")]
    return out


# ------------------------------------------------------ blocks from modules

def block_flowables(blocks: list) -> list:
    out = []
    for b in blocks:
        kind = b.get("type")
        if kind == "heading":
            out += [CondPageBreak(80), P(rich(b.get("text")), "h3" if b.get("level") == 3 else "h2")]
        elif kind == "text":
            out.append(P(rich(b.get("text")), "muted" if b.get("muted") else "body"))
        elif kind == "markdown":
            out.append(P(rich(plain_markdown(b.get("text"), 3000))))
        elif kind == "note":
            inner = [P(rich(b.get("text")), "small")]
            if b.get("items"):
                inner.append(bullets(b["items"], "small"))
            bg, fg = TONES.get(b.get("tone", "info"), TONES["info"])
            out += [panel(inner, colors.HexColor(bg), colors.HexColor(fg)), Spacer(1, 4)]
        elif kind == "stats":
            items = b.get("items") or []
            if items:
                cells = [[P(escape(clean(str(i.get("value")))), "stat") for i in items],
                         [P(escape(clean(str(i.get("label")))), "statl") for i in items]]
                t = Table(cells, colWidths=[WIDTH / len(items)] * len(items), hAlign="LEFT")
                t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), PANEL),
                                       ("LEFTPADDING", (0, 0), (-1, -1), 8)]))
                out += [t, Spacer(1, 4)]
        elif kind == "chips":
            out.append(P(" ".join(f"[{escape(clean(c.get('text', '')))}]" for c in b.get("items") or []), "small"))
        elif kind == "table":
            cols = b.get("columns") or []
            n = max([len(cols)] + [len(r) for r in b.get("rows") or []] or [1])
            rows = [head(*[c or "" for c in cols])] if any(cols) else []
            for r in b.get("rows") or []:
                rows.append([cell(c) for c in r] + [""] * (n - len(r)))
            if rows:
                out += [grid(rows, column_widths(cols, b.get("rows") or [], n), header=any(cols)), Spacer(1, 4)]
        elif kind == "code":
            if b.get("title"):
                out.append(P(rich(b["title"]).upper(), "label"))
            lines = [escape(clean(line)).replace(" ", "&nbsp;") for line in str(b.get("text", "")).splitlines()]
            box = Table([[P("<br/>".join(lines), "code")]], colWidths=[WIDTH])
            box.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F1F3F8")),
                                     ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 6),
                                     ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
            out += [box, Spacer(1, 4)]
        elif kind == "details":
            out.append(P(rich(b.get("title")), "h3"))
            out += block_flowables(b.get("blocks") or [])
    return out


def column_widths(cols: list, rows: list, n: int) -> list:
    """Share the width by how much each column holds (at least 10% each)."""
    def size(c):
        if isinstance(c, list):
            return sum(size(x) for x in c)
        if isinstance(c, dict):
            return len(str(c.get("text") or c.get("code") or ""))
        return len(str(c or ""))
    weights = []
    for k in range(n):
        values = [size(r[k]) for r in rows if k < len(r)] + [len(str(cols[k])) if k < len(cols) else 0]
        weights.append(min(max(values or [8]), 70) + 6)
    total = sum(weights)
    shares = [max(0.10, w / total) for w in weights]
    scale = sum(shares)
    return [WIDTH * s / scale for s in shares]


def cell(c) -> Flowable | str:
    if isinstance(c, list):
        return P(", ".join(escape(clean(x.get("text", "") if isinstance(x, dict) else str(x))) for x in c), "cell")
    if isinstance(c, dict):
        if "code" in c:
            return P(f'<font face="Courier" size="8">{escape(clean(c["code"]))}</font>', "cell")
        if c.get("tone"):
            return Chip(str(c.get("text", "")), c["tone"], 7)
        if c.get("bold"):
            return P(f"<b>{rich(c.get('text', ''))}</b>", "cell")
        return P(rich(c.get("text", "")), "cell")
    return P(rich("" if c is None else c), "cell")


# --------------------------------------------------------------- appendix

def run_details(d: ct.ReportData, num: int) -> list:
    out = section(num, "Run details")
    rows = [["Run", d.run_id], ["Unit and batch", f"{d.unit_label}, {d.batch}"], ["Status", d.status_label],
            ["Started", ct.when(d.started)], ["Finished", ct.when(d.finished)], ["Builder", d.builder],
            ["Branch", d.branch], ["Worktree", d.worktree], ["Repository", d.workspace],
            ["Claude usage", money(d.cost_usd)], ["Report made", ct.when(d.generated)],
            ["Narrative", d.narrative_note]]
    if d.modules:
        rows.append(["Modules", ", ".join(d.modules)])
    t = Table([[P(k.upper(), "label"), P(rich(v), "cell")] for k, v in rows], colWidths=[34 * mm, WIDTH - 34 * mm],
              hAlign="LEFT")
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                           ("TOPPADDING", (0, 0), (0, -1), 4), ("LINEBELOW", (0, 0), (-1, -1), 0.4, RULE)]))
    out.append(t)
    notes = d.warnings + [f"Gate: {w}" for w in d.gate_warnings]
    if notes:
        out += [P("Warnings", "h3"), bullets(notes, "small")]
    out += [P("Where to find the evidence", "h3"),
            P(rich(f"Each ticket's evidence (the prompt Claude was given, every check and its log, and the code "
                   f"changes as a patch) is in `projects/{d.project_name}/artifacts/<ticket-id>/` in the factory "
                   f"folder. The commits are on the branch `{d.branch}` until it is merged into `{d.base_branch}`."),
              "small")]
    return out


# ------------------------------------------------------------------ pages

def numbered_canvas(project: str, run_id: str, made: str):
    class NumberedCanvas(rl_canvas.Canvas):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._pages = []

        def showPage(self):
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._pages)
            for state in self._pages:
                self.__dict__.update(state)
                self.setStrokeColor(RULE)
                self.setLineWidth(0.5)
                self.line(MARGIN_X, 12 * mm, PAGE_W - MARGIN_X, 12 * mm)
                self.setFont("Helvetica", 7.2)
                self.setFillColor(MUTED)
                self.drawString(MARGIN_X, 8 * mm, clean(f"{project}  |  Report card  |  {run_id}  |  made {made}"))
                self.drawRightString(PAGE_W - MARGIN_X, 8 * mm, f"Page {self._pageNumber} of {total}")
                super().showPage()
            super().save()

    return NumberedCanvas


def build(d: ct.ReportData, out: Path, compress: bool = True) -> Path:
    nar = d.narrative or {}
    story = header(d, {}) + at_a_glance(d)
    if d.narrative_note and nar.get("fallback"):
        story += [Spacer(1, 6), panel([P(rich(f"**Note:** {d.narrative_note} The sections that explain the code "
                                              f"are taken from the README and the project's settings instead."),
                                         "small")], colors.HexColor(TONES["warn"][0]),
                                      colors.HexColor(TONES["warn"][1]))]
    n = 1
    story += what_is_built(d, nar, n)
    n += 1
    story += how_to_use(d, nar, n)
    if d.demo_check and d.demo_check.get("status") != "not_an_app":
        n += 1
        story += demo_check(d, n)
    n += 1
    story += run_table(d, n)
    n += 1
    story += how_it_works(d, nar, n)
    n += 1
    story += [PageBreak()] + section(n, "Tickets in detail")[1:]
    story.append(P("For each ticket: why it was written, what it adds, how it is proven, the tests and checks the "
                   "factory ran, and the rules the code had to follow.", "muted"))
    for t in d.tickets:
        story += ticket_detail(t)
    for sec in d.module_sections:
        n += 1
        story += section(n, sec["title"]) + block_flowables(sec["blocks"])
    n += 1
    story += run_details(d, n)

    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    doc = SimpleDocTemplate(str(tmp), pagesize=A4, leftMargin=MARGIN_X, rightMargin=MARGIN_X, topMargin=MARGIN_TOP,
                            bottomMargin=MARGIN_BOTTOM, title=clean(f"{d.project_name}: report card for {d.run_id}"),
                            author="Factory", subject=clean(d.project_description), pageCompression=1 if compress else 0)
    made = f"{d.generated:%d %b %Y %H:%M}"
    doc.build(story, canvasmaker=numbered_canvas(d.project_name, d.run_id, made))
    tmp.replace(out)
    return out
