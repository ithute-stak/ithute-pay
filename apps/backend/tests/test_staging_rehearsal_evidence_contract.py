"""Verify staging rehearsal claims are tied to exactly the Docker image tested."""
from pathlib import Path
import yaml

WORKFLOW = Path(__file__).resolve().parents[3] / ".github" / "workflows" / "build-vps-image.yml"


def _steps():
    doc = yaml.safe_load(WORKFLOW.read_text())
    return doc["jobs"]["build"]["steps"]


def test_evidence_is_written_only_after_successful_real_container_rehearsal():
    steps = _steps()
    smoke = next(i for i, step in enumerate(steps) if step.get("name", "").startswith("Boot PR image"))
    evidence = next(i for i, step in enumerate(steps) if step.get("name") == "Record offline PR rehearsal evidence")
    validate = next(i for i, step in enumerate(steps) if step.get("name") == "Independently validate saved PR rehearsal evidence")
    upload = next(i for i, step in enumerate(steps) if step.get("name") == "Upload offline staging rehearsal evidence")
    assert smoke < evidence < validate < upload
    for i in (smoke, evidence, validate, upload):
        assert steps[i]["if"] == "github.event_name == 'pull_request'"
    assert "continue-on-error" not in steps[evidence]
    assert steps[upload]["with"]["if-no-files-found"] == "error"


def test_image_tag_must_match_exact_checkout_not_only_pr_head():
    record = next(step for step in _steps() if step.get("name") == "Record offline PR rehearsal evidence")
    script = record["run"]
    assert 'checkout = subprocess.check_output(["git", "rev-parse", "HEAD"]' in script
    assert 'image_tag == "sha-" + checkout' in script
    assert '"tested_checkout_sha": checkout' in script
    assert '"pr_head_sha": os.environ["PR_HEAD_SHA"]' in script
    assert '"checkout_kind": "github_actions_pull_request_checkout"' in script
    assert '"image_tag_matches_tested_checkout": True' in script
    assert '"registry_image_published": False' in script
    assert '"external_sandbox_certified": False' in script
    assert '"operator_staging_deployment": False' in script
    assert '"local_image_id": image_id' in script


def test_running_container_image_id_matches_built_candidate_before_smoke():
    steps = _steps()
    rehearsal = next(step for step in steps if step.get("name", "").startswith("Boot PR image"))
    script = rehearsal["run"]
    assert 'docker compose -f deploy/staging/compose.yaml ps -q app' in script
    assert 'docker image inspect "$STAGING_IMAGE"' in script
    assert 'docker container inspect "$APP_CONTAINER"' in script
    assert 'test "$RUNNING_IMAGE_ID" = "$EXPECTED_IMAGE_ID"' in script
    assert script.index('test "$RUNNING_IMAGE_ID" = "$EXPECTED_IMAGE_ID"') < script.index(
        "staging_postdeploy_smoke.py"
    )


def test_independent_validation_cannot_be_skipped_before_artifact_upload():
    steps = _steps()
    validation = next(s for s in steps if s.get("name") == "Independently validate saved PR rehearsal evidence")
    assert "validate_staging_rehearsal_evidence.py" in validation["run"]
    assert "--tested-checkout-sha" in validation["run"]
    assert "--pr-head-sha" in validation["run"]
    assert "--run-id" in validation["run"]
    assert validation["if"] == "github.event_name == 'pull_request'"
    assert "continue-on-error" not in validation


def test_runtime_checks_require_disabled_iveri_sandbox_switches():
    rehearsal = next(s for s in _steps() if s.get("name", "").startswith("Boot PR image"))
    script = rehearsal["run"]
    checks = script.split("required_false = (", 1)[1].split("for name in required_false:", 1)[0]
    for key in (
        "IVERI_SANDBOX_READONLY_ENABLED",
        "IVERI_SANDBOX_TOKENIZATION_ENABLED",
        "IVERI_SANDBOX_DEBIT_TEST_ENABLED",
    ):
        # Challenge Compose with a true value, then require false inside the actual container.
        assert f"'{key}=true'" in script
        assert f'"{key}"' in checks
    assert 'os.environ.get(name, "").lower() in {"false", "0", "off", "no"}' in script
    assert script.index("for name in required_false:") < script.index("staging_postdeploy_smoke.py")
