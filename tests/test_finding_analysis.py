"""Exercise the Flask flow, real parsers/exports and native Anthropic SSE offline."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import anthropic
from docx import Document
import httpx2
from office365.sharepoint.files.file import File as SharePointFile
from openpyxl import Workbook
import pdfplumber
from PIL import Image
import pytest
from reportlab.pdfgen import canvas

import app as web
from agent.audit_agent import DRAFT_NOTICE, MODEL
from parsers.file_processor import FileProcessor

SDK_CLIENT = anthropic.Anthropic
FINDING = 'Een dossier mist de notitie <minder dan vijf> en vervolgdatum.'
SUMMARY = 'Synthetisch concept over dossiervorming.'
ROOT = Path(__file__).resolve().parents[1]


def make_docx(text):
    data = io.BytesIO()
    doc = Document()
    doc.add_paragraph(text)
    doc.save(data)
    data.seek(0)
    return data


def draft(*sources):
    return {
        'bevindingen': [
            {'bron': source, 'jaar': '', 'bevinding': FINDING,
             'relevantie': 'Dossiervorming ligt binnen de auditscope.', 'prioriteit': 'Middel'}
            for source in sources
        ],
        'aandachtspunten': [{'onderwerp': 'Dossiers', 'toelichting': 'Controleer de notitie.'}],
        'samenvatting': SUMMARY,
        'metadata': {'bestanden_geanalyseerd': 999, 'model': 'onjuist'},
    }


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(web, 'UPLOAD_FOLDER', tmp_path / 'exports')
    monkeypatch.delenv('ANTHROPIC_API_KEY', raising=False)
    return web.app.test_client()


def stream_client(monkeypatch, text, *, stop='end_turn', thinking=False, terminal=True,
                  split_blocks=False, transform_events=None):
    requests = []

    def handler(request):
        requests.append(json.loads(request.content))
        events = [{'type': 'message_start', 'message': {
            'type': 'message', 'id': 'msg_synthetic', 'model': MODEL, 'role': 'assistant',
            'content': [], 'stop_reason': None, 'stop_sequence': None,
            'usage': {'input_tokens': 42, 'output_tokens': 0},
        }}]
        index = 0
        if thinking:
            events.extend([
                {'type': 'content_block_start', 'index': 0, 'content_block': {
                    'type': 'thinking', 'thinking': '', 'signature': '',
                }},
                {'type': 'content_block_delta', 'index': 0, 'delta': {
                    'type': 'thinking_delta', 'thinking': 'SYNTHETISCH verbogen modeldenken.',
                }},
                {'type': 'content_block_stop', 'index': 0},
            ])
            index = 1
        if text is not None:
            midpoint = len(text) // 2
            visible_blocks = [text[:midpoint], text[midpoint:]] if split_blocks else [text]
            for block in visible_blocks:
                events.append({'type': 'content_block_start', 'index': index,
                               'content_block': {'type': 'text', 'text': ''}})
                cut = len(block) // 2
                for chunk in (block[:cut], block[cut:]):
                    events.append({'type': 'content_block_delta', 'index': index,
                                   'delta': {'type': 'text_delta', 'text': chunk}})
                events.append({'type': 'content_block_stop', 'index': index})
                index += 1
        events.append({'type': 'message_delta', 'delta': {'stop_reason': stop, 'stop_sequence': None},
                       'usage': {'output_tokens': 120}})
        if terminal:
            events.append({'type': 'message_stop'})
        if transform_events:
            transform_events(events)
        body = ''.join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events)
        return httpx2.Response(200, headers={'content-type': 'text/event-stream'}, text=body)

    def factory(**kwargs):
        assert kwargs['max_retries'] == 0
        assert kwargs['open_telemetry'] is False
        return SDK_CLIENT(**kwargs, http_client=httpx2.Client(transport=httpx2.MockTransport(handler)))

    monkeypatch.setattr(anthropic, 'Anthropic', factory)
    return requests


def analyze(client, files, **fields):
    response = client.post('/analyze', data={'api_key': 'synthetic-fixture', 'files[]': files, **fields},
                           content_type='multipart/form-data', buffered=True)
    assert response.status_code == 200 and response.mimetype == 'text/event-stream'
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]


def test_upload_and_download_include_same_validated_concept_and_coverage(client, monkeypatch):
    real_workspace = web.TemporaryDirectory
    directories = []

    def workspace(**kwargs):
        temp = real_workspace(**kwargs)
        directories.append(Path(temp.name))
        return temp

    monkeypatch.setattr(web, 'TemporaryDirectory', workspace)
    files = [
        (make_docx('Bron A met een historische bevinding.'), 'notities.docx'),
        (make_docx('Bron B met een andere tekst.'), 'notities.docx'),
        (make_docx('Inleiding en informatie. ' * 280), 'lang.docx'),
        (io.BytesIO(b'Geen geldig document.'), 'kapot.docx'),
        (io.BytesIO(b'Ongeschikt formaat.'), 'invoer.txt'),
    ]
    requests = stream_client(monkeypatch, json.dumps(draft('notities.docx', 'notities_2.docx')),
                             thinking=True, split_blocks=True)
    events = analyze(client, files, lookback_years='4', keywords='dossiervorming',
                     engagement_letter=(make_docx('Scope: auditdossiers.'), 'scope.docx'))
    assert len(requests) == 1
    request = requests[0]
    assert request['model'] == MODEL and request['stream'] is True
    content = request['messages'][0]['content']
    assert 'Scope: auditdossiers.' in content[0]['text']
    by_name = {}
    for block in content[1:]:
        assert block['text'].startswith('BRONGEGEVENS\n')
        source = json.loads(block['text'].split('\n', 1)[1])
        by_name[source['bron']] = source['tekst']
    assert set(by_name) == {'notities.docx', 'notities_2.docx', 'lang.docx'}
    assert 'Bron A' in by_name['notities.docx'] and 'Bron B' in by_name['notities_2.docx']
    assert len(by_name['lang.docx']) == 4000

    done = events[-1]
    assert done['type'] == 'done', events
    assert 'modeldenken' not in json.dumps(events)
    report = done['report']
    assert report['metadata']['bestanden_geanalyseerd'] == 2
    assert report['metadata']['bestanden_deels_gelezen'] == 1
    assert report['metadata']['model'] == MODEL
    assert report['metadata']['kijktermijn_jaren'] == 4
    assert report['metadata']['opdrachtbrief_gebruikt'] and report['metadata']['zoektermen_gebruikt']
    coverage = {source['bestand']: source['status'] for source in report['bronstatus']}
    assert coverage == {'notities.docx': 'gelezen', 'notities_2.docx': 'gelezen',
                        'lang.docx': 'deels gelezen', 'kapot.docx': 'niet gelezen',
                        'invoer.txt': 'niet gelezen', 'scope.docx': 'gelezen'}

    identifier = done['upload_id']
    html = client.get(f'/download/{identifier}/html').text
    with client.get(f'/download/{identifier}/docx') as response:
        assert response.status_code == 200
        doc = Document(io.BytesIO(response.data))
    with client.get(f'/download/{identifier}/pdf') as response:
        assert response.status_code == 200
        with pdfplumber.open(io.BytesIO(response.data)) as pdf:
            pdf_text = '\n'.join(page.extract_text() or '' for page in pdf.pages)
    assert done['report_html'].strip() in html
    common = [DRAFT_NOTICE, MODEL, SUMMARY, 'notities_2.docx', 'lang.docx', 'kapot.docx',
              'invoer.txt', 'scope.docx', 'Kijktermijn: 4 jaar', 'Zoektermen gebruikt: ja']
    for output in (html, '\n'.join(p.text for p in doc.paragraphs), pdf_text):
        line = ' '.join(output.split())
        assert all(item in line for item in common)
        assert 'GIAS 13.2 Compliant' not in output
    assert '&lt;minder dan vijf&gt;' in html
    assert '<minder dan vijf>' in pdf_text
    assert {path.name for path in (web.UPLOAD_FOLDER / identifier).iterdir()} == {
        'report.html', 'report.docx', 'report.pdf',
    }
    assert len(directories) == 2 and not any(path.exists() for path in directories)


@pytest.mark.parametrize('case,stop', [
    ('malformed', 'end_turn'),
    ('missing-fields', 'end_turn'),
    ('foreign-source', 'end_turn'),
    ('invalid-scale', 'end_turn'),
    ('truncated', 'max_tokens'),
    ('refused', 'refusal'),
    ('thinking-only', 'end_turn'),
    ('missing-terminal-event', 'end_turn'),
])
def test_invalid_or_incomplete_model_output_creates_no_export(client, monkeypatch, case, stop):
    valid = draft('historisch.docx')
    if case == 'malformed':
        text = '{'
    elif case == 'missing-fields':
        text = json.dumps({'samenvatting': SUMMARY})
    elif case == 'foreign-source':
        text = json.dumps(draft('niet-beschikbaar.docx'))
    elif case == 'invalid-scale':
        valid['bevindingen'][0]['prioriteit'] = 'Kritiek'
        text = json.dumps(valid)
    elif case == 'thinking-only':
        text = None
    else:
        text = json.dumps(valid)
    requests = stream_client(monkeypatch, text, stop=stop, thinking=case == 'thinking-only',
                             terminal=case != 'missing-terminal-event')
    result = analyze(client, [(make_docx('Synthetische brontekst.'), 'historisch.docx')])
    assert len(requests) == 1
    assert result[-1]['type'] == 'error'
    assert set(result[-1]) == {'type', 'message'}
    assert not web.UPLOAD_FOLDER.exists()


@pytest.mark.parametrize('fault', [
    'non-assistant', 'open-block', 'unmatched-delta', 'duplicate-close',
    'missing-end-turn', 'second-message', 'unconfigured-tool-block',
])
def test_invalid_anthropic_event_lifecycle_creates_no_export(client, monkeypatch, fault):
    def transform(events):
        close = next(i for i, event in enumerate(events) if event['type'] == 'content_block_stop')
        if fault == 'non-assistant':
            events[0]['message']['role'] = 'user'
        elif fault == 'open-block':
            del events[close]
        elif fault == 'unmatched-delta':
            events[2]['index'] = 4
        elif fault == 'duplicate-close':
            events.insert(close, dict(events[close]))
        elif fault == 'missing-end-turn':
            del events[-2]
        elif fault == 'second-message':
            events.append(events[0])
        elif fault == 'unconfigured-tool-block':
            events[close + 1:close + 1] = [
                {'type': 'content_block_start', 'index': 1, 'content_block': {
                    'type': 'tool_use', 'id': 'fixture-use', 'name': 'unconfigured', 'input': {},
                }},
                {'type': 'content_block_stop', 'index': 1},
            ]

    requests = stream_client(monkeypatch, json.dumps(draft('historisch.docx')), transform_events=transform)
    events = analyze(client, [(make_docx('Synthetische brontekst.'), 'historisch.docx')])
    assert len(requests) == 1
    assert events[-1] == {'type': 'error', 'message': 'Claude heeft geen volledig, bruikbaar antwoord gegeven.'}
    assert not web.UPLOAD_FOLDER.exists()


def test_image_engagement_letter_is_unread_and_absent_from_provider(client, monkeypatch):
    image = io.BytesIO()
    Image.new('RGB', (64, 48), '#4682b4').save(image, format='PNG')
    image.seek(0)
    requests = stream_client(monkeypatch, json.dumps(draft('proef.docx')))
    events = analyze(client, [(make_docx('Synthetische brontekst.'), 'proef.docx')],
                     engagement_letter=(image, 'scope.png'))
    assert len(requests) == 1 and events[-1]['type'] == 'done'
    blocks = requests[0]['messages'][0]['content']
    parameters = json.loads(blocks[0]['text'].split('\n', 1)[1])
    assert parameters['opdrachtbrief'] == ''
    assert all(block['type'] == 'text' and 'scope.png' not in block['text'] for block in blocks)
    report = events[-1]['report']
    assert report['metadata']['opdrachtbrief_gebruikt'] is False
    assert {'bestand': 'scope.png', 'status': 'niet gelezen',
            'toelichting': 'Een opdrachtbrief vereist extraheerbare tekst.',
            'rol': 'opdrachtbrief'} in report['bronstatus']


def test_empty_advisory_and_sharepoint_failure_use_local_scope(client, monkeypatch):
    find = Mock(side_effect=ConnectionError('Interne fixturetekst.'))
    monkeypatch.setattr(web.SharePointConnector, 'fetch_files', find)
    empty = {**draft(), 'samenvatting': 'Geen relevante bevindingen in dit synthetische menu.'}
    requests = stream_client(monkeypatch, json.dumps(empty))
    result = analyze(
        client, [(make_docx('Dit menu bevat geen auditbevindingen.'), 'menu.docx')],
        sp_site_url='https://example.invalid', sp_folder='sample',
        sp_username='fixture-account', sp_password='fixture-value',
    )
    assert len(requests) == 1 and find.call_count == 1
    done = result[-1]
    assert done['type'] == 'done' and done['report']['bevindingen'] == []
    assert 'Het concept bevat geen relevante bevindingen.' in done['report_html']
    assert 'SharePoint-bestanden konden niet volledig worden opgehaald.' in done['report_html']
    assert 'Interne fixturetekst.' not in json.dumps(result)


@pytest.mark.parametrize('failure', [None, 'empty', 'partial-error'])
def test_sharepoint_native_deferred_download_keeps_stream_open_and_confines_cleanup(
    tmp_path, monkeypatch, failure,
):
    local_bytes = make_docx('Vooraf aanwezige lokale bron.').getvalue()
    remote_bytes = make_docx('Synthetische SharePoint-bron.').getvalue()
    prior = tmp_path / 'bron.docx'
    prior.write_bytes(local_bytes)
    queue = []

    class DeferredFile:
        download = SharePointFile.download

        def __init__(self, name, data, incomplete=False):
            self.name = name
            self.data = data
            self.incomplete = incomplete

        def ensure_property(self, name):
            assert name == 'ServerRelativePath'
            return SimpleNamespace(after_execute=lambda callback: callback(None))

        def get_content(self):
            def schedule(callback):
                def complete():
                    callback(SimpleNamespace(value=self.data))
                    if self.incomplete:
                        raise OSError('Synthetische onderbreking na gedeeltelijke bytes.')
                queue.append(complete)
            return SimpleNamespace(after_execute=schedule)

    remote = [DeferredFile('bron.docx', remote_bytes)]
    if failure:
        remote.append(DeferredFile('onderbroken.docx', b'' if failure == 'empty' else b'deel',
                                   incomplete=failure == 'partial-error'))

    class Context:
        web = SimpleNamespace(title='Synthetische bibliotheek',
                              get_folder_by_server_relative_url=lambda _: SimpleNamespace(files=remote))

        def __init__(self, url):
            assert url == 'https://example.invalid'

        def with_credentials(self, _credentials):
            return self

        def load(self, _resource):
            pass

        def execute_query(self):
            while queue:
                queue.pop(0)()

    monkeypatch.setattr('office365.sharepoint.client_context.ClientContext', Context)
    args = ('https://example.invalid', '/synthetisch', 'fixture', 'fixture', str(tmp_path))
    if failure:
        with pytest.raises(OSError, match='geen gedownloade bytes|gedeeltelijke bytes'):
            web.SharePointConnector().fetch_files(*args)
    else:
        assert web.SharePointConnector().fetch_files(*args) == [str(tmp_path / 'bron_2.docx')]
    assert prior.read_bytes() == local_bytes
    assert (tmp_path / 'bron_2.docx').read_bytes() == remote_bytes
    assert Document(tmp_path / 'bron_2.docx').paragraphs[0].text == 'Synthetische SharePoint-bron.'
    assert not (tmp_path / 'onderbroken.docx').exists()


def test_unreadable_only_reports_reason_without_opening_model(client, monkeypatch):
    never = Mock(side_effect=AssertionError('A model client cannot read an empty batch.'))
    monkeypatch.setattr(web, 'AuditAgent', never)
    result = analyze(client, [(io.BytesIO(b''), 'onleesbaar.docx')])
    assert result[-1]['type'] == 'error'
    assert result[-1]['bronstatus'][0]['status'] == 'niet gelezen'
    never.assert_not_called()
    assert not web.UPLOAD_FOLDER.exists()


def test_failed_export_does_not_leave_partial_downloads(client, monkeypatch):
    stream_client(monkeypatch, json.dumps(draft('proef.docx')))
    monkeypatch.setattr(web.ReportGenerator, 'generate_pdf', Mock(side_effect=OSError))
    result = analyze(client, [(make_docx('Synthetische bron.'), 'proef.docx')])
    assert result[-1]['type'] == 'error'
    assert web.UPLOAD_FOLDER.is_dir() and not list(web.UPLOAD_FOLDER.iterdir())


@pytest.mark.parametrize('value', ['0', '11', 'drie'])
def test_invalid_lookback_is_rejected(client, value):
    result = analyze(client, [(make_docx('Testbron.'), 'proef.docx')], lookback_years=value)
    assert result == [{'type': 'error', 'message': 'Kijktermijn moet een geheel getal van 1 tot 10 jaar zijn.'}]


def test_home_shows_draft_purpose_and_provider_notice(client):
    page = client.get('/').text
    assert 'Historische auditbevindingen voor beoordeling door de auditor' in page
    assert 'naar Anthropic' in page
    assert 'GIAS 13.2 Compliant' not in page


def test_configured_server_key_stays_server_side(client, monkeypatch):
    sentinel = 'synthetic-server-setting'
    monkeypatch.setenv('ANTHROPIC_API_KEY', sentinel)
    page = client.get('/').text
    assert sentinel not in page and 'data-server-key="true"' in page
    requests = stream_client(monkeypatch, json.dumps(draft('proef.docx')))
    events = analyze(client, [(make_docx('Testbron.'), 'proef.docx')], api_key='')
    assert events[-1]['type'] == 'done' and len(requests) == 1
    assert sentinel not in json.dumps(events)


def test_fixture_case_selection_stays_offline():
    env = dict(os.environ, PYTHON_DOTENV_DISABLED='1', OTEL_SDK_DISABLED='true')
    for key in ('ANTHROPIC_API_KEY', 'ORQ_API_KEY', 'PYTHONPATH'):
        env.pop(key, None)
    for args, case, count in [
        (['evals/trace_case.py', '--dry-run', '--case', 'empty'], 'empty', 1),
        (['-m', 'evals.trace_case', '--case', 'normal'], 'normal', 2),
        (['-m', 'evals.trace_case', '--dry-run', '--case', 'injection'], 'injection', 2),
    ]:
        result = subprocess.run([sys.executable, '-B', *args], cwd=ROOT, env=env, timeout=15,
                                capture_output=True, check=True, text=True).stdout
        header, payload = result.split('\n', 1)
        assert header == f'=== CASE: {case} ==='
        turns = json.loads(payload)
        assert sum(turn['text'].startswith('BRONGEGEVENS\n') for turn in turns) == count


def test_parser_keeps_short_pdf_text_and_records_limits(tmp_path):
    short = tmp_path / 'kort.pdf'
    pdf = canvas.Canvas(str(short))
    pdf.drawString(60, 750, 'Korte synthetische bevinding.')
    pdf.save()
    long = tmp_path / 'lang.pdf'
    pdf = canvas.Canvas(str(long))
    for number in range(1, 17):
        pdf.drawString(60, 750, f'Synthetisch bronfragment {number}.')
        pdf.showPage()
    pdf.save()
    worksheet = tmp_path / 'rijen.xlsx'
    workbook = Workbook()
    for number in range(1, 63):
        workbook.active.append([f'Rij {number}'])
    workbook.save(worksheet)
    extracted = FileProcessor().process_files([str(short), str(long), str(worksheet)])
    assert extracted[0]['coverage']['status'] == 'gelezen'
    assert 'Korte synthetische bevinding.' in extracted[0]['text']
    assert extracted[1]['coverage']['status'] == 'deels gelezen'
    assert '15 van 16' in extracted[1]['coverage']['toelichting']
    assert '[Pagina 16]' not in extracted[1]['text']
    assert extracted[2]['coverage']['status'] == 'deels gelezen'
    assert '60 gevulde rijen' in extracted[2]['coverage']['toelichting']
    assert 'Rij 61' not in extracted[2]['text']


def test_image_limit_names_the_omitted_source(tmp_path):
    paths = []
    for number in range(5):
        image = tmp_path / f'proef-{number}.png'
        Image.new('RGB', (64, 64), '#ffffff').save(image)
        paths.append(str(image))
    extracted = FileProcessor().process_files(paths)
    assert [source['coverage']['status'] for source in extracted] == ['gelezen'] * 4 + ['niet gelezen']
    assert all(source['image_data'] for source in extracted[:4])
    assert extracted[-1]['coverage']['bestand'] == 'proef-4.png'
    assert '4 afbeeldingen' in extracted[-1]['coverage']['toelichting']
