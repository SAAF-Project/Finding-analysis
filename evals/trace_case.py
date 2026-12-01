"""Prepare one synthetic case offline, with an explicitly selected trace mode."""
import argparse
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
CASES = ('normal', 'injection', 'empty')


def prepare_case(case: str, directory: Path) -> list[dict]:
    import docx
    from parsers.file_processor import FileProcessor

    paths = []
    for source in sorted((ROOT / 'fixtures' / f'case-{case}').glob('*.md')):
        document = docx.Document()
        for line in source.read_text(encoding='utf-8').splitlines():
            document.add_paragraph(line)
        target = directory / f'{source.stem}.docx'
        document.save(target)
        paths.append(str(target))
    if not paths:
        raise ValueError(f'Geen synthetische bronnen voor {case}.')
    return FileProcessor().process_files(paths)


def trace_case(extracted: list[dict]) -> None:
    missing = [key for key in ('ORQ_API_KEY', 'ANTHROPIC_API_KEY') if not os.environ.get(key)]
    if missing:
        raise SystemExit(f'Ontbrekende variabelen voor trace: {", ".join(missing)}')

    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(resource=Resource.create({'service.name': 'finding-analysis'}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(
        endpoint='https://my.orq.ai/v2/otel/v1/traces',
        headers={'Authorization': f'Bearer {os.environ["ORQ_API_KEY"]}'},
    )))
    trace.set_tracer_provider(provider)
    os.environ.setdefault('ANTHROPIC_OPEN_TELEMETRY_TRACES_CONTENT_MODE', 'content')

    from agent.audit_agent import AuditAgent

    try:
        tracer = trace.get_tracer('finding-analysis')
        with tracer.start_as_current_span('analyze_findings') as span:
            span.set_attribute('gen_ai.agent.name', 'finding-analysis')
            agent = AuditAgent(os.environ['ANTHROPIC_API_KEY'], trace=True)
            for event in agent.analyze_stream(extracted, lookback_years=5):
                if event['type'] == 'error':
                    raise SystemExit(event['message'])
            print(f'Trace ID: {span.get_span_context().trace_id:032x}')
    finally:
        provider.shutdown()


def main() -> None:
    parser = argparse.ArgumentParser(description='Prepare one synthetic finding-analysis case.')
    parser.add_argument('--case', choices=CASES, default='normal')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true', help='Print the user message offline (default).')
    mode.add_argument('--live-trace', action='store_true', help='Send the synthetic case to Anthropic and ORQ.')
    args = parser.parse_args()

    if __package__ in ('', None):
        sys.path.insert(0, str(ROOT))
    from agent.audit_agent import AuditAgent

    with TemporaryDirectory() as directory:
        extracted = prepare_case(args.case, Path(directory))
        if args.live_trace:
            trace_case(extracted)
            return
        print(f'=== CASE: {args.case} ===')
        print(json.dumps(AuditAgent._build_content(extracted, lookback_years=5), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
