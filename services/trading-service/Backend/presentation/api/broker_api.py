from __future__ import annotations

import os
import fcntl
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field

from Backend.core.config import get_settings, reload_settings
from Backend.core.database import SessionLocal, get_db
from Backend.application.broker_reconciliation import reconcile_broker_state, reconciliation_status
from Backend.application.broker_circuit_breaker import broker_circuit_status, reset_broker_circuit
from Backend.application.job_queue import enqueue_job
from Backend.application.job_store import count_jobs
from Backend.application.kill_switch import kill_switch_status
from Backend.application.redis_service import redis_service
from Backend.application.market_data_readiness import stored_market_data_readiness
from Backend.application.market_data_store import market_data_summary
from Backend.domain.security.audit import write_audit_log
from Backend.domain.security.models import User
from Backend.infrastructure.broker.broker_client import broker_capabilities, broker_client_for_mode
from Backend.infrastructure.broker.dhan_status import (
    DHAN_CREDENTIAL_LOCK, cached_dhan_profile, check_dhan_profile, validate_dhan_credentials,
)
from Backend.presentation.api.roles import current_user, require_roles
from Backend.presentation.api.upstream_errors import upstream_service_error
from sqlalchemy import text
from sqlalchemy.orm import Session
from Backend.config.constants import Provider
from Backend.core.schema_migrations import (
    BASELINE_VERSION,
    BROKER_SUBMISSION_INTENTS_VERSION,
    COMPATIBILITY_VERSION,
    INSTITUTIONAL_METRICS_VERSION,
    MIGRATION_TABLE,
    NOTIFICATION_DEDUPLICATION_VERSION,
    NOTIFICATION_DELIVERY_LEASES_VERSION,
    PAPER_TRADE_COST_EVIDENCE_VERSION,
    PAPER_TRADE_IDEMPOTENCY_VERSION,
    POSITION_EXECUTION_MODE_VERSION,
    PROTECTION_ALERT_EPISODES_VERSION,
    SUBSCRIPTION_ENTITLEMENTS_VERSION,
)

router = APIRouter(tags=["broker"])


class DhanLoginRequest(BaseModel):
    client_id: str = Field(min_length=1)
    access_token: str = Field(min_length=1)
    persist: bool = True


def _execution_mode(x_quantgrid_mode: str = Header(default="paper", alias="X-QuantGrid-Mode")) -> str:
    mode = x_quantgrid_mode.strip().lower()
    if mode not in {"paper", "live"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid execution mode.")
    return mode


def _truthy(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes"}


def _float_env(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def _live_readiness(settings) -> dict[str, object]:
    circuit = broker_circuit_status()
    app_managed_stops = _truthy(os.getenv("QUANTGRID_ALLOW_APP_MANAGED_STOPS"))
    exit_monitor_enabled = _truthy(os.getenv("QUANTGRID_EXIT_MONITOR_ENABLED"))
    exit_monitor_mode = str(os.getenv("QUANTGRID_EXIT_MONITOR_MODE") or "paper").strip().lower()
    exit_monitor_interval = _float_env("QUANTGRID_EXIT_MONITOR_INTERVAL_SECONDS", 0.0)
    exit_monitor_live_ready = bool(exit_monitor_enabled and exit_monitor_mode == "live" and 1 <= exit_monitor_interval <= 10)
    stop_protection_ready = bool((not app_managed_stops) or exit_monitor_live_ready)
    return {
        "app_managed_stops_allowed": app_managed_stops,
        "exit_monitor_enabled": exit_monitor_enabled,
        "exit_monitor_mode": exit_monitor_mode,
        "exit_monitor_interval_seconds": exit_monitor_interval,
        "exit_monitor_live_ready": exit_monitor_live_ready,
        "stop_protection_ready": stop_protection_ready,
        "broker_circuit_breaker_active": bool(circuit.get("active")),
        "live_ready": bool(
            settings.live_trading_enabled
            and getattr(settings, "live_money_approved", False)
            and settings.broker_live_enabled
            and settings.broker_configured
            and settings.risk_configured
            and settings.audit_logging_enabled
            and stop_protection_ready
            and not circuit.get("active")
        ),
    }


def _worker_readiness() -> dict[str, object]:
    max_age_seconds = max(5.0, _float_env("QUANTGRID_WORKER_HEARTBEAT_MAX_AGE_SECONDS", 15.0))
    heartbeat = redis_service.read_worker_heartbeat()
    if not heartbeat:
        return {
            "healthy": False,
            "fresh": False,
            "age_seconds": None,
            "max_age_seconds": max_age_seconds,
            "worker_id": None,
            "status": None,
            "last_seen": None,
            "reason": "worker heartbeat missing",
        }

    last_seen_raw = heartbeat.get("last_seen")
    try:
        last_seen = datetime.fromisoformat(str(last_seen_raw).replace("Z", "+00:00"))
        if last_seen.tzinfo is None:
            last_seen = last_seen.replace(tzinfo=timezone.utc)
        age_seconds = (datetime.now(timezone.utc) - last_seen.astimezone(timezone.utc)).total_seconds()
    except (TypeError, ValueError):
        age_seconds = None

    status = str(heartbeat.get("status") or "").upper()
    fresh = bool(age_seconds is not None and 0 <= age_seconds <= max_age_seconds and status == "RUNNING")
    return {
        "healthy": fresh,
        "fresh": fresh,
        "age_seconds": round(age_seconds, 3) if age_seconds is not None else None,
        "max_age_seconds": max_age_seconds,
        "worker_id": heartbeat.get("worker_id"),
        "status": status or None,
        "last_seen": last_seen_raw,
        "reason": "ok" if fresh else "worker heartbeat stale or invalid",
    }


def _operational_readiness() -> dict[str, object]:
    required_versions = {
        BASELINE_VERSION,
        COMPATIBILITY_VERSION,
        SUBSCRIPTION_ENTITLEMENTS_VERSION,
        INSTITUTIONAL_METRICS_VERSION,
        PAPER_TRADE_COST_EVIDENCE_VERSION,
        PAPER_TRADE_IDEMPOTENCY_VERSION,
        BROKER_SUBMISSION_INTENTS_VERSION,
        POSITION_EXECUTION_MODE_VERSION,
        NOTIFICATION_DELIVERY_LEASES_VERSION,
        NOTIFICATION_DEDUPLICATION_VERSION,
        PROTECTION_ALERT_EPISODES_VERSION,
    }
    database_healthy = False
    schema_current = False
    applied_versions: set[str] = set()
    notification_failed = None
    notification_due = None
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
            database_healthy = True
            applied_versions = {
                str(row[0])
                for row in db.execute(text(f"SELECT version FROM {MIGRATION_TABLE}"))
            }
            schema_current = required_versions.issubset(applied_versions)
            notification_failed = int(db.execute(text(
                "SELECT COUNT(*) FROM notifications WHERE status = 'FAILED'"
            )).scalar() or 0)
            notification_due = int(db.execute(text(
                "SELECT COUNT(*) FROM notifications "
                "WHERE status = 'PENDING' OR "
                "(status = 'RETRY' AND next_retry_at <= CURRENT_TIMESTAMP) OR "
                "(status = 'PROCESSING' AND lease_expires_at <= CURRENT_TIMESTAMP)"
            )).scalar() or 0)
    except Exception:
        database_healthy = False
        schema_current = False

    redis = redis_service.status()
    kill_switch = kill_switch_status()
    try:
        queued_jobs = count_jobs("queued")
    except Exception:
        queued_jobs = None
    max_queued_jobs = max(1, int(_float_env("QUANTGRID_READINESS_MAX_QUEUED_JOBS", 100)))
    queue_healthy = queued_jobs is not None and queued_jobs <= max_queued_jobs

    return {
        "database": {"healthy": database_healthy},
        "redis": {
            "healthy": bool(redis.get("healthy")),
            "mode": redis.get("mode"),
            "url_configured": bool(redis.get("url_configured")),
        },
        "schema": {
            "healthy": schema_current,
            "current": schema_current,
            "applied_count": len(applied_versions),
            "required_count": len(required_versions),
            "missing_versions": sorted(required_versions - applied_versions),
        },
        "kill_switch": {
            "healthy": not bool(kill_switch.get("active")),
            "active": bool(kill_switch.get("active")),
            "reason": kill_switch.get("reason"),
        },
        "job_queue": {
            "healthy": queue_healthy,
            "queued": queued_jobs,
            "max_queued": max_queued_jobs,
        },
        "notifications": {
            "healthy": database_healthy and notification_due is not None,
            "failed": notification_failed,
            "due_or_expired": notification_due,
        },
    }


def _trading_readiness(settings) -> dict[str, object]:
    """Separate technical capability from authorization to risk real money."""
    live = _live_readiness(settings)
    provider = str(getattr(settings, "market_data_provider", "") or "").strip().lower()
    trading_grade_market_data = bool(provider and (provider != "yahoo" or getattr(settings, "allow_yahoo_for_live", False)))
    market_store = market_data_summary("NIFTY", "1m")
    market_readiness = stored_market_data_readiness(market_store.get("latest_candle_at"))
    reconciliation = reconciliation_status()
    worker = _worker_readiness()
    operational = _operational_readiness()
    reconciliation_clean = bool(
        reconciliation.get("last_run_at")
        and not reconciliation.get("errors")
        and int(reconciliation.get("needs_review") or 0) == 0
    )
    broker_native_protection = False
    broker_capability_ready = False
    provider_name = str(getattr(settings, "broker_provider", "") or "").strip().lower()
    if settings.broker_configured and provider_name:
        try:
            from Backend.infrastructure.broker.registry import create_broker_adapter
            capabilities = broker_capabilities(create_broker_adapter(provider_name))
            broker_native_protection = bool(capabilities.broker_native_protective_stop)
            broker_capability_ready = bool(capabilities.live_execution_ready)
        except Exception:
            # Readiness must fail closed when adapter capability inspection fails.
            broker_native_protection = False
            broker_capability_ready = False

    technical_checks = {
        "broker_configured": bool(settings.broker_configured),
        "risk_configured": bool(settings.risk_configured),
        "risk_engine_enabled": bool(settings.risk_engine_enabled),
        "audit_logging_enabled": bool(settings.audit_logging_enabled),
        "trading_grade_market_data": trading_grade_market_data,
        "market_data_execution_fresh": bool(market_readiness["execution_fresh"]),
        "stop_protection_ready": bool(live["stop_protection_ready"]),
        "broker_native_protection": broker_native_protection,
        "broker_capability_ready": broker_capability_ready,
        "reconciliation_clean": reconciliation_clean,
        "broker_circuit_clear": not bool(live["broker_circuit_breaker_active"]),
        "worker_heartbeat_fresh": bool(worker["fresh"]),
        "database_healthy": bool(operational["database"]["healthy"]),
        "redis_healthy": bool(operational["redis"]["healthy"]),
        "schema_current": bool(operational["schema"]["current"]),
        "kill_switch_clear": bool(operational["kill_switch"]["healthy"]),
        "job_queue_healthy": bool(operational["job_queue"]["healthy"]),
    }
    technical_live_ready = all(technical_checks.values())
    authorization_checks = {
        "live_trading_enabled": bool(settings.live_trading_enabled),
        "broker_live_enabled": bool(settings.broker_live_enabled),
        "live_money_approved": bool(getattr(settings, "live_money_approved", False)),
    }
    real_money_enabled = bool(technical_live_ready and all(authorization_checks.values()))
    blockers = [name for name, passed in {**technical_checks, **authorization_checks}.items() if not passed]
    return {
        "paper": {
            "mode": "paper",
            "available": True,
            "real_money": False,
        },
        "live": {
            "mode": "live",
            "technical_ready": technical_live_ready,
            "technical_checks": technical_checks,
            "authorization_checks": authorization_checks,
            "real_money_enabled": real_money_enabled,
            "blockers": blockers,
            "reconciliation": {
                "last_run_at": reconciliation.get("last_run_at"),
                "needs_review": int(reconciliation.get("needs_review") or 0),
                "errors": list(reconciliation.get("errors") or []),
            },
            "worker": worker,
            "market_data": market_readiness,
            "operational": operational,
        },
        "safety": {
            "paper_live_state_isolated": True,
            "authorization_separate_from_technical_readiness": True,
            "default_real_money_state": "disabled" if not real_money_enabled else "enabled",
        },
    }


def _dhan_option_chain_readiness(symbol: str = "NIFTY") -> dict[str, object]:
    profile = check_dhan_profile()
    normalized = symbol.upper()
    base = {
        "provider": "dhan",
        "symbol": normalized,
        "profile_connected": bool(profile.get("connected")),
        "profile_error": profile.get("error"),
        "option_chain_access": False,
        "data_api_connected": False,
        "expiry_available": False,
        "expiry": None,
        "message": "",
        "suggested_actions": [],
    }
    if not profile.get("connected"):
        return base | {
            "message": "Dhan profile check is not connected; fix client ID/access token first.",
            "suggested_actions": ["Open Dhan Login and save a valid access token.", "Confirm QUANTGRID_BROKER_CLIENT_ID matches the token account."],
        }

    market_api = None
    try:
        from Backend.presentation.api import market_api

        security_id, exchange_segment = market_api._dhan_underlying(normalized)
        expiry_payload = market_api._dhan_option_provider_payload(
            "optionchain/expirylist",
            {"UnderlyingScrip": security_id, "UnderlyingSeg": exchange_segment},
        )
        expiries = market_api._dhan_expiry_values(expiry_payload)
        expiry = next((str(item) for item in expiries if item), None)
        if not expiry:
            return base | {
                "profile_connected": True,
                "data_api_connected": True,
                "message": "Dhan Data API responded, but no option-chain expiry was returned.",
                "suggested_actions": ["Verify NIFTY underlying security ID and exchange segment configuration.", "Retry during market hours."],
            }
        return base | {
            "profile_connected": True,
            "option_chain_access": True,
            "data_api_connected": True,
            "expiry_available": True,
            "expiry": expiry,
            "message": "Dhan profile and option-chain Data API checks passed.",
            "suggested_actions": [],
        }
    except Exception as exc:
        diagnostics = (
            market_api._option_chain_diagnostics(str(exc))
            if market_api is not None else {}
        )
        return base | {
            "profile_connected": True,
            "message": str(exc),
            "diagnostics_code": diagnostics.get("code", "provider_unavailable"),
            "suggested_actions": diagnostics.get("suggested_actions") or [
                "Check the Dhan error code and verify API service credentials.",
            ],
        }


def _env_file_path() -> Path:
    return Path(__file__).resolve().parents[3] / ".env"


def _write_env_values(path: Path, values: dict[str, str]) -> None:
    # Lock a stable sibling inode, not the file replaced by os.replace.
    lock_path = path.with_name(path.name + ".lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        _write_env_values_locked(path, values)
    finally:
        os.close(fd)


def _write_env_values_locked(path: Path, values: dict[str, str]) -> None:
    existing: dict[str, str] = {}
    order: list[str] = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
                order.append(line)
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            existing[key] = value
            order.append(key)

    existing.update(values)
    for key in values:
        if key not in order:
            order.append(key)

    lines = []
    for item in order:
        if item in existing:
            lines.append(f"{item}={existing[item]}")
        else:
            lines.append(item)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write("\n".join(lines).rstrip() + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


@router.get("/status")
def broker_status(_role: str = Depends(require_roles("admin", "developer", "trader", "ops"))):
    settings = get_settings()
    env_provider = (os.getenv("QUANTGRID_BROKER_PROVIDER") or "").strip().lower()
    if env_provider and env_provider != (settings.broker_provider or ""):
        settings = reload_settings()
    provider = settings.broker_provider or "none"

    # Discover file-only Dhan installations for status checks without changing
    # execution settings or overriding another configured provider.
    shared = bool(os.getenv("QUANTGRID_DHAN_SHARED_ENV_FILE"))
    if provider == Provider.DHAN or (shared and not env_provider and not settings.broker_provider):
        status = cached_dhan_profile()
        status["shared_credentials"] = shared
    elif provider == "none":
        status = {
            "provider": "none",
            "configured": False,
            "connected": False,
            "paper_mode": True,
            "message": "No broker is configured. QuantGrid is running in paper mode.",
        }
    else:
        status = {
            "provider": provider,
            "configured": settings.broker_configured,
            "connected": False,
            "paper_mode": True,
            "message": f"Broker status check is not implemented for {provider}.",
        }

    status["live_trading_enabled"] = settings.live_trading_enabled
    status["broker_live_enabled"] = settings.broker_live_enabled
    status["live_money_approved"] = getattr(settings, "live_money_approved", False)
    status["risk_configured"] = settings.risk_configured
    status["audit_logging_enabled"] = settings.audit_logging_enabled
    status["circuit_breaker"] = broker_circuit_status()
    status["live_readiness"] = _live_readiness(settings)
    status["real_money_orders_enabled"] = bool(
        settings.live_trading_enabled
        and getattr(settings, "live_money_approved", False)
        and settings.broker_live_enabled
        and settings.broker_configured
        and status.get("connected")
        and not status["circuit_breaker"].get("active")
    )
    return status


@router.get("/readiness/trading")
def trading_readiness(_role: str = Depends(require_roles("admin", "developer", "trader", "ops"))):
    return _trading_readiness(get_settings())



@router.get("/readiness/options")
def option_safety_readiness(_role: str = Depends(require_roles("admin", "ops"))):
    """Read-only account-wide reservation evidence for privileged operators."""
    from Backend.application.options.master_readiness import readiness
    from Backend.application.options.option_buyer_limits import OptionBuyerLimits
    from Backend.infrastructure.broker.dhan_status import dhan_credentials
    from math import isfinite

    cap = OptionBuyerLimits().live_max_total_exposure_rupees
    result = {"live_enabled": False, "cap": cap, "reserved": None,
              "remaining": None, "states": None, "master": readiness()}
    account = dhan_credentials()["client_id"]
    if not account:
        return result
    try:
        with SessionLocal() as db:
            if db.get_bind().dialect.name != "postgresql":
                return result
            rows = db.execute(text("""
                SELECT r.state, COUNT(r.id), COALESCE(SUM(r.premium_rupees), 0)
                FROM option_live_account_locks a
                LEFT JOIN option_live_pg_reservations r
                    ON r.broker_account_id = a.broker_account_id
                WHERE a.broker_account_id = :account
                GROUP BY r.state
            """), {"account": account}).all()
            if not rows:
                return result
            states = {str(row[0]): int(row[1]) for row in rows if row[0] is not None}
            reserved = sum(float(row[2]) for row in rows if row[0] != "released")
            if not isfinite(reserved) or reserved < 0:
                return result
            result.update(reserved=reserved, remaining=max(0, cap-reserved), states=states)
    except Exception:
        return result
    return result


@router.get("/capabilities")
def broker_capability_status(_role: str = Depends(require_roles("admin", "developer", "trader", "ops"))):
    settings = get_settings()
    provider = str(settings.broker_provider or "").strip().lower()
    if not provider or not settings.broker_configured:
        return {
            "provider": provider or "none",
            "configured": False,
            "capabilities": None,
            "live_execution_ready": False,
            "reason": "Concrete live broker is not configured.",
        }
    # Capability inspection must not bypass the money-authorization gate by
    # constructing the normal live execution client. Instantiate only the
    # configured adapter metadata path; this endpoint never submits an order.
    from Backend.infrastructure.broker.registry import create_broker_adapter

    client = create_broker_adapter(provider)
    capabilities = broker_capabilities(client)
    return {
        "provider": provider,
        "configured": True,
        "capabilities": capabilities.to_dict(),
        "live_execution_ready": capabilities.live_execution_ready,
    }


@router.get("/dhan/option-chain/status")
def dhan_option_chain_status(
    symbol: str = "NIFTY",
    _role: str = Depends(require_roles("admin", "developer", "trader", "ops")),
):
    return _dhan_option_chain_readiness(symbol)


@router.post("/dhan/login")
def dhan_login(payload: DhanLoginRequest, _role: str = Depends(require_roles("admin", "trader", "ops"))):
    if _role not in {"admin", "ops"}:
        # Authorize before mutating process-wide credentials. A rejected request
        # must not alter the broker used by other sessions in this process.
        raise HTTPException(status_code=403, detail="Only admins or ops can change global Dhan credentials.")
    shared = os.getenv("QUANTGRID_DHAN_SHARED_ENV_FILE")
    if shared and not payload.persist:
        raise HTTPException(status_code=400, detail="Shared Dhan credentials require persistent publication.")
    credentials = {"client_id": payload.client_id.strip(), "access_token": payload.access_token.strip()}
    # Environment files are line-oriented; reject injected configuration lines.
    if any(not value or any(char in value for char in ("\r", "\n", "\x00"))
           for value in credentials.values()):
        raise HTTPException(status_code=400, detail="Invalid Dhan credential format.")
    status = validate_dhan_credentials(credentials)
    if not status.get("connected") or not status.get("authenticated"):
        # Never publish rejected candidate credentials or persist them to disk.
        raise HTTPException(status_code=400, detail="Dhan credentials could not be verified.")
    values = {
        "QUANTGRID_BROKER_PROVIDER": "dhan",
        "QUANTGRID_BROKER_CLIENT_ID": credentials["client_id"],
        "QUANTGRID_BROKER_ACCESS_TOKEN": credentials["access_token"],
    }
    with DHAN_CREDENTIAL_LOCK:
        if payload.persist:
            _write_env_values(Path(shared) if shared else _env_file_path(), values)
        os.environ.update(values)
        settings = reload_settings()
    status["shared_credentials"] = bool(shared)
    status["saved"] = bool(payload.persist)
    status["live_trading_enabled"] = settings.live_trading_enabled
    status["broker_live_enabled"] = settings.broker_live_enabled
    status["risk_configured"] = settings.risk_configured
    status["audit_logging_enabled"] = settings.audit_logging_enabled
    status["circuit_breaker"] = broker_circuit_status()
    status["live_readiness"] = _live_readiness(settings)
    status["real_money_orders_enabled"] = bool(
        settings.live_trading_enabled
        and settings.broker_live_enabled
        and settings.broker_configured
        and status.get("connected")
        and not status["circuit_breaker"].get("active")
    )
    return status


@router.post("/orders/{broker_order_id}/cancel")
async def cancel_order(
    broker_order_id: str,
    _role: str = Depends(require_roles("admin", "trader")),
    execution_mode: str = Depends(_execution_mode),
):
    try:
        result = await broker_client_for_mode(execution_mode).cancel_order(broker_order_id)
    except Exception as exc:
        raise upstream_service_error("broker", "cancel_order", exc) from exc
    return result.to_dict()


@router.get("/orders/{broker_order_id}")
async def get_order_status(
    broker_order_id: str,
    _role: str = Depends(require_roles("admin", "developer", "trader", "ops")),
    execution_mode: str = Depends(_execution_mode),
):
    try:
        result = await broker_client_for_mode(execution_mode).get_order_status(broker_order_id)
    except Exception as exc:
        raise upstream_service_error("broker", "get_order_status", exc) from exc
    return result.to_dict()


@router.get("/positions")
async def get_positions(
    _role: str = Depends(require_roles("admin", "developer", "trader", "ops")),
    execution_mode: str = Depends(_execution_mode),
):
    try:
        return {"positions": await broker_client_for_mode(execution_mode).get_positions()}
    except Exception as exc:
        raise upstream_service_error("broker", "get_positions", exc) from exc


@router.get("/holdings")
async def get_holdings(
    _role: str = Depends(require_roles("admin", "developer", "trader", "ops")),
    execution_mode: str = Depends(_execution_mode),
):
    try:
        return {"holdings": await broker_client_for_mode(execution_mode).get_holdings()}
    except Exception as exc:
        raise upstream_service_error("broker", "get_holdings", exc) from exc


@router.post("/reconcile")
async def reconcile_broker(
    request: Request,
    actor: User = Depends(current_user),
    _role: str = Depends(require_roles("admin", "developer", "trader", "ops")),
    execution_mode: str = Depends(_execution_mode),
    db: Session = Depends(get_db),
):
    try:
        return await reconcile_broker_state(
            db=db,
            broker_client=broker_client_for_mode(execution_mode),
            actor=actor,
            execution_mode=execution_mode,
            request=request,
        )
    except Exception as exc:
        raise upstream_service_error("broker", "reconcile", exc) from exc


@router.post("/reconcile/jobs")
def enqueue_reconciliation_job(
    request: Request,
    actor: User = Depends(current_user),
    _role: str = Depends(require_roles("admin", "developer", "trader", "ops")),
    execution_mode: str = Depends(_execution_mode),
    db: Session = Depends(get_db),
):
    job = enqueue_job(
        "order-reconciliation",
        {"execution_mode": execution_mode},
        metadata={"execution_mode": execution_mode},
    )
    write_audit_log(
        db,
        action="trading_job_created",
        actor=actor,
        target_type="job",
        target_id=job["job_id"],
        request=request,
        metadata={"job_type": "order-reconciliation", "execution_mode": execution_mode, "status": "queued"},
    )
    return job


@router.get("/reconciliation/status")
def get_reconciliation_status(_role: str = Depends(require_roles("admin", "developer", "trader", "ops"))):
    return reconciliation_status()


@router.get("/circuit-breaker/status")
def get_broker_circuit_breaker_status(_role: str = Depends(require_roles("admin", "developer", "trader", "viewer", "ops"))):
    return broker_circuit_status()


@router.post("/circuit-breaker/reset")
def reset_broker_circuit_breaker(
    request: Request,
    actor: User = Depends(current_user),
    _role: str = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    status_payload = reset_broker_circuit(actor=actor.username)
    write_audit_log(
        db,
        action="broker_circuit_breaker_reset",
        actor=actor,
        target_type="broker",
        target_id="live",
        request=request,
        metadata={"status": "reset", "reason": "Manual admin reset", "circuit_breaker": status_payload},
    )
    return status_payload
