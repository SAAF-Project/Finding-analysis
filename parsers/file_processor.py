from contextlib import closing
import os
import base64
import io
from pathlib import Path
from typing import Any

IMAGE_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.gif', '.webp'}
SUPPORTED_EXTENSIONS = {'.pdf', '.pptx', '.xlsx', '.docx', *IMAGE_EXTENSIONS}


class FileProcessor:
    """Verwerkt PDF, PPTX, XLSX, DOCX en afbeeldingen naar gestructureerde tekst."""

    MAX_TEXT_PER_FILE = 4000   # tekens per bestand
    MAX_ROWS_PER_SHEET = 60    # rijen per Excel-tabblad
    MAX_PDF_PAGES = 15
    MAX_IMAGES = 4             # max afbeeldingen naar Claude

    def process_single_file(self, filepath: str) -> dict[str, Any]:
        """Return extracted content or a record explaining why it was not read."""
        return self.process_files([filepath])[0]

    @staticmethod
    def unread(filename: str, reason: str) -> dict[str, Any]:
        return {
            'filename': filename, 'type': Path(filename).suffix.lstrip('.').lower(),
            'text': '', 'image_data': None, 'metadata': {},
            'coverage': {'bestand': filename, 'status': 'niet gelezen', 'toelichting': reason},
        }

    def process_files(self, filepaths: list[str]) -> list[dict[str, Any]]:
        results = []
        image_count = 0

        for filepath in filepaths:
            ext = os.path.splitext(filepath)[1].lower()
            filename = os.path.basename(filepath)
            if not os.path.isfile(filepath):
                results.append(self.unread(filename, 'Bestand ontbreekt.'))
                continue

            try:
                if ext == '.pdf':
                    data = self._process_pdf(filepath, filename)
                elif ext == '.pptx':
                    data = self._process_pptx(filepath, filename)
                elif ext == '.xlsx':
                    data = self._process_xlsx(filepath, filename)
                elif ext == '.docx':
                    data = self._process_docx(filepath, filename)
                elif ext in IMAGE_EXTENSIONS:
                    if image_count < self.MAX_IMAGES:
                        data = self._process_image(filepath, filename)
                        image_count += 1
                    else:
                        results.append(self.unread(filename, f'Maximum van {self.MAX_IMAGES} afbeeldingen bereikt.'))
                        continue
                else:
                    results.append(self.unread(filename, 'Bestandsformaat niet ondersteund.'))
                    continue

                text = data['text']
                limitations = data.pop('limitations', [])
                if not text.strip() and not data['image_data']:
                    reason = ' '.join(limitations) or 'Geen extraheerbare tekst.'
                    results.append(self.unread(filename, reason))
                    continue
                if len(text) > self.MAX_TEXT_PER_FILE:
                    data['text'] = text[:self.MAX_TEXT_PER_FILE]
                    limitations.append(f'Eerste {self.MAX_TEXT_PER_FILE} van {len(text)} tekens verwerkt.')
                data['coverage'] = {
                    'bestand': filename,
                    'status': 'deels gelezen' if limitations else 'gelezen',
                    'toelichting': ' '.join(limitations),
                }
                results.append(data)
            except Exception:
                results.append(self.unread(filename, 'Bestand kon niet worden geopend of uitgelezen.'))

        return results

    # ------------------------------------------------------------------ #
    #  Helpers                                                             #
    # ------------------------------------------------------------------ #

    # ------------------------------------------------------------------ #
    #  File-type parsers                                                   #
    # ------------------------------------------------------------------ #

    def _process_pdf(self, filepath: str, filename: str) -> dict:
        import pdfplumber

        parts = []
        empty_pages = 0

        with pdfplumber.open(filepath) as pdf:
            page_count = len(pdf.pages)
            for i, page in enumerate(pdf.pages[:self.MAX_PDF_PAGES]):
                text = page.extract_text() or ''
                if text.strip():
                    parts.append(f'[Pagina {i + 1}]\n{text}')
                else:
                    empty_pages += 1

        limitations = []
        if page_count > self.MAX_PDF_PAGES:
            limitations.append(f'Eerste {self.MAX_PDF_PAGES} van {page_count} pagina’s bekeken.')
        if empty_pages:
            limitations.append(f'{empty_pages} bekeken pagina’s zonder extraheerbare tekst.')

        return {
            'filename': filename,
            'type': 'pdf',
            'text': '\n\n'.join(parts),
            'image_data': None,
            'metadata': {'pages': page_count},
            'limitations': limitations,
        }

    def _process_pptx(self, filepath: str, filename: str) -> dict:
        from pptx import Presentation

        prs = Presentation(filepath)
        slides_content = []

        for i, slide in enumerate(prs.slides):
            slide_parts = []

            # Titel
            if slide.shapes.title and slide.shapes.title.text.strip():
                slide_parts.append(f'🔹 {slide.shapes.title.text.strip()}')

            # Alle shapes
            for shape in slide.shapes:
                if shape is slide.shapes.title:
                    continue
                if hasattr(shape, 'text') and shape.text.strip():
                    slide_parts.append(shape.text.strip())

            # Notities (speaker notes)
            if slide.has_notes_slide:
                notes = slide.notes_slide.notes_text_frame.text.strip()
                if notes:
                    slide_parts.append(f'[Speaker notes]: {notes}')

            if slide_parts:
                slides_content.append(f'[Slide {i + 1}]\n' + '\n'.join(slide_parts))

        return {
            'filename': filename,
            'type': 'pptx',
            'text': '\n\n'.join(slides_content),
            'image_data': None,
            'metadata': {'slides': len(prs.slides)},
        }

    def _process_xlsx(self, filepath: str, filename: str) -> dict:
        import openpyxl

        all_sheets = []
        limitations = []
        with (
            closing(openpyxl.load_workbook(filepath, data_only=True, read_only=True)) as values,
            closing(openpyxl.load_workbook(filepath, read_only=True)) as authored,
        ):
            sheet_names = values.sheetnames
            for sheet_name in sheet_names:
                rows_text, sheet_limits = self._xlsx_sheet_text(values[sheet_name], authored[sheet_name])
                limitations.extend(sheet_limits)
                if rows_text:
                    all_sheets.append('\n'.join([f'[Tabblad: {sheet_name}]', *rows_text]))

        return {
            'filename': filename,
            'type': 'xlsx',
            'text': '\n\n'.join(all_sheets),
            'image_data': None,
            'metadata': {'sheets': sheet_names},
            'limitations': limitations,
        }

    def _xlsx_sheet_text(self, values_sheet, authored_sheet) -> tuple[list[str], list[str]]:
        rows_text = []
        limitations = []
        filled_rows = 0
        missing_count = 0
        first_missing = None
        # Some writers leave the declared range smaller than the actual sheet.
        values_sheet.reset_dimensions()
        authored_sheet.reset_dimensions()
        values_rows = values_sheet.iter_rows(values_only=True)
        authored_rows = authored_sheet.iter_rows()
        for values, authored in zip(values_rows, authored_rows, strict=True):
            missing = [
                index for index, (value, cell) in enumerate(zip(values, authored, strict=True))
                if value is None and cell.data_type == 'f'
            ]
            if not missing and all(value is None for value in values):
                continue
            if filled_rows == self.MAX_ROWS_PER_SHEET:
                limitations.append(f'{values_sheet.title}: eerste {self.MAX_ROWS_PER_SHEET} gevulde rijen verwerkt.')
                break
            filled_rows += 1
            if missing:
                missing_count += len(missing)
                if first_missing is None:
                    first_missing = authored[missing[0]].coordinate

            row_text = ['' if value is None else str(value) for value in values]
            if any(value.strip() for value in row_text):
                for index in missing:
                    row_text[index] = '[Geen opgeslagen formule-uitkomst]'
                rows_text.append(' | '.join(row_text))

        if missing_count:
            limitations.append(
                f'Op tabblad {values_sheet.title} ontbreken opgeslagen formule-uitkomsten '
                f'({missing_count} in totaal, eerste cel {first_missing}).'
            )
        return rows_text, limitations

    def _process_docx(self, filepath: str, filename: str) -> dict:
        from docx import Document
        from docx.text.paragraph import Paragraph

        doc = Document(filepath)
        parts = []
        table_count = 0

        for block in doc.iter_inner_content():
            if isinstance(block, Paragraph):
                text = block.text
                if not text.strip():
                    continue
                if block.style.name.startswith('Heading'):
                    level_str = block.style.name.replace('Heading', '').strip()
                    level = int(level_str) if level_str.isdigit() else 2
                    text = '\n' + '#' * level + ' ' + text
                parts.append(text)
                continue

            table_count += 1
            rows = []
            for row in block.rows:
                cells = [cell.text.strip() for cell in row.cells]
                if not any(cell.replace('|', '').strip() for cell in cells):
                    continue
                before, after = row.grid_cols_before, row.grid_cols_after
                if before or after:
                    if min(before, after) < 0 or before + len(cells) + after > len(block.columns):
                        raise ValueError('Invalid omitted Word table columns')
                rows.append(' | '.join(['[Geen cel]'] * before + cells + ['[Geen cel]'] * after))
            if rows:
                parts.extend([f'\n[Tabel {table_count}]', *rows])

        return {
            'filename': filename,
            'type': 'docx',
            'text': '\n'.join(parts),
            'image_data': None,
            'metadata': {},
        }

    def _process_image(self, filepath: str, filename: str) -> dict:
        from PIL import Image

        with Image.open(filepath) as img:
            if img.mode not in ('RGB', 'RGBA'):
                img = img.convert('RGB')
            elif img.mode == 'RGBA':
                bg = Image.new('RGB', img.size, (255, 255, 255))
                bg.paste(img, mask=img.split()[3])
                img = bg

            # Verklein indien te groot
            max_dim = 1600
            if max(img.size) > max_dim:
                ratio = max_dim / max(img.size)
                img = img.resize(
                    (int(img.size[0] * ratio), int(img.size[1] * ratio)),
                    Image.LANCZOS
                )

            buf = io.BytesIO()
            img.save(buf, format='JPEG', quality=85)
            b64 = base64.standard_b64encode(buf.getvalue()).decode('utf-8')

        return {
            'filename': filename,
            'type': 'image',
            'text': f'[Afbeelding: {filename}]',
            'image_data': {'base64': b64, 'media_type': 'image/jpeg'},
            'metadata': {},
        }
