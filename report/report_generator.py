from pathlib import Path
from xml.sax.saxutils import escape

from jinja2 import Environment, FileSystemLoader, select_autoescape

TEMPLATES = Environment(
    loader=FileSystemLoader(Path(__file__).resolve().parents[1] / 'templates'),
    autoescape=select_autoescape(['html']),
)
TITLE = 'Audit Bevindingenoverzicht'


def report_sections(report: dict) -> list[tuple[str, list[str]]]:
    """One content contract for the screen and all export formats."""
    meta = report['metadata']
    sections = [
        ('Uitvoering', [
            meta['concept'],
            f"Model: {meta['model']}",
            f"Analysedatum: {meta['analysedatum']}",
            f"Kijktermijn: {meta['kijktermijn_jaren']} jaar",
            f"Geanalyseerde bronnen zonder gemelde leesbeperking: {meta['bestanden_geanalyseerd']}",
            f"Deels gelezen bronnen: {meta['bestanden_deels_gelezen']}",
            'Opdrachtbrief gebruikt: ' + ('ja' if meta['opdrachtbrief_gebruikt'] else 'nee'),
            'Zoektermen gebruikt: ' + ('ja' if meta['zoektermen_gebruikt'] else 'nee'),
        ]),
        ('Bronstatus', [
            f"{source['bestand']}"
            + (' (opdrachtbrief)' if source.get('rol') == 'opdrachtbrief' else '')
            + f" — {source['status']}"
            + (f". {source['toelichting']}" if source['toelichting'] else '.')
            for source in report['bronstatus']
        ] + report.get('meldingen', [])),
        ('Samenvatting', [report['samenvatting']]),
        ('Relevante bevindingen', [
            f"{finding['prioriteit']} — {finding['bron']} — {finding['jaar'] or 'jaar onbekend'}\n"
            f"{finding['bevinding']}\nRelevantie: {finding['relevantie']}"
            for finding in report['bevindingen']
        ] or ['Het concept bevat geen relevante bevindingen.']),
    ]
    if report['aandachtspunten']:
        sections.append(('Aandachtspunten voor de auditor', [
            f"{item['onderwerp']}\n{item['toelichting']}" for item in report['aandachtspunten']
        ]))
    return sections


class ReportGenerator:
    """Render the same validated concept to the UI, HTML, Word and PDF."""

    def render_body(self, report_data: dict) -> str:
        return TEMPLATES.get_template('report_sections.html').render(sections=report_sections(report_data))

    def generate_html(self, report_data: dict, output_path: str) -> None:
        html = TEMPLATES.get_template('report_template.html').render(
            title=TITLE, sections=report_sections(report_data),
        )
        Path(output_path).write_text(html, encoding='utf-8')

    def generate_docx(self, report_data: dict, output_path: str) -> None:
        from docx import Document

        doc = Document()
        doc.add_heading(TITLE, 0)
        for heading, paragraphs in report_sections(report_data):
            doc.add_heading(heading, 1)
            for text in paragraphs:
                doc.add_paragraph(text)
        doc.save(output_path)

    def generate_pdf(self, report_data: dict, output_path: str) -> None:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Paragraph, SimpleDocTemplate

        styles = getSampleStyleSheet()
        body = styles['BodyText']
        body.spaceAfter = 7
        story = [Paragraph(escape(TITLE), styles['Title'])]
        for heading, paragraphs in report_sections(report_data):
            story.append(Paragraph(escape(heading), styles['Heading2']))
            for text in paragraphs:
                story.append(Paragraph(escape(text).replace('\n', '<br/>'), body))
        SimpleDocTemplate(output_path, pagesize=A4).build(story)
