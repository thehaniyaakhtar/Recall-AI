import os

from dotenv import load_dotenv
from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PointIdsList,
    PointStruct,
    VectorParams,
)

load_dotenv()

QDRANT_URL = os.getenv("QDRANT_URL")
QDRANT_API_KEY = os.getenv("QDRANT_API_KEY")

if QDRANT_URL:
    client = QdrantClient(url=QDRANT_URL, api_key=QDRANT_API_KEY)
else:
    client = QdrantClient(location=":memory:")

COLLECTION_NAME = "memories"


def create_collection():
    collections = client.get_collections().collections
    existing_names = [collection.name for collection in collections]

    if COLLECTION_NAME not in existing_names:
        client.create_collection(
            collection_name=COLLECTION_NAME,
            vectors_config=VectorParams(
                size=384,
                distance=Distance.COSINE,
            ),
        )
        print("Collection created!")
    else:
        print("Collection already exists")


def store_memory_vector(memory_id, embedding, user_id=None):
    payload = {"memory_id": memory_id}
    if user_id is not None:
        payload["user_id"] = user_id

    client.upsert(
        collection_name=COLLECTION_NAME,
        points=[
            PointStruct(
                id=memory_id,
                vector=embedding,
                payload=payload,
            )
        ],
    )


def existing_vector_ids(memory_ids):
    points = client.retrieve(
        collection_name=COLLECTION_NAME,
        ids=memory_ids,
        with_payload=False,
    )
    return {point.id for point in points}


def delete_memory_vector(memory_id):
    client.delete(
        collection_name=COLLECTION_NAME,
        points_selector=PointIdsList(points=[memory_id]),
    )


def search_memory_vectors(query_embedding, limit=5, user_id=None):
    query_args = {
        "collection_name": COLLECTION_NAME,
        "query": query_embedding,
        "limit": limit,
    }

    if user_id is not None:
        query_args["query_filter"] = Filter(
            must=[
                FieldCondition(
                    key="user_id",
                    match=MatchValue(value=user_id),
                )
            ]
        )

    results = client.query_points(**query_args).points

    if user_id is not None and len(results) < limit:
        legacy_results = client.query_points(
            collection_name=COLLECTION_NAME,
            query=query_embedding,
            limit=max(limit * 10, limit),
        ).points
        existing_ids = {point.id for point in results}
        results.extend(
            point
            for point in legacy_results
            if point.id not in existing_ids
            and point.payload
            and point.payload.get("user_id") is None
        )

    return results[:limit]


create_collection()