"""API coverage for the cross-revision snapshot comparison boundary (#219)."""

from hashlib import sha256
from uuid import uuid4

PRODUCERS = ["inventory@1.0.0", "resolver@1.0.0"]


def _commit(seed: str) -> str:
    """A valid git commit identity for a test seed.

    Git revisions must be exactly 40 lowercase hex characters, so the seed is
    hashed rather than repeated.
    """

    return sha256(seed.encode()).hexdigest()[:40]


def _import_revision(owner_id: str, *, repo: str, seed: str, standalone: bool = False) -> str:
    """Register one GitHub import, allocated into its own lineage by ``repo``.

    A ``repositories`` row is pinned to a single revision, so two revisions of
    one codebase are two rows grouped by a lineage -- which is what makes them
    comparable. ``standalone`` takes the unlineaged branch instead, the way an
    upload or an unresolved ref does.
    """

    from app.core.database import SessionLocal
    from app.models.repository import RepositoryRecord
    from app.repositories.repository_repository import RepositoryRepository

    db = SessionLocal()
    try:
        repository_id = str(uuid4())
        record = RepositoryRecord(
            id=repository_id,
            owner_id=owner_id,
            name=repo,
            source="github",
            source_url=f"https://github.com/acme/{repo}",
            branch="refs/heads/main",
            revision_kind="git",
            revision_value=_commit(seed),
            revision_ref="refs/heads/main",
            local_path=f"/definitely/inaccessible/{repository_id}",
            status="completed",
            file_tree=[],
        )
        RepositoryRepository(db).add_with_lineage(
            record,
            owner_id=owner_id,
            canonical_source_key=None if standalone else f"github.com/acme/{repo}",
            canonical_branch=None if standalone else "refs/heads/main",
            display_name=repo,
        )
        db.commit()
        return repository_id
    finally:
        db.close()


def _seal_revision(
    repository_id: str,
    *,
    seed: str,
    file_path: str,
    producers: list[str] | None = None,
    dependency: str = "dep:pypi:fastapi",
) -> str:
    """Seal one revision holding a repository root, one file, and one import.

    The file path is the only thing that varies between revisions in these
    tests, which is what makes a move observable without anything else moving
    with it.
    """

    from app.core.database import SessionLocal
    from app.intelligence.snapshot_store import Evidence, Revision, SnapshotStore, observation_ref

    db = SessionLocal()
    try:
        store = SnapshotStore(db)
        snapshot = store.begin(
            repository_id=repository_id,
            revision=Revision("git", _commit(seed), "refs/heads/main"),
            producer_version_set=producers or PRODUCERS,
        )

        def evidence(path: str, line: int, producer: str = "inventory") -> Evidence:
            return Evidence(path, line, line, producer, "1.0.0", logical_line_count=40)

        store.add_node(snapshot, node_kind="repository", stable_key="repo:root", evidence=[evidence("README.md", 1)])
        store.add_node(
            snapshot,
            node_kind="file",
            stable_key=f"file:{file_path}",
            name=file_path.rpartition("/")[2],
            language="python",
            evidence=[evidence(file_path, 1)],
        )
        store.add_node(
            snapshot,
            node_kind="dependency",
            stable_key=dependency,
            name=dependency.rpartition(":")[2],
            evidence=[evidence("requirements.txt", 1)],
        )
        containment = store.add_observation(
            snapshot,
            observed_kind="contains",
            subject_kind="repository",
            subject_key="repo:root",
            referent_text=file_path,
            evidence=evidence(file_path, 1),
        )
        store.add_edge(
            snapshot,
            subject_kind="repository",
            subject_key="repo:root",
            predicate="contains",
            object_kind="file",
            object_key=f"file:{file_path}",
            producer="resolver",
            producer_version="1.0.0",
            evidence=[evidence(file_path, 1, "resolver")],
            derived_from=[observation_ref(containment.observation_id)],
        )
        observation = store.add_observation(
            snapshot,
            observed_kind="import",
            subject_kind="file",
            subject_key=f"file:{file_path}",
            referent_text="fastapi",
            evidence=evidence(file_path, 2),
        )
        store.add_edge(
            snapshot,
            subject_kind="file",
            subject_key=f"file:{file_path}",
            predicate="depends_on",
            object_kind="dependency",
            object_key=dependency,
            producer="resolver",
            producer_version="1.0.0",
            evidence=[evidence(file_path, 2, "resolver")],
            derived_from=[observation_ref(observation.observation_id)],
        )
        return store.seal(snapshot).snapshot_id
    finally:
        db.close()


def _revision_with_snapshot(
    owner_id: str,
    *,
    repo: str,
    seed: str,
    file_path: str,
    producers: list[str] | None = None,
    standalone: bool = False,
) -> str:
    """Register one revision and seal its snapshot, returning the snapshot id."""

    repository_id = _import_revision(owner_id, repo=repo, seed=seed, standalone=standalone)
    return _seal_revision(repository_id, seed=seed, file_path=file_path, producers=producers)


def test_delta_reports_a_move_and_keeps_the_relationships_that_survived_it(client, make_auth_headers):
    owner = make_auth_headers(f"delta-move-{uuid4().hex}@example.com")
    repo = f"move-{uuid4().hex[:8]}"
    before = _revision_with_snapshot(owner["user"]["id"], repo=repo, seed="r1", file_path="main.py")
    after = _revision_with_snapshot(owner["user"]["id"], repo=repo, seed="r2", file_path="app/main.py")

    response = client.get(
        f"/intelligence/v1/snapshots/{before}/delta?toSnapshotId={after}",
        headers=owner["headers"],
    )

    assert response.status_code == 200
    body = response.json()
    assert body["schemaVersion"] == "ri.v1"
    assert body["fromSnapshotId"] == before
    assert body["toSnapshotId"] == after
    assert body["fromRevision"] != body["toRevision"]

    # The file moved; nothing was added or removed.
    assert body["nodeCounts"] == {"moved": 1}
    moved = body["nodes"][0]
    assert moved["change"] == "moved"
    assert moved["fromKey"] == "file:main.py"
    assert moved["toKey"] == "file:app/main.py"
    assert moved["method"] == "path_basename"

    # Both relationships survive the move once endpoints are projected, so the
    # edge delta is empty rather than two removals and two additions.
    assert body["edgeCounts"] == {}
    assert body["edges"] == []

    # Same producers and config on both sides, so the comparison carries no caveat.
    assert body["comparability"] == {
        "producersDiffer": False,
        "configDiffers": False,
        "comparableWithoutCaveat": True,
    }
    assert body["correspondence"]["ambiguous"] == 0
    assert body["correspondence"]["methods"]["exact_key"] == 2
    assert body["correspondence"]["methods"]["path_basename"] == 1
    assert body["nodeLimitReached"] is False
    assert body["edgeLimitReached"] is False


def test_delta_of_a_snapshot_against_itself_is_empty(client, make_auth_headers):
    owner = make_auth_headers(f"delta-self-{uuid4().hex}@example.com")
    snapshot = _revision_with_snapshot(
        owner["user"]["id"], repo=f"self-{uuid4().hex[:8]}", seed="s1", file_path="main.py"
    )

    response = client.get(
        f"/intelligence/v1/snapshots/{snapshot}/delta?toSnapshotId={snapshot}",
        headers=owner["headers"],
    )

    assert response.status_code == 200
    body = response.json()
    assert body["nodes"] == []
    assert body["edges"] == []
    assert body["nodeCounts"] == {}
    assert body["correspondence"]["matched"] == 3
    assert body["correspondence"]["unmatchedFrom"] == 0


def test_delta_attributes_a_one_sided_producer_set_as_not_cleanly_comparable(client, make_auth_headers):
    owner = make_auth_headers(f"delta-producer-{uuid4().hex}@example.com")
    repo = f"producer-{uuid4().hex[:8]}"
    before = _revision_with_snapshot(owner["user"]["id"], repo=repo, seed="p1", file_path="main.py")
    # The newer revision ran an extractor that did not exist before, so part of
    # any difference is attributable to the tooling rather than the repository.
    after = _revision_with_snapshot(
        owner["user"]["id"],
        repo=repo,
        seed="p2",
        file_path="main.py",
        producers=[*PRODUCERS, "iac-extractor@1.0.0"],
    )

    response = client.get(
        f"/intelligence/v1/snapshots/{before}/delta?toSnapshotId={after}",
        headers=owner["headers"],
    )

    assert response.status_code == 200
    body = response.json()
    assert body["comparability"]["producersDiffer"] is True
    assert body["comparability"]["comparableWithoutCaveat"] is False


def test_delta_refuses_two_repositories_that_share_no_lineage(client, make_auth_headers):
    owner = make_auth_headers(f"delta-cross-{uuid4().hex}@example.com")
    left = _revision_with_snapshot(
        owner["user"]["id"], repo=f"cross-a-{uuid4().hex[:8]}", seed="c1", file_path="main.py"
    )
    right = _revision_with_snapshot(
        owner["user"]["id"], repo=f"cross-b-{uuid4().hex[:8]}", seed="c2", file_path="main.py"
    )

    response = client.get(
        f"/intelligence/v1/snapshots/{left}/delta?toSnapshotId={right}",
        headers=owner["headers"],
    )

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"


def test_delta_refuses_two_unlineaged_imports_even_of_the_same_source(client, make_auth_headers):
    # Two standalone imports have null lineages, and two nulls are not a
    # relationship. Without a lineage there is nothing asserting these are the
    # same codebase, so the comparison is refused rather than assumed.
    owner = make_auth_headers(f"delta-standalone-{uuid4().hex}@example.com")
    repo = f"standalone-{uuid4().hex[:8]}"
    left = _revision_with_snapshot(
        owner["user"]["id"], repo=repo, seed="u1", file_path="main.py", standalone=True
    )
    right = _revision_with_snapshot(
        owner["user"]["id"], repo=repo, seed="u2", file_path="app/main.py", standalone=True
    )

    response = client.get(
        f"/intelligence/v1/snapshots/{left}/delta?toSnapshotId={right}",
        headers=owner["headers"],
    )

    assert response.status_code == 422


def test_delta_is_owner_scoped_and_authenticated(client, make_auth_headers):
    alice = make_auth_headers(f"delta-alice-{uuid4().hex}@example.com")
    bob = make_auth_headers(f"delta-bob-{uuid4().hex}@example.com")
    repo = f"scope-{uuid4().hex[:8]}"
    before = _revision_with_snapshot(alice["user"]["id"], repo=repo, seed="o1", file_path="main.py")
    after = _revision_with_snapshot(alice["user"]["id"], repo=repo, seed="o2", file_path="app/main.py")
    path = f"/intelligence/v1/snapshots/{before}/delta?toSnapshotId={after}"

    assert client.get(path).status_code == 401

    # Another owner cannot tell Alice's snapshots from ones that do not exist.
    denied = client.get(path, headers=bob["headers"])
    missing = client.get(
        f"/intelligence/v1/snapshots/snap_missing/delta?toSnapshotId={after}",
        headers=bob["headers"],
    )
    assert denied.status_code == 404
    assert missing.status_code == 404
    assert denied.json()["code"] == missing.json()["code"] == "not_found"


def test_delta_rejects_a_missing_comparison_target(client, make_auth_headers):
    owner = make_auth_headers(f"delta-param-{uuid4().hex}@example.com")
    snapshot = _revision_with_snapshot(
        owner["user"]["id"], repo=f"param-{uuid4().hex[:8]}", seed="m1", file_path="main.py"
    )

    assert client.get(f"/intelligence/v1/snapshots/{snapshot}/delta", headers=owner["headers"]).status_code == 422
    unknown = client.get(
        f"/intelligence/v1/snapshots/{snapshot}/delta?toSnapshotId=snap_missing",
        headers=owner["headers"],
    )
    assert unknown.status_code == 404
