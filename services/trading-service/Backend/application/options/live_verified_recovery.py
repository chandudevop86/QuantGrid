"""Limit BUY NIFTY-option recovery foundation. No real submission method."""
from uuid import uuid4
from time import monotonic
from datetime import datetime, timedelta, timezone
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from .live_postgres_reservation import (
    PostgresReservationRejected as Rejected, _lock_reservation, _amount,
)
from .dhan_account_identity import verify_dhan_account_identity



def match_order(response, *, account, correlation, security, quantity, price):
    if not isinstance(response, dict) or response.get("status") not in ("success","successful"):
        raise Rejected("broker order list unavailable")
    rows = response.get("data")
    if not isinstance(rows,list) or len(rows)>10000 or any(not isinstance(x,dict) for x in rows):
        raise Rejected("invalid order list")
    matches = [x for x in rows if x.get("correlationId")==correlation]
    if len(matches)!=1:
        raise Rejected("unique broker correlation not proven")
    order = matches[0]
    expected = {"dhanClientId":account,"securityId":security,"transactionType":"BUY",
                "exchangeSegment":"NSE_FNO","productType":"INTRADAY","orderType":"LIMIT"}
    if any(order.get(k)!=v for k,v in expected.items()) or type(order.get("quantity")) is not int or order["quantity"]!=quantity or _amount(order.get("price"))!=price:
        raise Rejected("broker fingerprint mismatch")
    identity = order.get("orderId")
    if not isinstance(identity,str) or not identity.strip() or len(identity)>128:
        raise Rejected("invalid broker order ID")
    if order.get("orderStatus") not in ("TRANSIT","PENDING","TRADED","REJECTED","CANCELLED","EXPIRED","PART_TRADED"):
        raise Rejected("unknown broker status")
    if sum(x.get("orderId")==identity for x in rows)!=1:
        raise Rejected("duplicate broker order ID")
    return identity


def historical_correlation_response(response, claim_day):
    """Normalize positive SDK lookup evidence; never infer absence or nonfill."""
    if not isinstance(response, dict) or response.get("status") not in ("success", "successful"):
        raise Rejected("historical correlation lookup failed")
    row = response.get("data")
    if not isinstance(row, dict):
        raise Rejected("historical order schema unverified")
    try:
        created = datetime.strptime(row["createTime"], "%Y-%m-%d %H:%M:%S").date()
    except (KeyError, TypeError, ValueError):
        raise Rejected("historical order date unverified") from None
    if created != claim_day:
        raise Rejected("historical order date mismatch")
    return {"status": "success", "data": [row]}


def reconcile_verified(engine, *, broker_account_id, actor_id, key, sdk_client, configured_client_id):
    if engine.dialect.name != "postgresql":
        raise Rejected("PostgreSQL required")
    if verify_dhan_account_identity(sdk_client=sdk_client, configured_client_id=configured_client_id)!=broker_account_id:
        raise Rejected("account mismatch")
    started = monotonic()
    request_day = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    try:
        response = sdk_client.get_order_list()
    except Exception:
        raise Rejected("broker unavailable") from None
    try:
        with engine.begin() as db:
            row = _lock_reservation(db, broker_account_id=broker_account_id, actor_id=actor_id, key=key)
            if row.state not in ("unknown","submitted"):
                raise Rejected("recovery unavailable")
            claim_day = db.execute(text("""
            SELECT (created_at AT TIME ZONE 'Asia/Kolkata')::date
            FROM option_live_submission_intents WHERE reservation_id=:id
            """), {"id":row.id}).scalar_one_or_none()
            if claim_day is None or claim_day > request_day:
                raise Rejected("invalid claim date")
            fp = db.execute(text("SELECT correlation_id,security_id,quantity,limit_price FROM option_live_order_fingerprints WHERE reservation_id=:id"), {"id":row.id}).first()
            if fp is None:
                raise Rejected("legacy claim lacks fingerprint")
            if monotonic() - started > 15 or datetime.now(timezone(timedelta(hours=5, minutes=30))).date() != request_day:
                raise Rejected("stale or cross-day broker evidence")
            if claim_day != request_day:
                # Positive identity only; absence never permits retry or release.
                try:
                    lookup = sdk_client.get_order_by_correlationID(fp.correlation_id)
                except Exception:
                    raise Rejected("historical correlation lookup unavailable") from None
                response = historical_correlation_response(lookup, claim_day)
                if monotonic() - started > 15 or datetime.now(timezone(timedelta(hours=5, minutes=30))).date() != request_day:
                    raise Rejected("stale historical evidence")
            identity = match_order(response,account=broker_account_id,correlation=fp.correlation_id,security=fp.security_id,quantity=fp.quantity,price=fp.limit_price)
            bound = db.execute(text("SELECT broker_account_id,broker_order_id,security_id FROM option_live_pg_order_bindings WHERE reservation_id=:id"), {"id":row.id}).first()
            if bound:
                if tuple(bound)!=(broker_account_id,identity,fp.security_id) or row.state!="submitted":
                    raise Rejected("binding conflict")
                return {"state":"submitted","replayed":True}
            if row.state!="unknown":
                raise Rejected("missing binding")
            db.execute(text("INSERT INTO option_live_pg_order_bindings(reservation_id,broker_account_id,broker_order_id,security_id) VALUES(:id,:account,:order,:security)"), {"id":row.id,"account":broker_account_id,"order":identity,"security":fp.security_id})
            db.execute(text("UPDATE option_live_pg_reservations SET state='submitted' WHERE id=:id"), {"id":row.id})
        return {"state":"submitted","replayed":False}
    except IntegrityError:
        raise Rejected("duplicate binding") from None


def claim_verified(engine, *, broker_account_id, actor_id, key,
                          security_id, expiry, strike, side, lot_size,
                          quantity, limit_price):
    """Public internal claim gate: snapshot inputs are loaded from server storage.

    No HTTP exposure or broker submission. Contract validation and persistence share one entry point.
    """
    from datetime import datetime, timedelta, timezone
    from .master_snapshot import verify_master_snapshot_contract
    from .contract_master_verification import ContractMasterVerificationError

    from .trusted_master_store import load_trusted_master

    today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    trusted_rows, trusted_sha256, snapshot_date = load_trusted_master()
    try:
        contract = verify_master_snapshot_contract(
            rows=trusted_rows, expected_sha256=trusted_sha256,
            snapshot_date=snapshot_date, security_id=security_id,
            expiry=expiry, strike=strike, side=side, lot_size=lot_size,
            as_of=today)
    except ContractMasterVerificationError:
        raise Rejected("trusted contract verification failed") from None
    if type(quantity) is not int or quantity <= 0 or quantity % contract["lot_size"]:
        raise Rejected("quantity must be a whole option lot")
    security_id = contract['security_id']
    if engine.dialect.name != "postgresql":
        raise Rejected("PostgreSQL required")
    if any(not isinstance(v, str) or not v.strip() for v in (broker_account_id, actor_id, key)):
        raise Rejected("invalid identity")
    if not isinstance(security_id, str) or not security_id.isascii() or not security_id.isdigit() or len(security_id)>20:
        raise Rejected("invalid security")
    if type(quantity) is not int or not 1 <= quantity <= 100000:
        raise Rejected("invalid quantity")
    price = _amount(limit_price)
    premium = price * quantity
    if premium > 15000:
        raise Rejected("premium cap exceeded")
    submission = uuid4()
    correlation = submission.hex[:30]
    with engine.begin() as db:
        row = _lock_reservation(db, broker_account_id=broker_account_id, actor_id=actor_id, key=key)
        if row.state != "reserved":
            raise Rejected("claim unavailable")
        reserved = db.execute(text("SELECT premium_rupees FROM option_live_pg_reservations WHERE id=:id"), {"id":row.id}).scalar_one()
        if reserved != premium:
            raise Rejected("reservation amount mismatch")
        if db.execute(text("SELECT reservation_id FROM option_live_pg_order_bindings WHERE reservation_id=:id"), {"id":row.id}).first():
            raise Rejected("existing binding")
        db.execute(text("INSERT INTO option_live_submission_intents(reservation_id,submission_id) VALUES(:id,CAST(:uuid AS UUID))"), {"id":row.id,"uuid":str(submission)})
        db.execute(text("INSERT INTO option_live_order_fingerprints VALUES(:id,:correlation,:security,:quantity,:price)"), {"id":row.id,"correlation":correlation,"security":security_id,"quantity":quantity,"price":price})
        db.execute(text("UPDATE option_live_pg_reservations SET state='unknown' WHERE id=:id"), {"id":row.id})
    return correlation

