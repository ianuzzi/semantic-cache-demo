import os
import json
import boto3
import psycopg2


def lambda_handler(event, context):
    secret_arn = os.environ["DB_SECRET_ARN"]
    secrets = boto3.client("secretsmanager")
    secret_value = json.loads(
        secrets.get_secret_value(SecretId=secret_arn)["SecretString"]
    )

    conn = psycopg2.connect(
        host=os.environ["DB_ENDPOINT"],
        port=5432,
        dbname=os.environ["DB_NAME"],
        user=secret_value["username"],
        password=secret_value["password"],
        connect_timeout=10,
    )
    conn.autocommit = True
    cur = conn.cursor()

    cur.execute("CREATE EXTENSION IF NOT EXISTS vector;")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS cache_entries (
            id BIGSERIAL PRIMARY KEY,
            query_text TEXT NOT NULL,
            query_embedding vector(1024) NOT NULL,
            response_text TEXT NOT NULL,
            created_at TIMESTAMPTZ DEFAULT now(),
            hit_count INTEGER DEFAULT 0
        );
    """)
    cur.execute("""
        CREATE INDEX IF NOT EXISTS cache_entries_embedding_idx
            ON cache_entries
            USING ivfflat (query_embedding vector_cosine_ops)
            WITH (lists = 100);
    """)

    if event.get("clear_cache"):
        cur.execute("TRUNCATE cache_entries RESTART IDENTITY;")
        message = "Schema ready and cache cleared."
    else:
        message = "Schema ready."

    cur.close()
    conn.close()

    return {"statusCode": 200, "body": json.dumps({"message": message})}
