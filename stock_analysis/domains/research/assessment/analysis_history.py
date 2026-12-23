"""Read saved NAS analyses and report metadata without a model provider."""
from stock_analysis.domains.research.assessment.analysis_repository import AnalysisRepository
from stock_analysis.domains.research.reports.company_report_service import CompanyReportService
from stock_analysis.domains.stocks.source_parsers import normalize_code


class AnalysisHistory:
    def __init__(self, db, *, output_version, include_company_reports):
        self.db = db
        self.repository = AnalysisRepository(db, output_version=output_version)
        self.include_company_reports = include_company_reports

    @staticmethod
    def status():
        return {"read_only": True, "connected": False, "plan_authorized": False, "model": None}

    def overview(self, code):
        code = normalize_code(code)
        data = self.repository.latest(code)
        data.update(read_only=True, active=None, changed=False, change_types=[], quality=None, data_error=None)
        if self.include_company_reports:
            data["company_reports"] = CompanyReportService(self.db).cached_documents(code)
        return data
