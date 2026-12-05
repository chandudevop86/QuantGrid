"""Preflight with an expiring synthetic Redis key; no trading or database writes."""
import json
import fcntl
import os
import re
import stat
from datetime import datetime, timezone
from uuid import uuid4
import urllib.request
from urllib.parse import urlsplit


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise RuntimeError("redirect forbidden")


def models_ready():
    model = os.getenv("QUANTGRID_OLLAMA_MODEL", "llama3")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open("http://127.0.0.1:11434/api/tags", timeout=4) as response:
        raw = response.read(262145)
    if len(raw) > 262144:
        return False
    names = {item["name"] for item in json.loads(raw)["models"]}
    return all(name in names or name + ":latest" in names for name in (model, "nomic-embed-text"))


def redis_ready():
    import redis
    url = os.environ["QUANTGRID_AI_RATE_REDIS_URL"]
    if urlsplit(url).scheme not in ("redis", "rediss"):
        return False
    with redis.Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2) as client:
        if client.ping() is not True:
            return False
        key = "quantgrid:ai:rate:v1:preflight:" + uuid4().hex
        script = "local n=redis.call('INCR',KEYS[1]); if redis.call('TTL',KEYS[1])<0 then redis.call('EXPIRE',KEYS[1],60) end; return n"
        first = client.eval(script, 1, key)
        second = client.eval(script, 1, key)
        if not (first == 1 and second == 2 and 0 < client.ttl(key) <= 60):
            return False
        return True


def inference_ready():
    from models.gateway import Gateway
    from rag.local_vectors import embed, vector_literal
    answer = Gateway().analyze("Return a short JSON research-only greeting.", allow_cloud=False)
    vector_literal(json.loads(embed("QuantGrid synthetic readiness probe")))
    return answer.provider == "ollama" and bool(answer.answer.strip())


def watchdog_ready(path="/var/lib/quantgrid/ai-dashboard-status.json"):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o037:
            return False
        raw = stream.read(4097)
    if len(raw) > 4096:
        return False
    data = json.loads(raw)
    return snapshot_fresh(data)


def snapshot_fresh(data, now=None):
    try:
        stamp = datetime.fromisoformat(data["timestamp_utc"])
        if stamp.utcoffset() is None:
            return False
        age = ((now or datetime.now(timezone.utc)) - stamp).total_seconds()
        return 0 <= age <= 180 and data["healthy"] is True
    except (ValueError, TypeError, KeyError):
        return False


def database_ready(variable, tables):
    import psycopg
    with psycopg.connect(os.environ[variable], connect_timeout=4, autocommit=True) as db:
        with db.transaction():
            db.execute("SET TRANSACTION READ ONLY")
            db.execute("SET LOCAL statement_timeout = '4s'")
            role = db.execute("SELECT rolsuper, rolcreaterole, rolcreatedb, rolreplication, rolbypassrls FROM pg_roles WHERE rolname=current_user").fetchone()
            if role is None or any(role):
                return False
            # Dedicated login: reject all inherited or assumable roles.
            if db.execute("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname <> current_user AND pg_has_role(current_user, oid, 'MEMBER'))").fetchone() != (False,):
                return False
            if db.execute("SELECT has_database_privilege(current_user,current_database(),'CREATE'), EXISTS (SELECT 1 FROM pg_namespace WHERE has_schema_privilege(current_user,oid,'CREATE'))").fetchone() != (False,False):
                return False
            for table in tables:
                if not re.fullmatch(r"[a-z_]+\.[a-z_]+", table):
                    return False
                row = db.execute("""SELECT has_table_privilege(current_user,%s,'SELECT'),
                    has_table_privilege(current_user,%s,'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER,REFERENCES'),
                    has_any_column_privilege(current_user,%s,'INSERT,UPDATE,REFERENCES')""", (table,table,table)).fetchone()
                if row != (True,False,False):
                    return False
            return True


def host_lock_ready():
    path = os.getenv("QUANTGRID_AI_HOST_LOCK_PATH", "/var/lib/quantgrid/ai-inference.lock")
    parent = os.stat(os.path.dirname(path), follow_symlinks=False)
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.geteuid() or parent.st_mode & 0o077:
        return False
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077 or info.st_nlink != 1:
            return False
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    finally:
        os.close(fd)


def run_checks():
    checks = {
        "research_disabled": lambda: os.getenv("QUANTGRID_AI_RESEARCH_ENABLED") != "true",
        "host_lock": host_lock_ready,
        "local_models": models_ready,
        "redis_scripting": redis_ready,
        "local_inference": inference_ready,
        "watchdog_freshness": watchdog_ready,
        "market_read_grants": lambda: database_ready("QUANTGRID_AI_READ_DATABASE_URL", (
            "public.market_candles","public.signal_evaluation_events","public.paper_trades")),
        "vector_read_grants": lambda: database_ready("QUANTGRID_AI_VECTOR_READ_DATABASE_URL", (
            "quantgrid_ai.documents",)),
    }
    results = {}
    for name, check in checks.items():
        try:
            results[name] = check() is True
        except Exception:
            results[name] = False
    return {"checks":results,"preflight_passed":all(results.values()),"order_authorized":False}


if __name__ == "__main__":
    result = run_checks()
    print(json.dumps(result))
    raise SystemExit(0 if result["preflight_passed"] else 1)
