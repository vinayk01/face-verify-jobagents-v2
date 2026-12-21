from io import BytesIO
from xml.sax.saxutils import escape as e

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    HRFlowable, KeepTogether, ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer,
)

INK = colors.HexColor("#10213d")
BLUE = colors.HexColor("#1f4fb8")
GREY = colors.HexColor("#4a5568")


def build_pdf(resume: dict) -> bytes:
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm,
        topMargin=12 * mm, bottomMargin=12 * mm, title=f"{resume['name']} - Resume",
        author=resume["name"],
    )
    name = ParagraphStyle("n", fontName="Helvetica-Bold", fontSize=19, leading=22, textColor=INK)
    sub = ParagraphStyle("s", fontName="Helvetica", fontSize=9.5, leading=12.5, textColor=GREY)
    head = ParagraphStyle("h", fontName="Helvetica-Bold", fontSize=10.5, leading=13, spaceBefore=7, textColor=BLUE)
    body = ParagraphStyle("b", fontName="Helvetica", fontSize=9.2, leading=12, textColor=INK)
    role = ParagraphStyle("r", fontName="Helvetica-Bold", fontSize=9.8, leading=12.5, spaceBefore=4, textColor=INK)

    def section(title):
        return [Paragraph(e(title.upper()), head),
                HRFlowable(width="100%", thickness=0.6, color=BLUE, spaceAfter=3)]

    def bullets(items):
        return ListFlowable(
            [ListItem(Paragraph(e(x), body), leftIndent=11) for x in items],
            bulletType="bullet", start="\u2022", leftIndent=11, bulletFontSize=8,
        )

    story = [Paragraph(e(resume["name"].upper()), name)]
    if resume.get("headline"):
        story.append(Paragraph(e(resume["headline"].upper()), sub))
    if resume.get("contact"):
        story.append(Paragraph(e(resume["contact"]), sub))

    story += section("Professional summary") + [Paragraph(e(resume["summary"]), body)]

    if resume.get("skills"):
        story += section("Technical skills")
        for g in resume["skills"]:
            story.append(Paragraph(f"<b>{e(g['category'])}:</b> {e(', '.join(g['items']))}", body))

    if resume.get("experience"):
        story += section("Professional experience")
        for r in resume["experience"]:
            dates = f' <font size="8.5" color="#4a5568">({e(r["dates"])})</font>' if r.get("dates") else ""
            story.append(KeepTogether([
                Paragraph(f'{e(r["title"])} | {e(r["company"])}{dates}', role),
                bullets(r["bullets"]) if r["bullets"] else Spacer(1, 1),
            ]))

    if resume.get("projects"):
        story += section("Selected projects")
        for p in resume["projects"]:
            story.append(KeepTogether([Paragraph(e(p["name"]), role), bullets(p["bullets"])]))

    if resume.get("education"):
        story += section("Education") + [Paragraph(e(resume["education"]), body)]

    doc.build(story)
    return buf.getvalue()
