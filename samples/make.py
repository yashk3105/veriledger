"""Writes the two sample drafts. The companies and filings are real, the drafts are invented, and mistakes were
put in on purpose; key.json lists every figure with the right answer.

    python samples/make.py
"""

from __future__ import annotations

import io
import json
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
MARK = "SAMPLE: an invented draft about real filings. Mistakes were put in on purpose."
TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'

SUMMARY = [
    ("Heading1", "Results summary: Microsoft and Procter & Gamble, fiscal 2026"),
    ("Heading2", "Microsoft"),
    ("", "Microsoft's revenue grew 17.8% to $331.8 billion in fiscal 2026. Operating income for fiscal 2026 was "
         "$128.5 billion, and diluted earnings per share were $17.95."),
    ("", "The United States accounted for 51.5% of Microsoft's revenue in fiscal 2026, going by the country table "
         "in the segment note. We assume that Microsoft's capital spending will exceed $150 billion in fiscal 2027."),
    ("Heading2", "Procter & Gamble"),
    ("", "P&G's long-lived assets in the United States exceeded those abroad by $240 million at June 30, 2026. On "
         "the Core basis, P&G's selling, general and administrative expense was 27.5% of net sales in fiscal 2026."),
    ("", "Procter & Gamble, amounts in millions of US dollars:"),
]  # fmt: skip
SUMMARY_TABLE = [
    ["", "Fiscal 2026"],
    ["Net sales", "$87,032"],
    ["Cash flow from operating activities", "19,565"],
    ["Dividends paid to shareholders", "10,232"],
]
PEERS = [
    ["Peer sheet, in millions of US dollars unless marked %"],
    ["Company", "Measure", "Fiscal year", "Figure"],
    ["3M", "Debt net of cash and current marketable securities, year-end", 2025, 6669],
    ["Coca-Cola", "Net operating revenues", 2025, 47941],
    ["Coca-Cola", "Operating income", 2025, 9992],
    ["Coca-Cola", "North America segment, net operating revenues, second half of the year", 2025, 10100],
    ["GE Aerospace", "Selling, general and administrative expense as a share of total costs and expenses, "
                     "continuing business", 2023, 0.142],
    ["GE Aerospace", "Equipment as a share of Defense & Propulsion Technologies segment revenue", 2024, 0.556],
    ["TJX", "Net income", 2026, 5494],
    ["Altria", "Marlboro cigarettes as a share of smokeable products net revenues", 2025, 0.874],
    ["Nestlé", "Sales", 2025, 89500],
    [MARK],  # below the table, so that it is no hint for the check
]  # fmt: skip

R, X, P, N = "right", "wrong", "needs a person", "not checked"
KEY = {
    "results-summary.docx": [
        ["17.8%", R, None, "331,839 against 281,724 million"],
        ["$331.8 billion", R, None, ""],
        ["$128.5 billion", X, "$155.2 billion", "last year's column"],
        ["$17.95", R, None, ""],
        ["51.5%", R, None, "tuning task U11"],
        ["$150 billion", N, None, "an assumption about the future"],
        ["$240 million", X, "$2,400 million", "wrong scale, tuning task U05"],
        ["27.5%", X, "27.1%", "the restructuring is not taken out, tuning task U06"],
        ["$87,032", R, None, ""],
        ["19,565", X, "19,556", "two digits swapped"],
        ["10,232", R, None, ""],
    ],
    "peer-sheet.xlsx": [
        ["6,669", R, None, "tuning task U01"],
        ["47,941", R, None, ""],
        ["9,992", X, "13,762", "last year's column"],
        ["10,100", P, None, "an annual report has no half-years, tuning task U03"],
        ["14.2%", X, "12.8%", "restated after the spin-off, tuning task U12"],
        ["55.6%", X, "44.4%", "the share of services, tuning task U15"],
        ["5,494", R, None, ""],
        ["87.4%", P, None, "not disclosed, tuning task U07"],
        ["89,500", N, None, "no filing of this company here"],
    ],
}


def pack(parts: dict[str, str]) -> bytes:
    body = io.BytesIO()
    with zipfile.ZipFile(body, "w", zipfile.ZIP_DEFLATED) as file:
        for name, text in parts.items():
            info = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))  # the same bytes at every run
            info.compress_type = zipfile.ZIP_DEFLATED
            file.writestr(info, HEAD + text)
    return body.getvalue()


def types(parts: dict[str, str]) -> str:
    rows = "".join(f'<Override PartName="/{name}" ContentType="{kind}"/>' for name, kind in parts.items())
    base = (
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    )
    return (
        f'<Types xmlns="{TYPES}">{base}<Default Extension="xml" ContentType="application/xml"/>{rows}</Types>'
    )


def links(rows: dict[str, str]) -> str:
    items = "".join(
        f'<Relationship Id="rId{n}" Type="{OFFICE}/{kind}" Target="{target}"/>'
        for n, (target, kind) in enumerate(rows.items(), 1)
    )
    return f'<Relationships xmlns="{RELS}">{items}</Relationships>'


def paragraph(text: str, style: str = "") -> str:
    look = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f'<w:p>{look}<w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>'


def docx(paragraphs: list[tuple[str, str]], table: list[list[str]]) -> bytes:
    rows = "".join(
        "<w:tr>" + "".join(f'<w:tc><w:tcPr><w:tcW w:w="4500" w:type="dxa"/></w:tcPr>{paragraph(cell)}</w:tc>' for cell in row)
        + "</w:tr>"
        for row in table
    )  # fmt: skip
    edge = "".join(
        f'<w:{side} w:val="single" w:sz="4" w:color="999999"/>' for side in ("top", "bottom", "insideH")
    )
    grid = '<w:tblGrid><w:gridCol w:w="4500"/><w:gridCol w:w="4500"/></w:tblGrid>'
    text = "".join(paragraph(words, style) for style, words in paragraphs)
    text += (
        f"<w:tbl><w:tblPr><w:tblBorders>{edge}</w:tblBorders></w:tblPr>{grid}{rows}</w:tbl>{paragraph(MARK)}"
    )
    styles = "".join(
        f'<w:style w:type="paragraph" w:styleId="Heading{n}"><w:name w:val="heading {n}"/><w:pPr>'
        f'<w:spacing w:before="240" w:after="80"/></w:pPr><w:rPr><w:b/><w:sz w:val="{size}"/></w:rPr></w:style>'
        for n, size in ((1, 32), (2, 26))
    )
    kind = "application/vnd.openxmlformats-officedocument.wordprocessingml"
    return pack(
        {
            "[Content_Types].xml": types(
                {"word/document.xml": f"{kind}.document.main+xml", "word/styles.xml": f"{kind}.styles+xml"}
            ),
            "_rels/.rels": links({"word/document.xml": "officeDocument"}),
            "word/document.xml": f'<w:document xmlns:w="{W}"><w:body>{text}</w:body></w:document>',
            "word/styles.xml": f'<w:styles xmlns:w="{W}">{styles}</w:styles>',
            "word/_rels/document.xml.rels": links({"styles.xml": "styles"}),
        }
    )


def xlsx(rows: list[list], sheet: str) -> bytes:
    def cell(row: int, column: int, value) -> str:
        at = f"{chr(65 + column)}{row}"
        if isinstance(value, str):
            return f'<c r="{at}" t="inlineStr"><is><t>{escape(value)}</t></is></c>'
        style = 2 if isinstance(value, float) else 1 if column == 3 else 0
        return f'<c r="{at}" s="{style}"><v>{value}</v></c>'

    body = "".join(
        f'<row r="{n}">{"".join(cell(n, column, value) for column, value in enumerate(row))}</row>'
        for n, row in enumerate(rows, 1)
    )
    widths = "".join(
        f'<col min="{n}" max="{n}" width="{width}" customWidth="1"/>'
        for n, width in enumerate((16, 90, 12, 12), 1)
    )
    kind = "application/vnd.openxmlformats-officedocument.spreadsheetml"
    one = '<fonts count="1"><font/></fonts><fills count="1"><fill/></fills><borders count="1"><border/></borders>'
    looks = (
        '<numFmts count="1"><numFmt numFmtId="164" formatCode="0.0%"/></numFmts>'
        f'{one}<cellStyleXfs count="1"><xf/></cellStyleXfs>'
        '<cellXfs count="3"><xf numFmtId="0"/><xf numFmtId="3" applyNumberFormat="1"/>'
        '<xf numFmtId="164" applyNumberFormat="1"/></cellXfs>'
    )
    return pack(
        {
            "[Content_Types].xml": types(
                {
                    "xl/workbook.xml": f"{kind}.sheet.main+xml",
                    "xl/worksheets/sheet1.xml": f"{kind}.worksheet+xml",
                    "xl/styles.xml": f"{kind}.styles+xml",
                }
            ),
            "_rels/.rels": links({"xl/workbook.xml": "officeDocument"}),
            "xl/workbook.xml": f'<workbook xmlns="{S}" xmlns:r="{OFFICE}"><sheets>'
            f'<sheet name="{sheet}" sheetId="1" r:id="rId1"/></sheets></workbook>',
            "xl/_rels/workbook.xml.rels": links(
                {"worksheets/sheet1.xml": "worksheet", "styles.xml": "styles"}
            ),
            "xl/worksheets/sheet1.xml": f'<worksheet xmlns="{S}"><cols>{widths}</cols><sheetData>{body}</sheetData>'
            "</worksheet>",
            "xl/styles.xml": f'<styleSheet xmlns="{S}">{looks}</styleSheet>',
        }
    )


def main() -> int:
    (HERE / "results-summary.docx").write_bytes(docx(SUMMARY, SUMMARY_TABLE))
    (HERE / "peer-sheet.xlsx").write_bytes(xlsx(PEERS, "Peers"))
    names = ("figure", "status", "correction", "note")
    key = {
        "about": MARK,
        "drafts": {name: [dict(zip(names, row, strict=True)) for row in rows] for name, rows in KEY.items()},
    }
    (HERE / "key.json").write_text(json.dumps(key, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
