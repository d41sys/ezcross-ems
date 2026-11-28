"""Compliance services for EU AI Act reporting and audit trails."""

from app.services.compliance.compliance_report import (
    ComplianceReportGenerator,
    get_compliance_report_generator,
)

__all__ = [
    "ComplianceReportGenerator",
    "get_compliance_report_generator",
]
