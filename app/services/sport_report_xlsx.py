from io import BytesIO
import re
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile


_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
_INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def payment_workbook(rows):
    """Write the payment report as a single Excel sheet with numeric amounts."""
    sheet = []
    for row in rows:
        cells = []
        for value in row:
            if value is None:
                cells.append("<c/>")
            elif isinstance(value, (int, float)):
                cells.append(f"<c><v>{value}</v></c>")
            else:
                label = escape(_INVALID_XML.sub("", str(value)))
                cells.append(f'<c t="inlineStr"><is><t xml:space="preserve">{label}</t></is></c>')
        sheet.append("<row>" + "".join(cells) + "</row>")

    content = BytesIO()
    with ZipFile(content, "w", ZIP_DEFLATED) as workbook:
        workbook.writestr("[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '</Types>')
        workbook.writestr("_rels/.rels",
            f'<Relationships xmlns="{_PACKAGE_REL}"><Relationship Id="rId1" Type="{_REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        workbook.writestr("xl/workbook.xml",
            f'<workbook xmlns="{_MAIN}" xmlns:r="{_REL}"><sheets><sheet name="Оплаты" sheetId="1" r:id="rId1"/></sheets></workbook>')
        workbook.writestr("xl/_rels/workbook.xml.rels",
            f'<Relationships xmlns="{_PACKAGE_REL}"><Relationship Id="rId1" Type="{_REL}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        workbook.writestr("xl/worksheets/sheet1.xml",
            f'<worksheet xmlns="{_MAIN}"><cols><col min="1" max="11" width="23" customWidth="1"/></cols>'
            f'<sheetData>{"".join(sheet)}</sheetData></worksheet>')
    return content.getvalue()
