import os
import json
import time
import boto3
import psycopg2
from psycopg2.extras import RealDictCursor


# Initialize clients at module level so they reuse connections across warm invocations.
bedrock = boto3.client("bedrock-runtime")
secrets = boto3.client("secretsmanager")

# Cache the DB credentials and connection across invocations.
_db_conn = None
_db_creds = None


def get_db_connection():
    """Reuse a single connection across warm Lambda invocations."""
    global _db_conn, _db_creds

    if _db_creds is None:
        secret_value = secrets.get_secret_value(SecretId=os.environ["DB_SECRET_ARN"])
        _db_creds = json.loads(secret_value["SecretString"])

    if _db_conn is None or _db_conn.closed:
        _db_conn = psycopg2.connect(
            host=os.environ["DB_ENDPOINT"],
            port=5432,
            dbname=os.environ["DB_NAME"],
            user=_db_creds["username"],
            password=_db_creds["password"],
            connect_timeout=10,
        )
        _db_conn.autocommit = True

    return _db_conn


def embed_query(text):
    """Call Titan Embed v2 and return the embedding vector."""
    response = bedrock.invoke_model(
        modelId="amazon.titan-embed-text-v2:0",
        body=json.dumps({"inputText": text}),
    )
    body = json.loads(response["body"].read())
    return body["embedding"]


def find_similar_cached(conn, embedding, threshold):
    """Look up the nearest cached entry. Return (response_text, similarity) or None."""
    cur = conn.cursor(cursor_factory=RealDictCursor)
    cur.execute(
        """
        SELECT
            id,
            response_text,
            1 - (query_embedding <=> %s::vector) AS similarity
        FROM cache_entries
        ORDER BY query_embedding <=> %s::vector
        LIMIT 1
        """,
        (embedding, embedding),
    )
    row = cur.fetchone()
    cur.close()

    if row is None or row["similarity"] < threshold:
        return None

    # Bump the hit counter for analytics.
    cur = conn.cursor()
    cur.execute(
        "UPDATE cache_entries SET hit_count = hit_count + 1 WHERE id = %s",
        (row["id"],),
    )
    cur.close()

    return row["response_text"], row["similarity"]


def call_nova(query):
    """Call Nova Pro via the Converse API."""
    response = bedrock.converse(
        modelId="amazon.nova-pro-v1:0",
        messages=[{"role": "user", "content": [{"text": query}]}],
        inferenceConfig={"maxTokens": 1024, "temperature": 0.7},
    )
    return response["output"]["message"]["content"][0]["text"]


def store_in_cache(conn, query, embedding, response):
    """Insert a new cache entry."""
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO cache_entries (query_text, query_embedding, response_text)
        VALUES (%s, %s::vector, %s)
        """,
        (query, embedding, response),
    )
    cur.close()


def lambda_handler(event, context):
    start = time.time()

    # Parse the request. API Gateway proxy integration wraps the body as a string.
    body = json.loads(event.get("body") or "{}")
    query = body.get("query", "").strip()

    if not query:
        return {
            "statusCode": 400,
            "body": json.dumps({"error": "Missing 'query' field"}),
        }

    threshold = float(os.environ.get("SIMILARITY_THRESHOLD", "0.95"))

    # Embed the query.
    embedding = embed_query(query)

    # Check the cache.
    conn = get_db_connection()
    cached = find_similar_cached(conn, embedding, threshold)

    if cached is not None:
        response_text, similarity = cached
        latency_ms = int((time.time() - start) * 1000)
        return {
            "statusCode": 200,
            "body": json.dumps({
                "response": response_text,
                "cache_hit": True,
                "similarity": round(similarity, 4),
                "latency_ms": latency_ms,
            }),
        }

    # Miss. Call Nova and cache the response.
    response_text = call_nova(query)
    store_in_cache(conn, query, embedding, response_text)
    latency_ms = int((time.time() - start) * 1000)

    return {
        "statusCode": 200,
        "body": json.dumps({
            "response": response_text,
            "cache_hit": False,
            "latency_ms": latency_ms,
        }),
    }
