from html import escape
from io import BytesIO
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle


def table_pdf(title, rows):
    font = "SportReport"
    if font not in pdfmetrics.getRegisteredFontNames():
        paths = (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"), Path("C:/Windows/Fonts/arial.ttf"))
        pdfmetrics.registerFont(TTFont(font, str(next(path for path in paths if path.is_file()))))
    stream = BytesIO()
    doc = SimpleDocTemplate(stream, pagesize=landscape(A4), title=title,
                            leftMargin=24, rightMargin=24, topMargin=24, bottomMargin=24)
    cell = ParagraphStyle("cell", fontName=font, fontSize=8, leading=11)
    heading = ParagraphStyle("title", fontName=font, fontSize=16, leading=20)
    cells = [[Paragraph(escape(str(value) if value is not None else "").replace("\n", "<br/>"), cell)
              for value in row] for row in rows]
    table = LongTable(cells, colWidths=[(doc.width - 12) / len(cells[0])] * len(cells[0]),
                      repeatRows=1, splitInRow=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e4e9ef")),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    doc.build([Paragraph(escape(title), heading), Spacer(1, 12), table])
    return stream.getvalue()
