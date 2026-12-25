import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main as main_module
from app.database.base import Base
from app.database.database import connect_args_for, resolve_database_url
from app.database.models import Memory
from app.memory.reindex import restore_missing_vectors
from app.vector_store import qdrant


class DatabaseUrlTests(unittest.TestCase):
    def test_accepts_the_forms_railway_and_people_use(self):
        for raw in ("postgres://u:p@h:5432/d", ' "postgresql://u:p@h:5432/d" '):
            url = resolve_database_url({"DATABASE_URL": raw})
            self.assertEqual((url.drivername, url.host), ("postgresql+psycopg", "h"))
        url = resolve_database_url({
            "PGHOST": "h", "PGUSER": "u", "PGPASSWORD": "p@ss/word", "PGDATABASE": "d",
        })
        self.assertEqual((url.password, url.port), ("p@ss/word", 5432))

    def test_bad_configuration_is_explained_without_leaking_the_password(self):
        for env in (
            {"RAILWAY_ENVIRONMENT": "production"},
            {"DATABASE_URL": "${{Postgres.DATABASE_URL}}"},
            {"DATABASE_URL": "postgresql://u:secret@:5432/d"},
            {"DATABASE_URL": "postgresql://u:secret@h:port/d"},
        ):
            with self.assertRaises(RuntimeError) as caught:
                resolve_database_url(env)
            self.assertIn("${{Postgres.DATABASE_URL}}", str(caught.exception))
            self.assertNotIn("secret", str(caught.exception))

    def test_ssl_is_only_disabled_on_the_private_network(self):
        def args(raw):
            return connect_args_for(resolve_database_url({"DATABASE_URL": raw}))
        self.assertEqual(args("postgresql://u:p@db.railway.internal/d")["sslmode"], "disable")
        self.assertNotIn("sslmode", args("postgresql://u:p@x.proxy.rlwy.net:1234/d"))


class ExtensionApiTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)

        def override():
            db = self.Session()
            try:
                yield db
            finally:
                db.close()

        main_module.app.dependency_overrides[main_module.get_db] = override
        self.local = TestClient(main_module.app, client=("127.0.0.1", 1))
        self.remote = TestClient(main_module.app, client=("203.0.113.9", 1))

    def tearDown(self):
        main_module.app.dependency_overrides.clear()
        self.engine.dispose()

    def add(self, text, importance=5, memory_type="manual:personal"):
        with self.Session() as db:
            memory = Memory(user_id=1, memory_text=text, memory_type=memory_type,
                            importance_score=importance)
            db.add(memory)
            db.commit()
            return memory.id

    def test_without_a_key_only_this_computer_is_allowed(self):
        self.assertEqual(self.local.get("/memories/1").status_code, 200)
        self.assertEqual(self.remote.get("/memories/1").status_code, 403)
        forwarded = {"X-Forwarded-For": "127.0.0.1"}
        self.assertEqual(self.local.get("/status", headers=forwarded).status_code, 403)
        self.assertEqual(self.remote.get("/").status_code, 200)

    def test_with_a_key_everyone_needs_it(self):
        with patch.dict("os.environ", {"RECALL_API_KEY": "k3y"}):
            self.assertEqual(self.local.get("/memories/1").status_code, 401)
            self.assertEqual(
                self.remote.get("/status", headers={"X-Recall-Key": "nope"}).status_code, 401)
            ok = self.remote.get("/status", headers={"X-Recall-Key": "k3y"})
            self.assertEqual(ok.json(), {"status": "ok", "memories": 0})

    def test_empty_draft_offers_important_memories_but_not_files(self):
        self.add("minor", 2)
        self.add("major", 9)
        self.add("Source file: a.txt", 10, "file_memory")
        body = self.local.post("/recall", json={"user_id": 1, "text": " "}).json()
        self.assertEqual([m["memory_text"] for m in body["memories"]], ["major", "minor"])

    def test_remember_reports_what_changed_and_hides_errors(self):
        with patch.object(main_module, "memory_graph") as graph:
            graph.invoke.return_value = {"saved_memories": [{"id": 1}]}
            body = self.local.post("/remember", json={"user_id": 1, "message": "hi"}).json()
            self.assertEqual(body, {"saved": [{"id": 1}], "updated": [], "conflicts": []})
            graph.invoke.side_effect = RuntimeError("secret detail")
            with self.assertLogs("app.main", level="ERROR"):
                failed = self.local.post("/remember", json={"user_id": 1, "message": "hi"})
            self.assertEqual(failed.status_code, 502)
            self.assertNotIn("secret detail", failed.text)

    def test_vectors_are_rebuilt_after_a_restart(self):
        memory_id = self.add("User likes tea")
        qdrant.client.delete_collection(qdrant.COLLECTION_NAME)
        qdrant.create_collection()
        with patch("app.embeddings.embed_text", return_value=[0.1] * 384):
            self.assertEqual(restore_missing_vectors(self.Session), 1)
            self.assertEqual(restore_missing_vectors(self.Session), 0)
        found = qdrant.search_memory_vectors([0.1] * 384, user_id=1)
        self.assertEqual([point.id for point in found], [memory_id])
        qdrant.delete_memory_vector(memory_id)


if __name__ == "__main__":
    unittest.main()
