"""Archive and pace explicitly requested NAS Checklist reports under cninfo."""
from contextlib import contextmanager
from functools import partial
from types import SimpleNamespace
from uuid import uuid4

from stock_analysis.collection.collection import RequestCollector, begin_batch, finish_batch, parsed_source
from stock_analysis.infrastructure.network import create_data_session


MAX_PDF_BYTES = 100 * 1024 * 1024


class NasReportSource:
    def __init__(self, db, collector, batch):
        self.db = db
        self.collector = collector
        self.batch = batch

    def get(self, url, *, headers, timeout):
        return self._json('GET', url, 'stockList', headers=headers)

    def post(self, url, *, data, headers, timeout):
        return self._json('POST', url, 'announcements', headers=headers, data=data)

    def _json(self, method, url, key, **kwargs):
        def healthy(response):
            payload = response.json()
            return (response.status_code == 200 and isinstance(payload, dict) and key in payload
                    and (isinstance(payload[key], list) or (key == 'announcements' and payload[key] is None)))

        response, source_id = self.collector.request(
            self.batch, 'cninfo', 'company.report_discovery', method, url, healthy_response=healthy, **kwargs)
        try:
            if not healthy(response):
                raise ValueError('巨潮财报目录响应无效')
        except ValueError as exc:
            parsed_source(self.db, source_id, error=exc)
            raise ValueError('巨潮财报目录响应无效') from exc
        parsed_source(self.db, source_id, fields=[key])
        return response

    @contextmanager
    def pdf(self, url, period):
        def healthy(response):
            return response.status_code == 200 and response.content.startswith(b'%PDF')

        response, source_id = self.collector.get(
            self.batch, 'cninfo', 'company.report_pdf', url, expect='pdf', healthy_response=healthy)
        try:
            if not healthy(response):
                raise ValueError('巨潮财报响应不是有效 PDF')
            yield response.content
        except Exception as exc:
            parsed_source(self.db, source_id, error=exc)
            raise
        parsed_source(self.db, source_id, fields=['pdf', 'company', period])


@contextmanager
def tracked_source(db, code, refresh, parser_version):
    with create_data_session() as session:
        def read_bounded(response, **kwargs):
            parts = bytearray()
            for chunk in response.iter_content(65536):
                parts.extend(chunk)
                if len(parts) > MAX_PDF_BYTES:
                    response.close()
                    raise ValueError('财报响应超过100MiB')
            response._content = bytes(parts)
            return response

        # The collector receives a normal, materialized response for archive and cooldown checks.
        options = dict(allow_redirects=False, stream=True, hooks={'response': [read_bounded]})
        transport = SimpleNamespace(get=partial(session.get, **options), post=partial(session.post, **options))
        collector = RequestCollector(db, session=transport)
        batch = begin_batch(db, 'checklist-reports-' + uuid4().hex, 'company.checklist_reports', 'cninfo',
                            scope={'code': code, 'refresh': refresh}, domain='company_reports',
                            parser_version=parser_version)
        try:
            yield NasReportSource(db, collector, batch)
        except Exception as exc:
            finish_batch(db, batch, 'failed', error=exc)
            raise
        finish_batch(db, batch, 'complete')
