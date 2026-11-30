import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "apex-doctor.py"
SPEC = importlib.util.spec_from_file_location("apex_doctor", SCRIPT)
DOCTOR = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(DOCTOR)

def test_doctor_checks_expected_application_files():
    expected = ["app.py", "requirements.txt", "routes/apex_routes.py",
                "static/apex-dashboard.html", "static/apex-dashboard.js",
                "static/apex-dashboard.css", "START-ODYSSEUS-APEX.bat",
                "launch-windows.ps1"]
    assert all((DOCTOR.ROOT / item).is_file() for item in expected)

def test_port_check_returns_boolean():
    result = DOCTOR.port_available("127.0.0.1", 0)
    assert result is True

def test_ollama_rejects_non_loopback_endpoint(monkeypatch):
    monkeypatch.setenv("APEX_OLLAMA_URL", "https://example.com")
    result = DOCTOR.ollama_status()
    assert result["status"] == "blocked"

def test_doctor_is_read_only_and_does_not_download_models():
    source = SCRIPT.read_text(encoding="utf-8")
    assert "model_downloads_performed" in source
    assert "/api/tags" in source
    assert "/api/pull" not in source

def test_doctor_reports_real_application_import_failure_without_hiding_it(monkeypatch, capsys):
    import sys
    monkeypatch.setattr(DOCTOR.importlib, "import_module", lambda name: (_ for _ in ()).throw(ModuleNotFoundError("bcrypt")))
    monkeypatch.setattr(sys, "argv", [str(SCRIPT)])
    assert DOCTOR.main() == 1
    import json
    report = json.loads(capsys.readouterr().out)
    assert report["application_import"]["status"] == "failed"
    assert "bcrypt" in report["application_import"]["error"]

def test_windows_launcher_runs_startup_check_before_setup():
    root = SCRIPT.parents[1]
    launcher = (root / "launch-windows.ps1").read_text(encoding="utf-8")
    assert launcher.index("scripts\\apex-doctor.py") < launcher.index("setup.py")
    assert "--host $BindHost --port $Port" in launcher


def test_startup_check_requires_core_apex_routes():
    check = (SCRIPT.parents[1] / "scripts" / "apex-startup-check.py").read_text(encoding="utf-8")
    assert '"/api/apex/health"' in check
    assert '"/api/apex/missions"' in check
    assert '"/api/apex/intelligence/status"' in check


def test_doctor_requires_dashboard_and_engine_routes():
    assert "/api/apex/dashboard" in DOCTOR.REQUIRED_APEX_PATHS
    assert "/api/apex/missions/{mission_id}/changes/generate" in DOCTOR.REQUIRED_APEX_PATHS
    assert "/api/apex/missions/{mission_id}/verification/recommendations" in DOCTOR.REQUIRED_APEX_PATHS


def test_pip_consistency_reports_dependency_conflicts(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(DOCTOR.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=1, stdout="", stderr="package conflict detected"))
    result = DOCTOR.pip_consistency()
    assert result["status"] == "failed"
    assert "package conflict" in result["detail"]


def test_doctor_can_save_a_json_report_without_app_import(monkeypatch, tmp_path, capsys):
    import json
    import sys
    report_path = tmp_path / "apex-diagnostic.json"
    monkeypatch.setattr(DOCTOR, "port_available", lambda host, port: True)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--skip-app-import", "--skip-pip-check",
                                       "--json-out", str(report_path)])
    DOCTOR.main()
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["read_only"] is True
    assert report["model_downloads_performed"] is False
    assert report["pip_dependency_consistency"]["status"] == "skipped"


def test_windows_launcher_runs_comprehensive_doctor_before_setup():
    root = SCRIPT.parents[1]
    launcher = (root / "launch-windows.ps1").read_text(encoding="utf-8")
    assert launcher.index("scripts\\apex-doctor.py") < launcher.index("setup.py")
    assert "--host $BindHost --port $Port" in launcher


def test_release_verifier_is_read_only_and_never_installs_or_downloads():
    script = SCRIPT.parents[1] / "scripts" / "apex-release-check.py"
    source = script.read_text(encoding="utf-8")
    assert '"packages_installed": False' in source
    assert '"models_downloaded": False' in source
    assert '"--skip-doctor"' in source
    assert "pip install" not in source
    assert "/api/pull" not in source


def test_release_verifier_has_windows_entrypoint_and_status_document():
    root = SCRIPT.parents[1]
    assert (root / "VERIFY-ODYSSEUS-APEX.bat").is_file()
    status = (root / "RELEASE-CANDIDATE-STATUS.md").read_text(encoding="utf-8")
    assert "not a production-certified final release" in status
    assert "real local inference" in status


def test_release_verifier_reports_missing_node_as_skipped_not_passed(monkeypatch):
    import importlib.util
    script = SCRIPT.parents[1] / "scripts" / "apex-release-check.py"
    spec = importlib.util.spec_from_file_location("apex_release_check_test", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.shutil, "which", lambda name: None)
    monkeypatch.setattr(module, "run_step", lambda name, command, timeout=180: {
        "name": name, "status": "passed", "return_code": 0, "output": "ok"})
    report = module.build_report(include_doctor=False)
    js = next(step for step in report["steps"] if step["name"] == "JavaScript syntax")
    assert js["status"] == "skipped"
    assert report["checks_without_failures"] is True
    assert report["skipped_count"] == 1
    assert report["verification_complete"] is False
    assert report["release_candidate_checks_passed"] is False


def test_release_verifier_marks_blocked_checks_as_not_passed(monkeypatch):
    import importlib.util
    script = SCRIPT.parents[1] / "scripts" / "apex-release-check.py"
    spec = importlib.util.spec_from_file_location("apex_release_check_blocked_test", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.shutil, "which", lambda name: None)
    monkeypatch.setattr(module, "run_step", lambda name, command, timeout=180: {
        "name": name, "status": "failed", "return_code": 1, "output": "failure"})
    report = module.build_report(include_doctor=False)
    assert report["release_candidate_checks_passed"] is False
    assert report["failed_or_blocked"] == 2


def test_mcp_requirement_is_pinned_to_the_compatible_v1_api():
    requirements = (SCRIPT.parents[1] / "requirements.txt").read_text(encoding="utf-8")
    assert "mcp>=1.28,<2" in requirements


def test_ollama_rejects_loopback_lookalike_and_credential_urls(monkeypatch):
    for endpoint in ("http://127.0.0.1.attacker.example:11434", "http://user:pass@127.0.0.1:11434"):
        monkeypatch.setenv("APEX_OLLAMA_URL", endpoint)
        assert DOCTOR.ollama_status()["status"] == "blocked"

def test_doctor_isolates_app_import_data_and_restores_environment(monkeypatch, tmp_path, capsys):
    import json
    import os
    import sys
    from types import SimpleNamespace

    observed = {}
    def fake_import(name):
        observed["name"] = name
        observed["data_dir"] = os.environ.get("ODYSSEUS_DATA_DIR")
        assert Path(observed["data_dir"]).is_dir()
        return SimpleNamespace(app=SimpleNamespace(
            routes=[SimpleNamespace(path=route) for route in DOCTOR.REQUIRED_APEX_PATHS]))

    old_data_dir = os.environ.get("ODYSSEUS_DATA_DIR")
    monkeypatch.setattr(DOCTOR.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(DOCTOR.importlib, "import_module", fake_import)
    monkeypatch.setattr(DOCTOR, "port_available", lambda host, port: True)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--skip-pip-check"])
    assert DOCTOR.main() == 0
    report = json.loads(capsys.readouterr().out)
    assert report["application_import"]["status"] == "passed"
    assert report["application_import"]["isolated_data_directory"] is True
    assert observed["name"] == "app"
    assert not Path(observed["data_dir"]).exists()
    assert os.environ.get("ODYSSEUS_DATA_DIR") == old_data_dir
