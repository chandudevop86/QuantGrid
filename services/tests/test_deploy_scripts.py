from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "deploy" / "scripts"


REQUIRED_SCRIPTS = {
    "common.sh",
    "backend.sh",
    "frontend.sh",
    "database.sh",
    "postgres.sh",
    "redis.sh",
    "nginx.sh",
    "scheduler.sh",
    "deploy.sh",
    "restart.sh",
    "logs.sh",
    "production_frontend.sh",
    "validate-compose.sh",
    "database-backup.sh",
}


def _text(name: str) -> str:
    return (SCRIPTS / name).read_text(encoding="utf-8")


def test_devops_automation_scripts_exist_and_use_safe_shell_mode():
    existing = {path.name for path in SCRIPTS.glob("*.sh")}

    assert REQUIRED_SCRIPTS <= existing
    for name in REQUIRED_SCRIPTS:
        text = _text(name)
        assert text.startswith("#!/usr/bin/env bash")
        assert "set -euo pipefail" in text


def test_service_scripts_source_common_helpers():
    for name in REQUIRED_SCRIPTS - {"common.sh"}:
        text = _text(name)
        assert 'source "${SCRIPT_DIR}/common.sh"' in text


def test_deploy_and_restart_validate_database_before_backend_restart():
    deploy = _text("deploy.sh")
    restart = _text("restart.sh")

    assert deploy.index("check_database") < deploy.index('bash "${SCRIPT_DIR}/backend.sh" restart')
    assert restart.index("check_database") < restart.index('bash "${SCRIPT_DIR}/backend.sh" restart')


def test_database_script_exposes_expected_check_command_without_duplicate_schema_logic():
    database = _text("database.sh")

    assert "check|init|migrate)" in database
    assert "Usage: $0 {check|init|migrate}" in database
    assert "check_database" in database
    assert "Backend.tools.check_database" not in database
    assert "CREATE TABLE" not in database
    assert "Use postgres.sh for database service start/status operations." in database


def test_database_backup_requires_explicit_restore_authorization():
    script = _text("database-backup.sh")
    assert 'scripts/postgres_archive.py" backup' in script
    assert "pg_restore --list" in script
    assert "sha256sum" in script
    assert 'ALLOW_DATABASE_RESTORE:-}" == "YES"' in script
    assert "RESTORE_DATABASE_URL is required" in script
    assert 'scripts/postgres_archive.py" restore' in script


def test_health_check_waits_and_prints_backend_diagnostics():
    common = _text("common.sh")

    assert "HEALTH_RETRIES" in common
    assert "Backend not ready yet" in common
    assert "Backend health check failed after" in common
    assert 'systemctl status "${SERVICE_NAME}"' in common
    assert 'journalctl -u "${SERVICE_NAME}"' in common


def test_compose_scripts_support_plugin_and_standalone_commands():
    common = _text("common.sh")
    redis = _text("redis.sh")
    postgres = _text("postgres.sh")

    assert "docker compose version" in common
    assert "command -v docker-compose" in common
    assert 'run docker compose "$@"' in common
    assert 'run docker-compose "$@"' in common
    assert "compose_run -f docker-compose.yml" in redis
    assert "compose_run -f docker-compose.yml" in postgres


def test_redis_compose_is_not_blocked_by_unrelated_postgres_interpolation():
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    postgres = _text("postgres.sh")

    assert "POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:-}" in compose
    assert '${POSTGRES_PASSWORD:?Set POSTGRES_PASSWORD' not in compose
    assert 'if [[ -z "${POSTGRES_PASSWORD:-}" ]]' in postgres
    assert "Set POSTGRES_PASSWORD before starting local Postgres." in postgres


def test_redis_script_avoids_legacy_compose_containerconfig_failure():
    redis = _text("redis.sh")

    assert "compose_v2_available" in redis
    assert "start_standalone_redis" in redis
    assert '--name "${REDIS_CONTAINER_NAME}"' in redis
    assert "--restart unless-stopped" in redis
    assert "-p 127.0.0.1:6379:6379" in redis
    assert "redis:7-alpine" in redis
    assert '--mount "source=${REDIS_VOLUME_NAME},target=/data"' in redis
    assert '--health-cmd "redis-cli ping || exit 1"' in redis
    assert "redis-server --appendonly yes --appendfsync everysec" in redis
    assert 'docker exec "${REDIS_CONTAINER_NAME}" redis-cli ping' in redis
    assert "--remove-orphans" not in redis


def test_redis_compose_services_are_persistent_and_health_checked():
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    app_compose = (ROOT / "docker-compose.app.yml").read_text(encoding="utf-8")

    for content, volume in ((compose, "redis_data:/data"), (app_compose, "app_redis_data:/data")):
        assert '["redis-server", "--appendonly", "yes", "--appendfsync", "everysec"]' in content
        assert volume in content
        assert '["CMD", "redis-cli", "ping"]' in content


def test_systemd_production_env_uses_host_redis_address():
    production_env = (ROOT / "services" / "trading-service" / ".env.production.example").read_text(encoding="utf-8")
    backend_unit = (ROOT / "deploy" / "systemd" / "quantgrid-backend.service").read_text(encoding="utf-8")
    worker_unit = (ROOT / "deploy" / "systemd" / "quantgrid-worker.service").read_text(encoding="utf-8")

    assert "REDIS_URL=redis://127.0.0.1:6379/0" in production_env
    assert "REDIS_URL=redis://redis:6379/0" not in production_env
    assert "EnvironmentFile=/root/QuantGrid/services/trading-service/.env" in backend_unit
    assert "EnvironmentFile=/root/QuantGrid/services/trading-service/.env" in worker_unit


def test_restart_installs_missing_systemd_units_before_restart():
    common = _text("common.sh")
    backend = _text("backend.sh")
    scheduler = _text("scheduler.sh")

    assert "ensure_systemd_service()" in common
    assert "systemctl list-unit-files" in common
    assert 'ensure_systemd_service "${SERVICE_NAME}" "${SERVICE_FILE}"' in backend
    assert 'ensure_systemd_service "${WORKER_SERVICE_NAME}" "${SERVICE_FILE}"' in scheduler
    assert backend.index('ensure_systemd_service "${SERVICE_NAME}" "${SERVICE_FILE}"') < backend.index('systemctl_run restart "${SERVICE_NAME}"')
    assert scheduler.index('ensure_systemd_service "${WORKER_SERVICE_NAME}" "${SERVICE_FILE}"') < scheduler.index('systemctl_run restart "${WORKER_SERVICE_NAME}"')


def test_dry_run_does_not_call_real_systemd_unit_lookup():
    common = _text("common.sh")

    assert 'if [[ "${DRY_RUN:-0}" == "1" ]]; then' in common
    assert common.index('if [[ "${DRY_RUN:-0}" == "1" ]]; then', common.index("systemd_unit_exists()")) < common.index("sudo systemctl list-unit-files")


def test_production_frontend_guard_blocks_vite_and_requires_static_bundle():
    deploy = _text("deploy.sh")
    restart = _text("restart.sh")
    guard = _text("production_frontend.sh")

    assert 'bash "${SCRIPT_DIR}/production_frontend.sh" stop-vite' in deploy
    assert 'bash "${SCRIPT_DIR}/production_frontend.sh" check' in deploy
    assert 'bash "${SCRIPT_DIR}/production_frontend.sh" check' in restart
    assert "/@vite/client" in guard
    assert "/src/main" in guard
    assert '"/assets/"' in guard
    assert "Production must use Nginx static assets, not Vite." in guard


def test_scripts_do_not_hardcode_secrets_or_live_trading_enablement():
    combined = "\n".join(_text(name) for name in REQUIRED_SCRIPTS)

    forbidden = [
        "BROKER_LIVE_ENABLED=true",
        "QUANTGRID_ENABLE_LIVE_TRADING=true",
        "access-token:",
        "password=",
        "secret=",
    ]
    for marker in forbidden:
        assert marker not in combined


def test_production_deploy_script_is_safe_and_supports_rollback():
    script = _text("deploy-production.sh")

    assert "set -Eeuo pipefail" in script
    assert 'APP_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"' in script
    assert "--skip-tests" in script
    assert "--skip-pull" in script
    assert "--dry-run" in script
    assert "--rollback" in script
    assert "git diff --name-only --diff-filter=U" in script
    assert 'git merge --ff-only "origin/${EXPECTED_BRANCH}"' in script
    assert "Backend.tools.check_database" not in script
    assert "check_database" in script
    assert 'systemctl_run restart "${SERVICE_NAME}" "${WORKER_SERVICE_NAME}"' in script
    assert 'health_check "${BASE_URL}/health"' in script
    assert 'curl -fsSI -H "Host: ${PRODUCTION_HOST:-quantgrid.info}" "http://127.0.0.1/"' in script
    assert "QUANTGRID_ENABLE_LIVE_TRADING=true" not in script
    assert "BROKER_LIVE_ENABLED=true" not in script
    assert "git reset --hard" not in script
    assert "git clean" not in script
    assert "rm -rf" not in script
def test_compose_validation_never_prints_interpolated_configuration():
    script = (ROOT / "deploy" / "scripts" / "validate-compose.sh").read_text(encoding="utf-8")
    assert "config --quiet" in script
    assert "config\n" not in script



def test_production_deploy_uses_services_test_paths():
    script = _text("deploy-production.sh")

    required = [
        "services/tests/test_auth_and_execution_access.py",
        "services/tests/test_live_execution_guard.py",
        "services/tests/test_broker_status.py",
        "services/tests/test_schema_migrations.py",
        "services/tests/test_deploy_scripts.py",
    ]
    for path in required:
        assert path in script
    assert '"${APP_DIR}/tests/' not in script



def test_production_deploy_sets_test_helper_pythonpath():
    script = _text("deploy-production.sh")

    assert 'PYTHONPATH="${APP_DIR}/services/tests:${TRADING_SERVICE_DIR}"' in script



def test_production_deploy_runs_critical_tests_from_trading_service():
    script = _text("deploy-production.sh")

    pushd = 'pushd "${TRADING_SERVICE_DIR}" >/dev/null'
    pytest_cmd = 'run env QUANTGRID_ENV_FILE=/dev/null PYTHONPATH="${APP_DIR}/services/tests:${TRADING_SERVICE_DIR}" "${PYTHON}" -m pytest -q'
    popd = 'popd >/dev/null'

    assert pushd in script
    assert pytest_cmd in script
    assert popd in script
    assert script.index(pushd) < script.index(pytest_cmd) < script.index(popd)



def test_production_deploy_disables_repo_root_pytest_pythonpath():
    script = _text("deploy-production.sh")

    assert "-o pythonpath=" in script



def test_production_deploy_isolates_release_tests_from_env_file():
    script = _text("deploy-production.sh")

    assert 'QUANTGRID_ENV_FILE=/dev/null' in script



def test_production_health_checks_mark_local_request_as_https_proxied():
    common = _text("common.sh")
    script = _text("deploy-production.sh")

    assert 'curl -fsS -H "X-Forwarded-Proto: https"' in common
    assert 'headers={"X-Forwarded-Proto": "https"}' in script


def test_production_deploy_distinguishes_tracked_changes_from_untracked_files():
    script = _text("deploy-production.sh")

    assert 'git status --porcelain --untracked-files=no' in script
    assert 'git ls-files --others --exclude-standard' in script
    assert "WARNING: tracked uncommitted changes are present." in script
    assert "Untracked files are present; tracked worktree is clean." in script
    assert '[[ "${dirty}" == "0" && "${untracked}" == "0" ]]' in script


def test_nginx_api_prefix_maps_unified_readiness_to_backend_route():
    nginx = (ROOT / "deploy" / "nginx" / "quantgrid.conf").read_text(encoding="utf-8")
    main = (ROOT / "services" / "trading-service" / "Backend" / "presentation" / "api" / "main.py").read_text(encoding="utf-8")

    assert "location /api/" in nginx
    assert "proxy_pass http://127.0.0.1:8000/;" in nginx
    assert '@app.get("/readiness/trading")' in main
    assert '@app.get("/api/readiness/trading")' in main


def test_production_watchdog_timer_activation_is_a_required_gate():
    script = _text("deploy-production.sh")
    enable = "systemctl_run enable --now quantgrid-host-watchdog.timer"
    active = "systemctl_run is-active quantgrid-host-watchdog.timer"
    assert script.index(enable) < script.index(active) < script.index('health_check "${BASE_URL}/health"')


def test_production_watchdog_release_validation_and_legacy_rollback():
    script = _text("deploy-production.sh")
    assert 'git cat-file -e "${rollback_commit}:${path}"' in script
    assert 'elif [[ "${watchdog_count}" != "0" || -z "${ROLLBACK_REF}" ]]' in script
    assert script.index("Deployment refused: incomplete watchdog files.") < script.index("Backing up PostgreSQL")
    assert "systemctl_run disable --now quantgrid-host-watchdog.timer" in script
    assert 'if [[ "${DRY_RUN}" != "1" && "${watchdog_available}" == "1" ]]; then' in script


def test_watchdog_deployment_shell_branches(tmp_path):
    """Execute the actual shell gates with isolated files and mocked systemctl."""
    import subprocess

    script = _text("deploy-production.sh")
    validation = script[script.index("watchdog_files=("):script.index('log "Backing up PostgreSQL')]
    activation = script[script.index('if [[ "${watchdog_available}" == "1" ]]; then\n  systemctl_run enable --now'):script.index('health_check "${BASE_URL}/health"')]
    paths = (
        "scripts/host_watchdog.py",
        "deploy/systemd/quantgrid-host-watchdog.service",
        "deploy/systemd/quantgrid-host-watchdog.timer",
    )
    def execute(rollback="", timer_status=0):
        return subprocess.run(
            ["bash", "-c", 'set -euo pipefail\nAPP_DIR="$1"\nROLLBACK_REF="$2"\nDRY_RUN=0\n'
             'systemctl_run() { echo "$*"; if [[ "$1" == is-active ]]; then return "${TIMER_STATUS}"; fi; }\n'
             + 'TIMER_STATUS="$3"\n' + validation + activation + 'echo completed\n',
             "test", str(tmp_path), rollback, str(timer_status)],
            capture_output=True, text=True, check=False,
        )

    missing = execute()
    assert missing.returncode != 0
    assert "incomplete watchdog files" in missing.stderr
    legacy = execute("legacy")
    assert legacy.returncode == 0
    assert "enable --now" not in legacy.stdout
    for path in paths:
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch()
    healthy = execute()
    assert healthy.returncode == 0
    assert "is-active quantgrid-host-watchdog.timer" in healthy.stdout
    inactive = execute(timer_status=3)
    assert inactive.returncode == 3
    assert "completed" not in inactive.stdout
    (tmp_path / paths[0]).unlink()
    partial = execute("legacy")
    assert partial.returncode != 0
    assert "incomplete watchdog files" in partial.stderr


def test_watchdog_dry_run_uses_rollback_git_tree(tmp_path):
    import subprocess

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Regression Test")
    git("commit", "--allow-empty", "-m", "legacy")
    legacy = git("rev-parse", "HEAD")
    paths = (
        "scripts/host_watchdog.py",
        "deploy/systemd/quantgrid-host-watchdog.service",
        "deploy/systemd/quantgrid-host-watchdog.timer",
    )
    for index, path in enumerate(paths):
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("fixture\n")
        git("add", path)
        if index == 0:
            git("commit", "-m", "partial")
            partial = git("rev-parse", "HEAD")
    git("commit", "-m", "complete")
    complete = git("rev-parse", "HEAD")
    script = _text("deploy-production.sh")
    validation = script[script.index("watchdog_files=("):script.index('log "Backing up PostgreSQL')]
    for ref, expected in ((legacy, "0"), (partial, None), (complete, "1")):
        result = subprocess.run(
            ["bash", "-c", 'set -euo pipefail\nDRY_RUN=1\nROLLBACK_REF="$1"\nrollback_commit="$1"\nAPP_DIR="$PWD"\n'
             + validation + 'echo "$watchdog_available"\n', "test", ref],
            cwd=tmp_path, capture_output=True, text=True, check=False,
        )
        if expected is None:
            assert result.returncode != 0
            assert "incomplete watchdog files" in result.stderr
        else:
            assert result.returncode == 0, result.stderr
            assert result.stdout.strip() == expected
        assert git("rev-parse", "HEAD") == complete
        assert git("status", "--porcelain") == ""
