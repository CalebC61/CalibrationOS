"""Assist cannot mark a job complete by flipping its status.

Completion goes through the same /jobs/{id}/complete path as the dispatch board,
which prices the job, files the invoice, and charges.

    cd backend && pytest tests/test_assist_completion.py -v
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "ci")

import pytest  # noqa: E402
from pydantic import ValidationError  # noqa: E402

import server  # noqa: E402
from assist.tools import TOOL_REGISTRY  # noqa: E402


def test_status_updates_cannot_complete_a_job():
    status = TOOL_REGISTRY["update_job_status"]
    assert status.path_template == "/jobs/{job_id}/status"
    assert "complete" not in status.parameters["properties"]["status"]["enum"]
    with pytest.raises(ValidationError):
        server.JobStatusUpdate(status="complete")
    assert server.JobStatusUpdate(status="cancelled").status == "cancelled"


def test_complete_job_tool_uses_the_normal_completion_path():
    tool = TOOL_REGISTRY["complete_job"]
    assert tool.tier == "risky"
    assert tool.method == "POST"
    assert tool.path_template == "/jobs/{job_id}/complete"
    assert tool.body_params == ["result", "notes", "calibration_type", "pop"]
    required = tool.parameters["required"]
    assert "result" in required
    assert "calibration_type" in required
    assert "pop" in required
    summary = tool.summary({
        "job_id": "job-1", "result": "fail", "calibration_type": "static", "pop": "none",
    })
    assert "fail" in summary
    assert "static" in summary
    assert "none" in summary
