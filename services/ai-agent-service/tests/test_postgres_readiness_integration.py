"""Only run against the disposable PostgreSQL CI service."""
import os
import unittest
from unittest.mock import patch
import readiness_cli

@unittest.skipUnless(os.getenv("QUANTGRID_AI_ISOLATED_PG_TEST") == "true", "isolated PostgreSQL required")
class PermissionIntegration(unittest.TestCase):
    def test_real_grants(self):
        import psycopg
        admin_dsn = "host=127.0.0.1 port=5432 dbname=ai_readiness_ci user=postgres"
        reader_dsn = "host=127.0.0.1 port=5432 dbname=ai_readiness_ci user=ai_ci_reader"
        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            admin.execute("CREATE ROLE ai_ci_reader LOGIN")
            admin.execute("CREATE ROLE ai_ci_group NOLOGIN")
            admin.execute("CREATE TABLE public.ai_ci_sample (value integer)")
            admin.execute("INSERT INTO public.ai_ci_sample VALUES (7)")
            admin.execute("GRANT SELECT ON public.ai_ci_sample TO ai_ci_reader")
            with patch.dict(os.environ, {"TEST_DSN": reader_dsn}):
                def ready():
                    return readiness_cli.database_ready("TEST_DSN", ("public.ai_ci_sample",))
                self.assertTrue(ready())
                with psycopg.connect(reader_dsn, autocommit=True) as reader:
                    self.assertEqual(reader.execute("SELECT value FROM public.ai_ci_sample").fetchone(), (7,))
                    with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                        reader.execute("UPDATE public.ai_ci_sample SET value=8")
                for grant, revoke in [
                    ("GRANT UPDATE(value) ON public.ai_ci_sample TO ai_ci_reader", "REVOKE UPDATE(value) ON public.ai_ci_sample FROM ai_ci_reader"),
                    ("GRANT INSERT ON public.ai_ci_sample TO ai_ci_reader", "REVOKE INSERT ON public.ai_ci_sample FROM ai_ci_reader"),
                    ("GRANT ai_ci_group TO ai_ci_reader", "REVOKE ai_ci_group FROM ai_ci_reader"),
                    ("GRANT CREATE ON SCHEMA public TO ai_ci_reader", "REVOKE CREATE ON SCHEMA public FROM ai_ci_reader"),
                    ("GRANT CREATE ON DATABASE ai_readiness_ci TO ai_ci_reader", "REVOKE CREATE ON DATABASE ai_readiness_ci FROM ai_ci_reader"),
                    ("ALTER ROLE ai_ci_reader BYPASSRLS", "ALTER ROLE ai_ci_reader NOBYPASSRLS"),
                ]:
                    with self.subTest(grant=grant):
                        admin.execute(grant)
                        try:
                            self.assertFalse(ready())
                        finally:
                            admin.execute(revoke)
                        self.assertTrue(ready())
                admin.execute("REVOKE SELECT ON public.ai_ci_sample FROM ai_ci_reader")
                self.assertFalse(ready())
