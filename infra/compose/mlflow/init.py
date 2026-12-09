"""WP-PLAT-003 — idempotent MLflow prerequisites, run by the one-shot mlflow-init job.

Creates the artifact bucket on SeaweedFS when it is missing. Only this job holds the
S3 admin identity (bucket creation); the MLflow server itself uses the bucket-scoped
`cap-mlflow` identity. The `mlflow` database and its own `cap_mlflow` role come from
the postgres-identities job (WP-SEC-002), so this job needs no PostgreSQL credential.
"""

from __future__ import annotations

import os

import boto3
from botocore.exceptions import ClientError


def ensure_bucket() -> None:
    bucket = os.environ["CAP_MLFLOW_BUCKET"]
    s3 = boto3.client(
        "s3",
        endpoint_url=os.environ["MLFLOW_S3_ENDPOINT_URL"],
        aws_access_key_id=os.environ["CAP_S3_ADMIN_ACCESS_KEY"],
        aws_secret_access_key=os.environ["CAP_S3_ADMIN_SECRET_KEY"],
        region_name="us-east-1",
    )
    try:
        s3.head_bucket(Bucket=bucket)
        print(f"bucket {bucket} exists")
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") not in {
            "404",
            "NoSuchBucket",
            "NotFound",
        }:
            raise
        s3.create_bucket(Bucket=bucket)
        print(f"bucket {bucket} created")


if __name__ == "__main__":
    ensure_bucket()
