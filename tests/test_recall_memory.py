import unittest
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointIdsList, PointStruct, VectorParams
from fastapi.testclient import TestClient

from app.agent import chat_graph as chat_graph_module
from app.agent import graph as memory_graph_module
from app.database.base import Base
from app.database.models import Memory
from app import main as main_module
from app.main import ChatRequest, chat
from app.memory.file_processing import save_file_memories
from app.memory.memory_service import (
    create_memory,
    delete_memory,
    get_all_memories,
    memory_to_dict,
    update_memory,
)
from app.memory.retrieval_service import retrieve_memories
from app.vector_store import qdrant as qdrant_module


class RecallMemoryTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.db = self.Session()
        self.embed_patcher = patch(
            "app.embeddings.embed_text",
            side_effect=lambda text: [0.1] * 384,
        )
        self.store_patcher = patch("app.vector_store.qdrant.store_memory_vector")
        self.delete_patcher = patch("app.vector_store.qdrant.delete_memory_vector")
        self.embed = self.embed_patcher.start()
        self.store_vector = self.store_patcher.start()
        self.delete_vector = self.delete_patcher.start()

    def tearDown(self):
        main_module.app.dependency_overrides.clear()
        self.db.close()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        self.embed_patcher.stop()
        self.store_patcher.stop()
        self.delete_patcher.stop()

    def create(self, user_id=1, text="User likes tea", memory_type="personal"):
        return create_memory(
            db=self.db,
            user_id=user_id,
            memory_text=text,
            memory_type=memory_type,
            importance_score=7,
        )

    def test_create_update_delete_keep_postgres_and_qdrant_synchronized(self):
        memory = self.create()
        self.store_vector.assert_called_once_with(
            memory.id,
            [0.1] * 384,
            user_id=1,
        )

        updated = update_memory(
            self.db,
            memory.id,
            1,
            memory_text="User prefers green tea",
        )
        self.assertEqual(updated.memory_text, "User prefers green tea")
        self.assertEqual(self.store_vector.call_count, 2)

        self.assertTrue(delete_memory(self.db, memory.id, 1))
        self.delete_vector.assert_called_once_with(memory.id)
        self.assertEqual(get_all_memories(self.db, 1), [])

    def test_create_rolls_back_database_when_vector_storage_fails(self):
        self.store_vector.side_effect = RuntimeError("Qdrant unavailable")

        with self.assertRaisesRegex(RuntimeError, "Qdrant unavailable"):
            self.create()

        self.assertEqual(get_all_memories(self.db, 1), [])
        self.delete_vector.assert_called_once()

    def test_update_restores_old_vector_and_database_on_vector_failure(self):
        memory = self.create()
        self.store_vector.reset_mock()
        self.store_vector.side_effect = [RuntimeError("write failed"), None]

        with self.assertRaisesRegex(RuntimeError, "write failed"):
            update_memory(
                self.db,
                memory.id,
                1,
                memory_text="User prefers coffee",
            )

        self.assertEqual(
            self.db.query(Memory).filter(Memory.id == memory.id).one().memory_text,
            "User likes tea",
        )
        self.assertEqual(self.store_vector.call_count, 2)
        self.assertEqual(self.store_vector.call_args_list[1].args[1], [0.1] * 384)

    def test_delete_keeps_database_row_when_vector_delete_fails(self):
        memory = self.create()
        self.delete_vector.side_effect = RuntimeError("delete failed")

        with self.assertRaisesRegex(RuntimeError, "delete failed"):
            delete_memory(self.db, memory.id, 1)

        self.assertIsNotNone(self.db.query(Memory).filter(Memory.id == memory.id).first())
        self.assertEqual(self.store_vector.call_count, 2)

    def test_retrieval_returns_only_memories_owned_by_requested_user(self):
        first = self.create(user_id=1, text="I use Python")
        other = self.create(user_id=2, text="I use Rust")
        weak = self.create(user_id=1, text="A low-relevance detail")
        vector_results = [
            SimpleNamespace(
                payload={"memory_id": other.id, "user_id": 2},
                score=0.95,
            ),
            SimpleNamespace(
                payload={"memory_id": first.id, "user_id": 1},
                score=0.91,
            ),
            SimpleNamespace(
                payload={"memory_id": weak.id, "user_id": 1},
                score=0.1,
            ),
        ]

        with patch(
            "app.vector_store.qdrant.search_memory_vectors",
            return_value=vector_results,
        ):
            result = retrieve_memories(
                self.db,
                user_id=1,
                query_embedding=[0.1] * 384,
            )

        self.assertEqual([memory.id for memory in result], [first.id])

    def test_chat_graph_saves_new_facts_and_skips_duplicates(self):
        facts = [{
            "memory_text": "User is building a fraud detection project",
            "memory_type": "semantic",
            "importance_score": 8,
        }]

        with (
            patch.object(memory_graph_module, "SessionLocal", side_effect=self.Session),
            patch.object(memory_graph_module, "should_remember", return_value=True),
            patch.object(memory_graph_module, "extract_memories", return_value=facts),
            patch.object(memory_graph_module, "find_related_memories", return_value=[]),
        ):
            saved_result = memory_graph_module.graph.invoke({
                "user_id": 4,
                "user_message": "I'm building a fraud detection project.",
            })

        self.assertEqual(len(saved_result["saved_memories"]), 1)
        saved = self.db.query(Memory).filter(Memory.user_id == 4).one()
        self.assertEqual(saved.memory_type, "conversation:semantic")
        self.assertEqual(memory_to_dict(saved)["origin"], "conversation")

        with (
            patch.object(memory_graph_module, "SessionLocal", side_effect=self.Session),
            patch.object(memory_graph_module, "should_remember", return_value=True),
            patch.object(memory_graph_module, "extract_memories", return_value=facts),
            patch.object(
                memory_graph_module,
                "find_related_memories",
                return_value=[(saved, 0.96)],
            ),
            patch.object(
                memory_graph_module,
                "classify_memory_relationship",
                return_value="duplicate",
            ),
        ):
            duplicate_result = memory_graph_module.graph.invoke({
                "user_id": 4,
                "user_message": "I am working on a fraud detection project.",
            })

        self.assertEqual(duplicate_result["saved_memories"], [])
        self.assertEqual(len(duplicate_result["duplicate_memories"]), 1)
        self.assertEqual(self.db.query(Memory).filter(Memory.user_id == 4).count(), 1)

    def test_explicit_update_supersedes_memory_but_conflict_is_retained(self):
        existing = self.create(
            user_id=5,
            text="User works with Python",
            memory_type="conversation:semantic",
        )
        facts = [{
            "memory_text": "User now works with Go instead of Python",
            "memory_type": "semantic",
            "importance_score": 8,
        }]

        with (
            patch.object(memory_graph_module, "SessionLocal", side_effect=self.Session),
            patch.object(memory_graph_module, "should_remember", return_value=True),
            patch.object(memory_graph_module, "extract_memories", return_value=facts),
            patch.object(
                memory_graph_module,
                "find_related_memories",
                return_value=[(existing, 0.9)],
            ),
            patch.object(
                memory_graph_module,
                "classify_memory_relationship",
                return_value="update",
            ),
        ):
            result = memory_graph_module.graph.invoke({
                "user_id": 5,
                "user_message": "I now work with Go instead of Python.",
            })

        self.assertEqual(result["updated_memories"][0]["memory_text"], facts[0]["memory_text"])
        self.db.expire_all()
        self.assertEqual(
            self.db.query(Memory).filter(Memory.id == existing.id).one().memory_text,
            facts[0]["memory_text"],
        )

        tea_memory = self.create(
            user_id=5,
            text="User drinks tea",
            memory_type="conversation:semantic",
        )
        conflict_fact = {
            "memory_text": "User does not drink tea",
            "memory_type": "semantic",
            "importance_score": 7,
        }
        with (
            patch.object(memory_graph_module, "SessionLocal", side_effect=self.Session),
            patch.object(memory_graph_module, "should_remember", return_value=True),
            patch.object(memory_graph_module, "extract_memories", return_value=[conflict_fact]),
            patch.object(
                memory_graph_module,
                "find_related_memories",
                return_value=[(tea_memory, 0.9)],
            ),
            patch.object(
                memory_graph_module,
                "classify_memory_relationship",
                return_value="conflict",
            ),
        ):
            conflict_result = memory_graph_module.graph.invoke({
                "user_id": 5,
                "user_message": "I don't drink tea.",
            })

        self.assertEqual(len(conflict_result["memory_conflicts"]), 1)
        self.assertEqual(len(conflict_result["saved_memories"]), 1)

    def test_file_chunks_keep_their_source_and_can_be_retrieved(self):
        with patch(
            "app.memory.file_processing.SessionLocal",
            side_effect=self.Session,
        ):
            saved = save_file_memories(
                user_id=7,
                filename="project-notes.txt",
                file_text="The project uses Python and FastAPI.",
            )

        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["origin"], "file")
        self.assertIn("Source file: project-notes.txt", saved[0]["memory_text"])

        with patch(
            "app.vector_store.qdrant.search_memory_vectors",
            return_value=[
                SimpleNamespace(
                    payload={"memory_id": saved[0]["id"], "user_id": 7},
                    score=0.8,
                )
            ],
        ):
            result = retrieve_memories(
                self.db,
                user_id=7,
                query_embedding=[0.1] * 384,
            )
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].id, saved[0]["id"])

    def test_chat_returns_memory_status_and_exposes_used_memories(self):
        memory_payload = {
            "id": 10,
            "memory_text": "User is learning FastAPI",
            "memory_type": "semantic",
            "importance_score": 8,
            "origin": "conversation",
        }
        calls = []

        with (
            patch.object(
                main_module,
                "memory_graph",
            ) as memory_graph,
            patch.object(
                main_module,
                "chat_graph",
            ) as chat_graph,
        ):
            memory_graph.invoke.side_effect = lambda state: (
                calls.append("remember") or {"saved_memories": [memory_payload]}
            )
            chat_graph.invoke.side_effect = lambda state: (
                calls.append("answer") or {
                    "answer": "You are learning FastAPI.",
                    "memories": [memory_payload],
                }
            )

            response = chat(ChatRequest(user_id=1, question="What am I learning?"))

        self.assertEqual(calls, ["remember", "answer"])
        self.assertEqual(response["memory_status"], "saved")
        self.assertEqual(response["memories_saved"], [memory_payload])
        self.assertEqual(response["memories_used"], [memory_payload])

    def test_memory_processing_failure_is_reported_without_claiming_success(self):
        with (
            patch("app.main.memory_graph.invoke", side_effect=RuntimeError("offline")),
            patch(
                "app.main.chat_graph.invoke",
                return_value={"answer": "I don't have enough information.", "memories": []},
            ),
            self.assertLogs("app.main", level="ERROR"),
        ):
            response = chat(ChatRequest(user_id=1, question="What is my salary?"))

        self.assertEqual(response["memory_status"], "failed")
        self.assertIsNotNone(response["memory_error"])
        self.assertEqual(response["memories_saved"], [])

    def test_qdrant_filters_by_user_and_deletes_vectors(self):
        client = QdrantClient(location=":memory:")
        client.create_collection(
            collection_name=qdrant_module.COLLECTION_NAME,
            vectors_config=VectorParams(size=3, distance=Distance.COSINE),
        )
        try:
            client.upsert(
                collection_name=qdrant_module.COLLECTION_NAME,
                points=[
                    PointStruct(
                        id=10001,
                        vector=[1.0, 0.0, 0.0],
                        payload={"memory_id": 10001, "user_id": 1},
                    ),
                    PointStruct(
                        id=10002,
                        vector=[1.0, 0.0, 0.0],
                        payload={"memory_id": 10002, "user_id": 2},
                    ),
                ],
            )
            with patch.object(qdrant_module, "client", client):
                results = qdrant_module.search_memory_vectors(
                    [1.0, 0.0, 0.0],
                    limit=3,
                    user_id=1,
                )
                self.assertEqual([point.id for point in results], [10001])

                client.delete(
                    collection_name=qdrant_module.COLLECTION_NAME,
                    points_selector=PointIdsList(points=[10001]),
                )
                results = qdrant_module.search_memory_vectors(
                    [1.0, 0.0, 0.0],
                    limit=3,
                    user_id=1,
                )
                self.assertEqual(results, [])
        finally:
            client.close()

    def test_unknown_information_answer_uses_no_memory_fallback(self):
        with (
            patch.object(
                chat_graph_module,
                "retrieve_relevant_memories",
                return_value=[],
            ),
            patch.object(
                chat_graph_module.client.models,
                "generate_content",
                return_value=SimpleNamespace(
                    text="I don't have enough remembered information."
                ),
            ) as generate,
        ):
            result = chat_graph_module.chat_graph.invoke({
                "user_id": 8,
                "question": "What is my passport number?",
                "memories": [],
                "compressed_context": "",
                "answer": "",
            })

        self.assertEqual(result["memories"], [])
        self.assertIn("don't have enough", result["answer"])
        self.assertEqual(generate.call_count, 1)

    def test_context_compression_receives_all_retrieved_memories(self):
        memories = [
            {
                "id": 21,
                "memory_text": "User is building a fraud detection project",
                "memory_type": "semantic",
                "origin": "conversation",
                "importance_score": 8,
            },
            {
                "id": 22,
                "memory_text": "User plans to deploy it before January",
                "memory_type": "goal",
                "origin": "conversation",
                "importance_score": 7,
            },
        ]
        state = {
            "question": "What is my project and when is it due?",
            "memories": memories,
        }

        with patch.object(
            chat_graph_module.client.models,
            "generate_content",
            return_value=SimpleNamespace(text="Fraud detection; before January."),
        ) as generate:
            result = chat_graph_module.compress_context_node(state)

        prompt = generate.call_args.kwargs["contents"]
        self.assertIn(memories[0]["memory_text"], prompt)
        self.assertIn(memories[1]["memory_text"], prompt)
        self.assertEqual(result["compressed_context"], "Fraud detection; before January.")

    def test_memory_inputs_reject_blank_or_out_of_range_values(self):
        with self.assertRaises(ValueError):
            ChatRequest(user_id=1, question="   ")
        with self.assertRaises(ValueError):
            ChatRequest(user_id=0, question="Hello")

    def test_existing_memory_crud_routes_remain_user_scoped(self):
        def override_get_db():
            yield self.db

        main_module.app.dependency_overrides[main_module.get_db] = override_get_db
        client = TestClient(main_module.app)

        created = client.post(
            "/memories",
            json={
                "user_id": 11,
                "memory_text": "I am learning FastAPI",
                "memory_type": "skill",
                "importance_score": 8,
            },
        )
        self.assertEqual(created.status_code, 200)
        self.assertEqual(created.json()["origin"], "manual")
        memory_id = created.json()["id"]

        listed = client.get("/memories/11")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(len(listed.json()), 1)

        denied = client.get(f"/memory/{memory_id}?user_id=12")
        self.assertEqual(denied.status_code, 404)

        updated = client.put(
            f"/memory/{memory_id}?user_id=11",
            json={"memory_text": "I am learning FastAPI and LangGraph"},
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["origin"], "manual")

        deleted = client.delete(f"/memory/{memory_id}?user_id=11")
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(client.get("/memories/11").json(), [])
        self.assertEqual(client.get("/memories/0").status_code, 422)


if __name__ == "__main__":
    unittest.main()
