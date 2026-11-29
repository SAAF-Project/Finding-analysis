import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from dotenv import load_dotenv
from flask import Flask, Response, render_template, request, send_file, stream_with_context

from agent.audit_agent import AuditAgent
from parsers.file_processor import FileProcessor, IMAGE_EXTENSIONS, SUPPORTED_EXTENSIONS
from parsers.sharepoint_connector import SharePointConnector
from parsers.source_files import unique_source_path
from report.report_generator import ReportGenerator

load_dotenv()

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 200 * 1024 * 1024
UPLOAD_FOLDER = Path(__file__).resolve().parent / 'uploads'
REPORT_FORMATS = ('html', 'docx', 'pdf')


def sse(event: dict) -> str:
    return f'data: {json.dumps(event)}\n\n'


def sse_error(message: str) -> Response:
    return Response(sse({'type': 'error', 'message': message}), mimetype='text/event-stream')


@app.route('/')
def index():
    return render_template('index.html', has_server_api_key=bool(os.getenv('ANTHROPIC_API_KEY')))


@app.route('/analyze', methods=['POST'])
def analyze():
    api_key = request.form.get('api_key', '').strip() or os.getenv('ANTHROPIC_API_KEY', '').strip()
    if not api_key:
        return sse_error('Claude API-sleutel is vereist.')
    try:
        lookback_years = int(request.form.get('lookback_years', 3))
        if not 1 <= lookback_years <= 10:
            raise ValueError
    except ValueError:
        return sse_error('Kijktermijn moet een geheel getal van 1 tot 10 jaar zijn.')

    keywords = request.form.get('keywords', '').strip()
    sharepoint = tuple(request.form.get(field, '').strip() for field in (
        'sp_site_url', 'sp_folder', 'sp_username', 'sp_password',
    ))
    local_files = [file for file in request.files.getlist('files[]') if file.filename]
    engagement = request.files.get('engagement_letter')
    if not local_files and not all(sharepoint):
        return sse_error('Voeg historische bronbestanden of volledige SharePoint-gegevens toe.')

    processor = FileProcessor()
    workspace = TemporaryDirectory(prefix='finding-sources-')
    source_dir = Path(workspace.name)
    paths = []
    unread = []
    engagement_path = None
    engagement_data = None
    try:
        for file in local_files:
            if Path(file.filename).suffix.lower() not in SUPPORTED_EXTENSIONS:
                unread.append(processor.unread(file.filename, 'Bestandsformaat niet ondersteund.'))
                continue
            path = unique_source_path(source_dir, file.filename)
            file.save(path)
            paths.append(str(path))
        if engagement and engagement.filename:
            suffix = Path(engagement.filename).suffix.lower()
            if suffix in IMAGE_EXTENSIONS:
                engagement_data = processor.unread(engagement.filename, 'Een opdrachtbrief vereist extraheerbare tekst.')
            elif suffix in SUPPORTED_EXTENSIONS:
                context = source_dir / 'opdrachtbrief'
                context.mkdir()
                engagement_path = unique_source_path(context, engagement.filename)
                engagement.save(engagement_path)
            else:
                engagement_data = processor.unread(engagement.filename, 'Bestandsformaat niet ondersteund.')
    except OSError:
        workspace.cleanup()
        return sse_error('Tijdelijke bronbestanden konden niet worden opgeslagen.')

    def generate():
        upload_id = str(uuid4())
        warnings = []
        try:
            with workspace:
                if all(sharepoint):
                    yield sse({'type': 'progress', 'message': 'Historische bestanden ophalen uit SharePoint.'})
                    try:
                        paths.extend(SharePointConnector().fetch_files(*sharepoint, str(source_dir)))
                    except Exception:
                        warnings.append('SharePoint-bestanden konden niet volledig worden opgehaald.')
                elif any(sharepoint):
                    warnings.append('SharePoint-gegevens waren onvolledig. Alleen lokale bronnen verwerkt.')
                for warning in warnings:
                    yield sse({'type': 'progress', 'message': warning})

                yield sse({'type': 'progress', 'message': 'Historische bronbestanden uitlezen.'})
                extracted = processor.process_files(paths) + unread
                context_data = processor.process_single_file(str(engagement_path)) if engagement_path else engagement_data

            if not any(source['text'] or source['image_data'] for source in extracted):
                yield sse({'type': 'error', 'message': 'Geen leesbaar historisch bronmateriaal beschikbaar.',
                           'bronstatus': [source['coverage'] for source in extracted]})
                return

            yield sse({'type': 'progress', 'message': 'Claude maakt een concept voor de auditor.'})
            for event in AuditAgent(api_key).analyze_stream(
                extracted, lookback_years, engagement_data=context_data, keywords=keywords,
            ):
                if event['type'] == 'error':
                    yield sse(event)
                    return
                report = event['report']

            report['meldingen'] = warnings
            yield sse({'type': 'progress', 'message': 'Concept beschikbaar maken als HTML, Word en PDF.'})
            generator = ReportGenerator()
            report_html = generator.render_body(report)
            UPLOAD_FOLDER.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix='.report-', dir=UPLOAD_FOLDER) as staging:
                files = Path(staging)
                generator.generate_html(report, str(files / 'report.html'))
                generator.generate_docx(report, str(files / 'report.docx'))
                generator.generate_pdf(report, str(files / 'report.pdf'))
                files.rename(UPLOAD_FOLDER / upload_id)
            yield sse({'type': 'done', 'upload_id': upload_id, 'report': report, 'report_html': report_html})
        except Exception:
            yield sse({'type': 'error', 'message': 'De analyse of het conceptrapport kon niet worden afgerond.'})

    response = Response(
        stream_with_context(generate()), mimetype='text/event-stream',
        headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'},
    )
    response.call_on_close(workspace.cleanup)
    return response


@app.route('/download/<upload_id>/<fmt>')
def download(upload_id, fmt):
    try:
        if str(UUID(upload_id)) != upload_id:
            raise ValueError
    except ValueError:
        return 'Rapport niet gevonden', 404
    if fmt not in REPORT_FORMATS:
        return 'Ongeldig formaat', 400
    path = UPLOAD_FOLDER / upload_id / f'report.{fmt}'
    if not path.is_file():
        return 'Rapport niet gevonden', 404
    return send_file(path, as_attachment=True, download_name=f'audit_rapport.{fmt}', max_age=0)


if __name__ == '__main__':
    app.run(host='127.0.0.1', port=5000, threaded=True)
