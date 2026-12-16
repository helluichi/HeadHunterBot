"""Генератор отчёта по практике в формате ГОСТ 7.32-2017.

Создаёт .docx со структурой:
- титульный лист
- реферат
- содержание (поле TOC, обновляется в Word через F9)
- введение, разделы 1-5, заключение
- список использованных источников
- приложения

Форматирование: Times New Roman 14 пт, полуторный интервал, поля
(левое 30, правое 15, верхнее/нижнее 20 мм), абзацный отступ 1.25 см,
выравнивание по ширине, нумерация страниц внизу по центру.

Запуск:
    python make_report.py
"""

from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Mm, Pt, RGBColor

OUTPUT = Path(__file__).resolve().parent.parent / "Отчет_по_практике_ГОСТ_7.32-2017.docx"
FONT = "Times New Roman"
SIZE = Pt(14)          # основной текст, 14 пт
SIZE_SMALL = Pt(12)    # таблицы, подписи
LINE = 1.5             # полуторный интервал
INDENT = Cm(1.25)      # абзацный отступ


# ---------------------------------------------------------------------------
# Низкоуровневые помощники
# ---------------------------------------------------------------------------
def set_run(run, *, size=SIZE, bold=False, italic=False, font=FONT) -> None:
    """Задать шрифт и начертание для фрагмента текста."""
    run.font.name = font
    run.font.size = size
    run.font.bold = bold
    run.font.italic = italic
    run.font.color.rgb = RGBColor(0, 0, 0)
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        rfonts.set(qn(attr), font)


def style_document(doc: Document) -> None:
    """Базовые параметры страницы и стиля Normal по ГОСТ 7.32-2017."""
    for section in doc.sections:
        section.page_width = Mm(210)
        section.page_height = Mm(297)
        section.left_margin = Mm(30)
        section.right_margin = Mm(15)
        section.top_margin = Mm(20)
        section.bottom_margin = Mm(20)

    normal = doc.styles["Normal"]
    normal.font.name = FONT
    normal.font.size = SIZE
    normal.font.color.rgb = RGBColor(0, 0, 0)
    rpr = normal.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        rfonts.set(qn(attr), FONT)

    pf = normal.paragraph_format
    pf.line_spacing_rule = WD_LINE_SPACING.MULTIPLE
    pf.line_spacing = LINE
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)
    pf.first_line_indent = INDENT
    pf.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY


def add_page_numbers(doc: Document) -> None:
    """Номера страниц внизу по центру (ГОСТ 7.32-2017, п. 6.3)."""
    for section in doc.sections:
        footer = section.footer
        paragraph = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.first_line_indent = Cm(0)

        run = paragraph.add_run()
        set_run(run, size=Pt(12))
        fld_begin = OxmlElement("w:fldChar")
        fld_begin.set(qn("w:fldCharType"), "begin")
        instr = OxmlElement("w:instrText")
        instr.set(qn("xml:space"), "preserve")
        instr.text = " PAGE "
        fld_end = OxmlElement("w:fldChar")
        fld_end.set(qn("w:fldCharType"), "end")
        run._r.append(fld_begin)
        run._r.append(instr)
        run._r.append(fld_end)


def p(doc, text="", *, align=WD_ALIGN_PARAGRAPH.JUSTIFY, indent=INDENT, bold=False,
      size=SIZE, space_after=0, italic=False):
    """Добавить обычный абзац."""
    paragraph = doc.add_paragraph()
    pf = paragraph.paragraph_format
    pf.alignment = align
    pf.first_line_indent = indent if indent is not None else Cm(0)
    pf.line_spacing_rule = WD_LINE_SPACING.MULTIPLE
    pf.line_spacing = LINE
    pf.space_after = Pt(space_after)
    pf.space_before = Pt(0)
    if text:
        set_run(paragraph.add_run(text), bold=bold, size=size, italic=italic)
    return paragraph


def heading1(doc, text, *, page_break=True):
    """Заголовок раздела: с новой страницы, по центру, полужирный, ПРОПИСНЫЕ."""
    if page_break:
        doc.add_page_break()
    paragraph = doc.add_paragraph()
    pf = paragraph.paragraph_format
    pf.alignment = WD_ALIGN_PARAGRAPH.CENTER
    pf.first_line_indent = Cm(0)
    pf.line_spacing = LINE
    pf.space_before = Pt(0)
    pf.space_after = Pt(12)
    pf.keep_with_next = True
    set_run(paragraph.add_run(text.upper()), bold=True)
    return paragraph


def heading2(doc, text, *, space_before=12):
    """Подраздел: с абзацного отступа, полужирный, с прописной буквы."""
    paragraph = doc.add_paragraph()
    pf = paragraph.paragraph_format
    pf.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    pf.first_line_indent = INDENT
    pf.line_spacing = LINE
    pf.space_before = Pt(space_before)
    pf.space_after = Pt(6)
    pf.keep_with_next = True
    set_run(paragraph.add_run(text), bold=True)
    return paragraph


def bullet(doc, text, *, level=0):
    """Пункт перечня — через тире (ГОСТ 7.32-2017, п. 6.11)."""
    paragraph = doc.add_paragraph()
    pf = paragraph.paragraph_format
    pf.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    pf.first_line_indent = INDENT + Cm(0.5 * (level + 1))
    pf.line_spacing = LINE
    pf.space_after = Pt(0)
    set_run(paragraph.add_run(f"— {text}"))
    return paragraph


def code_block(doc, lines: list[str]):
    """Блок кода / листинг: моноширинный, с рамкой."""
    table = doc.add_table(rows=1, cols=1)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    cell = table.cell(0, 0)
    _set_cell_borders(cell)

    cell.paragraphs[0]._element.getparent().remove(cell.paragraphs[0]._element)
    for line in lines:
        paragraph = cell.add_paragraph()
        pf = paragraph.paragraph_format
        pf.alignment = WD_ALIGN_PARAGRAPH.LEFT
        pf.first_line_indent = Cm(0)
        pf.line_spacing = 1.0
        pf.space_before = Pt(0)
        pf.space_after = Pt(0)
        set_run(paragraph.add_run(line if line else " "), size=Pt(10), font="Consolas")


def _set_cell_borders(cell) -> None:
    """Тонкая рамка вокруг ячейки (для листингов)."""
    tc_pr = cell._tc.get_or_add_tcPr()
    borders = OxmlElement("w:tcBorders")
    for edge in ("top", "left", "bottom", "right"):
        element = OxmlElement(f"w:{edge}")
        element.set(qn("w:val"), "single")
        element.set(qn("w:sz"), "4")
        element.set(qn("w:color"), "000000")
        borders.append(element)
    tc_pr.append(borders)


def caption(doc, text, *, above=True):
    """Подпись рисунка (снизу) или таблицы (сверху)."""
    paragraph = doc.add_paragraph()
    pf = paragraph.paragraph_format
    pf.alignment = WD_ALIGN_PARAGRAPH.LEFT if not above else WD_ALIGN_PARAGRAPH.LEFT
    pf.first_line_indent = Cm(0)
    pf.line_spacing = LINE
    pf.space_before = Pt(6 if above else 0)
    pf.space_after = Pt(0 if above else 6)
    pf.keep_with_next = above
    set_run(paragraph.add_run(text), size=SIZE_SMALL)
    return paragraph


def screenshot_placeholder(doc, label: str):
    """Рамка-заглушка, куда пользователь вставит скриншот."""
    table = doc.add_table(rows=1, cols=1)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    cell = table.cell(0, 0)
    cell.width = Cm(15)
    _set_cell_borders(cell)

    paragraph = cell.paragraphs[0]
    paragraph.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.paragraph_format.first_line_indent = Cm(0)
    paragraph.paragraph_format.space_before = Pt(60)
    paragraph.paragraph_format.space_after = Pt(60)
    set_run(
        paragraph.add_run(f"[ ВСТАВИТЬ СКРИНШОТ: {label} ]"),
        size=SIZE_SMALL,
        italic=True,
    )


def table_content(doc, headers: list[str], rows: list[list[str]], widths=None):
    """Таблица с шапкой; текст внутри 12 пт, одинарный интервал."""
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER

    for index, title in enumerate(headers):
        cell = table.rows[0].cells[index]
        paragraph = cell.paragraphs[0]
        paragraph.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.first_line_indent = Cm(0)
        paragraph.paragraph_format.line_spacing = 1.0
        paragraph.paragraph_format.space_after = Pt(0)
        set_run(paragraph.add_run(title), size=SIZE_SMALL, bold=True)

    for row in rows:
        cells = table.add_row().cells
        for index, value in enumerate(row):
            paragraph = cells[index].paragraphs[0]
            paragraph.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
            paragraph.paragraph_format.first_line_indent = Cm(0)
            paragraph.paragraph_format.line_spacing = 1.0
            paragraph.paragraph_format.space_after = Pt(0)
            set_run(paragraph.add_run(str(value)), size=SIZE_SMALL)

    if widths:
        for row in table.rows:
            for index, width in enumerate(widths):
                row.cells[index].width = Cm(width)
    return table


def add_toc_field(doc) -> None:
    """Вставить поле содержания (обновляется в Word по F9)."""
    paragraph = doc.add_paragraph()
    paragraph.paragraph_format.first_line_indent = Cm(0)
    run = paragraph.add_run()
    set_run(run, size=SIZE)

    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = r'TOC \o "1-2" \h \z \u'
    fld_sep = OxmlElement("w:fldChar")
    fld_sep.set(qn("w:fldCharType"), "separate")
    placeholder = OxmlElement("w:t")
    placeholder.text = "Обновите поле: выделите и нажмите F9"
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")

    run._r.append(fld_begin)
    run._r.append(instr)
    run._r.append(fld_sep)
    run._r.append(placeholder)
    run._r.append(fld_end)


def blank_lines(doc, count: int):
    """Пустые строки (для вертикального выравнивания титульного листа)."""
    for _ in range(count):
        paragraph = doc.add_paragraph()
        paragraph.paragraph_format.first_line_indent = Cm(0)
        paragraph.paragraph_format.line_spacing = LINE
        set_run(paragraph.add_run(""))
