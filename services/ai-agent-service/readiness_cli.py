"""Preflight with an expiring synthetic Redis key; no trading or database writes."""
import json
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
        script = "local n=redis.call('INCR',KEYS[1]); if n==1 then redis.call('EXPIRE',KEYS[1],60) end; return n"
        first = client.eval(script, 1, key)
        second = client.eval(script, 1, key)
        return first == 1 and second == 2 and 0 < client.ttl(key) <= 60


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
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(data["timestamp_utc"])).total_seconds()
    return 0 <= age <= 180 and data["healthy"] is True


def database_ready(variable, tables):
    import psycopg
    with psycopg.connect(os.environ[variable], connect_timeout=4, autocommit=True) as db:
        with db.transaction():
            db.execute("SET TRANSACTION READ ONLY")
            db.execute("SET LOCAL statement_timeout = '4s'")
            role = db.execute("SELECT rolsuper, rolcreaterole, rolcreatedb, rolreplication, rolbypassrls FROM pg_roles WHERE rolname=current_user").fetchone()
            if role is None or any(role):
                return False
            for table in tables:
                if not re.fullmatch(r"[a-z_]+\.[a-z_]+", table):
                    return False
                row = db.execute("""SELECT has_table_privilege(current_user,%s,'SELECT'),
                    has_table_privilege(current_user,%s,'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER,REFERENCES')""", (table,table)).fetchone()
                if row != (True,False):
                    return False
            return True


def run_checks():
    checks = {
        "research_disabled": lambda: os.getenv("QUANTGRID_AI_RESEARCH_ENABLED") != "true",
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
