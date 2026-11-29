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
                if not text.strip() and not data['image_data']:
                    results.append(self.unread(filename, 'Geen extraheerbare tekst.'))
                    continue
                limitations = data.pop('limitations', [])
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

        wb = openpyxl.load_workbook(filepath, data_only=True, read_only=True)
        all_sheets = []

        limitations = []
        sheet_names = wb.sheetnames
        try:
            for sheet_name in sheet_names:
                rows_text = []
                for row in wb[sheet_name].iter_rows(values_only=True):
                    if not any(v is not None for v in row):
                        continue
                    if len(rows_text) == self.MAX_ROWS_PER_SHEET:
                        limitations.append(f'{sheet_name}: eerste {self.MAX_ROWS_PER_SHEET} gevulde rijen verwerkt.')
                        break
                    rows_text.append(' | '.join('' if v is None else str(v) for v in row))
                if rows_text:
                    all_sheets.append('\n'.join([f'[Tabblad: {sheet_name}]', *rows_text]))
        finally:
            wb.close()

        return {
            'filename': filename,
            'type': 'xlsx',
            'text': '\n\n'.join(all_sheets),
            'image_data': None,
            'metadata': {'sheets': sheet_names},
            'limitations': limitations,
        }

    def _process_docx(self, filepath: str, filename: str) -> dict:
        from docx import Document

        doc = Document(filepath)
        parts = []

        for para in doc.paragraphs:
            if not para.text.strip():
                continue
            if para.style.name.startswith('Heading'):
                level_str = para.style.name.replace('Heading', '').strip()
                level = int(level_str) if level_str.isdigit() else 2
                parts.append('\n' + '#' * level + ' ' + para.text)
            else:
                parts.append(para.text)

        for i, table in enumerate(doc.tables):
            rows = []
            for row in table.rows:
                row_text = ' | '.join(c.text.strip() for c in row.cells)
                if row_text.replace('|', '').strip():
                    rows.append(row_text)
            if rows:
                parts.extend([f'\n[Tabel {i + 1}]', *rows])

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
