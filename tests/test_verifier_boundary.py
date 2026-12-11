from pathlib import Path

from macos_agent_workbench.native_verifier import verify_gimp, verify_numbers
from macos_agent_workbench.tasks import numbers_instance


def test_corrupt_files_fail_before_native_launch(tmp_path):
    workbook = tmp_path / "corrupt.numbers"
    workbook.write_bytes(b"deliberately corrupt native workbook")
    project = tmp_path / "corrupt.xcf"
    project.write_bytes(b"deliberately corrupt native project")
    assert verify_numbers(workbook, numbers_instance("ar-01"), Path("unused"), tmp_path / "n") == {"error": "corrupt_workbook"}
    assert verify_gimp(project, Path("missing.png"), Path("unused"), Path("unused"), tmp_path / "g") == {"error": "corrupt_project"}
