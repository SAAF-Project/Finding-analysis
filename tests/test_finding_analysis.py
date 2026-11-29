"""Exercise the Flask flow, real parsers/exports and native Anthropic SSE offline."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import anthropic
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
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


def make_formula_workbook(*, missing=False, stale_dimensions=False):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Controle'
    sheet.append(['Dossier', 'Aantal', 'Beoordeeld', 'Opmerking'])
    sheet.append(['A', '=2-2', False, '=letterlijke tekst'])
    sheet['D2'].data_type = 's'
    if missing:
        sheet.append(['B', '=3+5', True, 'Open dossier'])
        sheet['D5'] = '=1+1'
    original = io.BytesIO()
    workbook.save(original)
    saved = io.BytesIO()
    ns = {'x': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
    with ZipFile(original) as source, ZipFile(saved, 'w') as target:
        for member in source.infolist():
            data = source.read(member)
            if member.filename == 'xl/worksheets/sheet1.xml':
                sheet_xml = ET.fromstring(data)
                cache = sheet_xml.find(".//x:c[@r='B2']/x:v", ns)
                assert cache is not None and cache.text is None
                # openpyxl writes formulas but does not produce saved results.
                cache.text = '0'
                if stale_dimensions:
                    sheet_xml.find('x:dimension', ns).set('ref', 'A1:D2')
                data = ET.tostring(sheet_xml)
            target.writestr(member, data)
    saved.seek(0)
    return saved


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


def test_docx_upload_sends_paragraphs_and_tables_in_document_order(client, monkeypatch):
    def interleaved_source():
        source = io.BytesIO()
        doc = Document()
        doc.add_heading('Afdeling A', 1)
        doc.add_table(rows=1, cols=1).cell(0, 0).text = 'Bewijs A'
        doc.add_heading('Afdeling B', 2)
        doc.add_paragraph('Toelichting B')
        doc.add_table(rows=1, cols=1).cell(0, 0).text = 'Bewijs B'
        doc.add_paragraph('Bijlage ' * 600)
        doc.save(source)
        source.seek(0)
        return source

    requests = stream_client(monkeypatch, json.dumps(draft('afdelingen.docx')))
    events = analyze(client, [(interleaved_source(), 'afdelingen.docx')],
                     engagement_letter=(interleaved_source(), 'scope.docx'))
    assert len(requests) == 1 and events[-1]['type'] == 'done'
    scope_block, history_block = requests[0]['messages'][0]['content']
    scope = json.loads(scope_block['text'].split('\n', 1)[1])
    history = json.loads(history_block['text'].split('\n', 1)[1])
    ordered = '\n# Afdeling A\n\n[Tabel 1]\nBewijs A\n\n## Afdeling B\nToelichting B\n\n[Tabel 2]\nBewijs B'
    for content in (scope['opdrachtbrief'], history['tekst']):
        assert content.startswith(ordered)
        assert len(content) == FileProcessor.MAX_TEXT_PER_FILE
    assert history['bronstatus']['status'] == 'deels gelezen'
    assert events[-1]['report']['bronstatus'][-1]['status'] == 'deels gelezen'


def test_docx_omitted_grid_cells_keep_dossier_in_its_own_column(client, monkeypatch):
    def table_with_omission(column):
        source = io.BytesIO()
        doc = Document()
        table = doc.add_table(rows=2, cols=2)
        table.cell(0, 0).text = 'GOEDGEKEURD'
        table.cell(0, 1).text = 'AFGEKEURD'
        table.cell(1, column).text = 'DOSSIER-X'
        row = table.rows[1]._tr
        row.remove(row.tc_lst[1 - column])
        skipped = OxmlElement('w:gridBefore' if column else 'w:gridAfter')
        skipped.set(qn('w:val'), '1')
        row.get_or_add_trPr().append(skipped)
        doc.save(source)
        source.seek(0)
        return source

    requests = stream_client(monkeypatch, json.dumps(draft('goed.docx', 'afgekeurd.docx')))
    events = analyze(client, [(table_with_omission(0), 'goed.docx'),
                              (table_with_omission(1), 'afgekeurd.docx')])
    assert len(requests) == 1 and events[-1]['type'] == 'done'
    blocks = requests[0]['messages'][0]['content'][1:]
    texts = [json.loads(block['text'].split('\n', 1)[1])['tekst'] for block in blocks]
    assert 'GOEDGEKEURD | AFGEKEURD\nDOSSIER-X | [Geen cel]' in texts[0]
    assert 'GOEDGEKEURD | AFGEKEURD\n[Geen cel] | DOSSIER-X' in texts[1]
    assert events[-1]['report']['metadata']['bestanden_geanalyseerd'] == 2


@pytest.mark.parametrize('case', ['stored', 'missing', 'understated-range'])
def test_xlsx_request_and_exports_distinguish_missing_and_stored_results(client, monkeypatch, case):
    missing = case != 'stored'
    requests = stream_client(monkeypatch, json.dumps(draft('controle.xlsx')))
    source = make_formula_workbook(missing=missing, stale_dimensions=case == 'understated-range')
    events = analyze(client, [(source, 'controle.xlsx')])
    assert len(requests) == 1
    history = json.loads(requests[0]['messages'][0]['content'][1]['text'].split('\n', 1)[1])
    assert 'A | 0 | False | =letterlijke tekst' in history['tekst']
    done = events[-1]
    assert done['type'] == 'done', events
    assert history['bronstatus'] == done['report']['bronstatus'][0]
    metadata = done['report']['metadata']
    assert metadata['bestanden_geanalyseerd'] == int(not missing)
    assert metadata['bestanden_deels_gelezen'] == int(missing)
    if not missing:
        assert history['bronstatus']['status'] == 'gelezen'
        assert '[Geen opgeslagen formule-uitkomst]' not in history['tekst']
        return

    assert 'B | [Geen opgeslagen formule-uitkomst] | True | Open dossier' in history['tekst']
    assert '=3+5' not in history['tekst'] and '=1+1' not in history['tekst']
    assert history['bronstatus']['status'] == 'deels gelezen'
    notice = 'Op tabblad Controle ontbreken opgeslagen formule-uitkomsten (2 in totaal, eerste cel B3).'
    assert history['bronstatus']['toelichting'] == notice
    prefix = f"/download/{done['upload_id']}"
    with client.get(f'{prefix}/html') as response:
        assert response.status_code == 200
        html = response.text
    with client.get(f'{prefix}/docx') as response:
        assert response.status_code == 200
        docx = '\n'.join(p.text for p in Document(io.BytesIO(response.data)).paragraphs)
    with client.get(f'{prefix}/pdf') as response:
        assert response.status_code == 200
        with pdfplumber.open(io.BytesIO(response.data)) as file:
            pdf = '\n'.join(page.extract_text() or '' for page in file.pages)
    for output in (done['report_html'], html, docx, pdf):
        normalized = ' '.join(output.split())
        assert 'controle.xlsx — deels gelezen' in normalized
        assert notice in normalized
        assert 'Geanalyseerde bronnen zonder gemelde leesbeperking: 0' in normalized


def test_partial_scope_is_visible_to_model_without_changing_historical_coverage(client, monkeypatch):
    def scope_workbook(missing):
        source = io.BytesIO()
        workbook = Workbook()
        workbook.active.title = 'Opdracht'
        workbook.active['A1'] = 'Controle van dossiers'
        if missing:
            workbook.active['A2'] = '=8+9'
        workbook.save(source)
        source.seek(0)
        return source

    requests = stream_client(monkeypatch, json.dumps(draft('bron.docx')))
    for missing in (False, True):
        events = analyze(client, [(make_docx('Historische dossiers.'), 'bron.docx')],
                         engagement_letter=(scope_workbook(missing), 'scope.xlsx'))
        assert events[-1]['type'] == 'done'
        report = events[-1]['report']
        assert report['metadata']['opdrachtbrief_gebruikt'] is True
        assert report['metadata']['bestanden_geanalyseerd'] == 1
        assert report['metadata']['bestanden_deels_gelezen'] == 0
        scope_status = report['bronstatus'][1]
        assert scope_status['status'] == ('deels gelezen' if missing else 'gelezen')

    assert len(requests) == 2
    clean, partial = [request['messages'][0]['content'] for request in requests]
    clean_scope, partial_scope = [json.loads(blocks[0]['text'].split('\n', 1)[1])
                                 for blocks in (clean, partial)]
    assert partial_scope['opdrachtbrief'] == clean_scope['opdrachtbrief']
    assert '=8+9' not in partial_scope['opdrachtbrief']
    assert 'opdrachtbrief_bronstatus' not in clean_scope
    assert partial_scope['opdrachtbrief_bronstatus'] == {
        'status': 'deels gelezen', 'toelichting': scope_status['toelichting'],
    }
    assert 'eerste cel A2' in scope_status['toelichting']
    assert clean[1:] == partial[1:]


def test_xlsx_only_missing_formulas_has_no_readable_evidence(client, monkeypatch):
    file = io.BytesIO()
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Berekend'
    sheet['C4'] = '=2+2'
    workbook.save(file)
    file.seek(0)
    never = Mock(side_effect=AssertionError('A formula without a stored result is not source evidence.'))
    monkeypatch.setattr(web, 'AuditAgent', never)
    events = analyze(client, [(file, 'berekend.xlsx')])
    assert events[-1]['type'] == 'error'
    assert events[-1]['bronstatus'][0] == {
        'bestand': 'berekend.xlsx', 'status': 'niet gelezen',
        'toelichting': 'Op tabblad Berekend ontbreken opgeslagen formule-uitkomsten (1 in totaal, eerste cel C4).',
    }
    never.assert_not_called()
    assert not web.UPLOAD_FOLDER.exists()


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
