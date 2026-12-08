# WP-EVT-001 focused current-main contract tests

Exact source main: aa9d138bd633513f78edf52383814e0136603ef3.

Command:
uv run --project ci --locked pytest -c ci/pyproject.toml ci/tests/test_contract_registry.py ci/tests/test_contract_schema_references.py ci/tests/test_contract_compatibility.py ci/tests/test_contract_version_policy.py ci/tests/test_contract_subject_bindings.py ci/tests/test_contract_stream_catalog.py ci/tests/test_contract_publisher_permissions.py -q

Result: 286 passed in 3.37 seconds.

These are registry, schema, compatibility/versioning, subject/catalog and pure publisher-permission tests. Async subject examples are synthetic test inputs. This run did not use NATS/JetStream, install broker ACLs, bind runtime service identities or claim integrated producer/consumer acceptance.
