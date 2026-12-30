"""The QA report, built from a stored run and nothing else."""

from qatestpilot.report.document import Report, build_report
from qatestpilot.report.markdown import render_markdown

__all__ = ["Report", "build_report", "render_markdown"]
