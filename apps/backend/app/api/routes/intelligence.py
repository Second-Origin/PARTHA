"""Read-only API for immutable, owner-scoped Repository Intelligence snapshots."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_current_user, get_snapshot_query_service
from app.api.openapi import documented_responses
from app.intelligence.query_service import (
    DELTA_MAX_CHANGES_PER_COLLECTION,
    IMPACT_MAX_DEPTH,
    SnapshotDelta,
    SnapshotQueryService,
)
from app.schemas.intelligence import (
    RiAssertionResponse,
    RiAssertionsResponse,
    RiComparabilityResponse,
    RiCorrespondenceLinkResponse,
    RiCorrespondenceSummaryResponse,
    RiDeltaResponse,
    RiEdgeChangeResponse,
    RiEdgeResponse,
    RiNodeChangeResponse,
    RiEvidenceResponse,
    RiEvidenceResponsePage,
    RiImpactDirectionResponse,
    RiImpactResponse,
    RiImpactStepResponse,
    RiNeighboursResponse,
    RiNodeResponse,
    RiPagination,
    RiPathResponse,
    RiPathsResponse,
    RiReferencesResponse,
    RiSnapshotMetadataResponse,
    RiSymbolsResponse,
)

router = APIRouter(
    prefix="/intelligence/v1/snapshots",
    tags=["repository-intelligence"],
    dependencies=[Depends(get_current_user)],
)

_DEFAULT_LIMIT = 50
_MAX_LIMIT = 100
PaginationOffset = Annotated[int, Query(ge=0, description="Zero-based deterministic result offset.")]
PaginationLimit = Annotated[int, Query(ge=1, le=_MAX_LIMIT, description="Maximum 100 results per page.")]
ImpactDepth = Annotated[
    int,
    Query(
        ge=1,
        le=IMPACT_MAX_DEPTH,
        description=f"Directed import/dependency traversal depth (1-{IMPACT_MAX_DEPTH}).",
    ),
]


def _metadata(snapshot) -> RiSnapshotMetadataResponse:
    return RiSnapshotMetadataResponse(
        schema_version=snapshot.schema_version,
        snapshot_id=snapshot.snapshot_id,
        repository_id=snapshot.repository_id,
        revision_kind=snapshot.revision_kind,
        revision_value=snapshot.revision_value,
        revision_ref=snapshot.revision_ref,
        state="completed",
        producer_version_set=snapshot.producer_version_set,
        producer_set_hash=snapshot.producer_set_hash,
        config_hash=snapshot.config_hash,
        canonical_graph_hash=snapshot.canonical_graph_hash,
        created_at=snapshot.created_at,
        updated_at=snapshot.updated_at,
        sealed_at=snapshot.sealed_at,
    )


def _evidence(snapshot, item, *, fact_kind: str, fact_id: str) -> RiEvidenceResponse:
    return RiEvidenceResponse(
        schema_version=snapshot.schema_version,
        fact_kind=fact_kind,
        fact_id=fact_id,
        path=item.path,
        start_line=item.start_line,
        end_line=item.end_line,
        granularity=item.granularity,
        extractor=item.extractor,
        extractor_version=item.extractor_version,
    )


def _node(snapshot, node, evidence) -> RiNodeResponse:
    return RiNodeResponse(
        stable_key=node.stable_key,
        node_kind=node.node_kind,
        name=node.name,
        language=node.language,
        truth_class=node.truth_class,
        properties=node.properties,
        evidence=[
            _evidence(snapshot, item, fact_kind="node", fact_id=node.stable_key) for item in evidence.get(node.id, [])
        ],
    )


def _edge(snapshot, edge, evidence, derivations) -> RiEdgeResponse:
    return RiEdgeResponse(
        edge_id=edge.edge_id,
        subject_kind=edge.subject_kind,
        subject_key=edge.subject_key,
        predicate=edge.predicate,
        object_kind=edge.object_kind,
        object_key=edge.object_key,
        truth_class=edge.truth_class,
        producer=edge.producer,
        producer_version=edge.producer_version,
        evidence=[
            _evidence(snapshot, item, fact_kind="edge", fact_id=edge.edge_id) for item in evidence.get(edge.id, [])
        ],
        derived_from=[{"kind": item.ref_kind, "identity": item.ref_identity} for item in derivations.get(edge.id, [])],
    )


def _assertion(assertion, derivations) -> RiAssertionResponse:
    return RiAssertionResponse(
        assertion_id=assertion.assertion_id,
        subject_kind=assertion.subject_kind,
        subject_key=assertion.subject_key,
        predicate=assertion.predicate,
        value=assertion.value,
        truth_class=assertion.truth_class,
        producer=assertion.producer,
        producer_version=assertion.producer_version,
        derived_from=[
            {"kind": item.ref_kind, "identity": item.ref_identity} for item in derivations.get(assertion.id, [])
        ],
    )


def _pagination(offset: int, limit: int, total: int) -> RiPagination:
    return RiPagination(offset=offset, limit=limit, total=total)


def _impact_direction(snapshot, direction, evidence, derivations) -> RiImpactDirectionResponse:
    return RiImpactDirectionResponse(
        data=[
            RiImpactStepResponse(
                depth=step.depth,
                node_key=step.node_key,
                via=_edge(snapshot, step.edge, evidence, derivations),
            )
            for step in direction.steps
        ],
        limit_reached=direction.limit_reached,
    )


@router.get(
    "/{snapshot_id}",
    response_model=RiSnapshotMetadataResponse,
    responses=documented_responses(
        200, "Sealed ri.v1 snapshot metadata.", {"schemaVersion": "ri.v1"}, 401, 404, 422, 429, 500
    ),
)
def get_snapshot(
    snapshot_id: str, service: SnapshotQueryService = Depends(get_snapshot_query_service)
) -> RiSnapshotMetadataResponse:
    return _metadata(service.metadata(snapshot_id))


@router.get(
    "/{snapshot_id}/symbols",
    response_model=RiSymbolsResponse,
    responses=documented_responses(
        200,
        "Observed symbol nodes with stored evidence.",
        {"schemaVersion": "ri.v1", "data": [], "pagination": {"offset": 0, "limit": 50, "total": 0}},
        401,
        404,
        422,
        429,
        500,
    ),
)
def list_symbols(
    snapshot_id: str,
    service: SnapshotQueryService = Depends(get_snapshot_query_service),
    offset: PaginationOffset = 0,
    limit: PaginationLimit = _DEFAULT_LIMIT,
) -> RiSymbolsResponse:
    snapshot, nodes, total = service.symbols(snapshot_id, offset=offset, limit=limit)
    evidence = service.evidence_for_nodes(snapshot, nodes)
    return RiSymbolsResponse(
        schema_version=snapshot.schema_version,
        data=[_node(snapshot, node, evidence) for node in nodes],
        pagination=_pagination(offset, limit, total),
    )


@router.get(
    "/{snapshot_id}/neighbours",
    response_model=RiNeighboursResponse,
    responses=documented_responses(
        200,
        "Stored resolved edges incident to a node.",
        {
            "schemaVersion": "ri.v1",
            "nodeKey": "repo:root",
            "data": [],
            "pagination": {"offset": 0, "limit": 50, "total": 0},
        },
        401,
        404,
        422,
        429,
        500,
    ),
)
def list_neighbours(
    snapshot_id: str,
    node_key: Annotated[str, Query(alias="nodeKey", min_length=1, max_length=1024)],
    service: SnapshotQueryService = Depends(get_snapshot_query_service),
    offset: PaginationOffset = 0,
    limit: PaginationLimit = _DEFAULT_LIMIT,
) -> RiNeighboursResponse:
    snapshot, edges, total = service.neighbours(snapshot_id, node_key=node_key, offset=offset, limit=limit)
    evidence = service.evidence_for_edges(snapshot, edges)
    derivations = service.derivations_for_edges(snapshot, edges)
    return RiNeighboursResponse(
        schema_version=snapshot.schema_version,
        node_key=node_key,
        data=[_edge(snapshot, edge, evidence, derivations) for edge in edges],
        pagination=_pagination(offset, limit, total),
    )


@router.get(
    "/{snapshot_id}/impact",
    response_model=RiImpactResponse,
    responses=documented_responses(
        200,
        "Bounded, provenance-backed dependents and dependencies over stored import/dependency edges.",
        {
            "schemaVersion": "ri.v1",
            "nodeKey": "file:src/api.py",
            "depth": 1,
            "dependents": {"data": [], "limitReached": False},
            "dependencies": {"data": [], "limitReached": False},
        },
        401,
        404,
        422,
        429,
        500,
    ),
)
def get_impact(
    snapshot_id: str,
    node_key: Annotated[str, Query(alias="nodeKey", min_length=1, max_length=1024)],
    service: SnapshotQueryService = Depends(get_snapshot_query_service),
    depth: ImpactDepth = 1,
) -> RiImpactResponse:
    impact = service.impact(snapshot_id, node_key=node_key, depth=depth)
    edges = [step.edge for direction in (impact.dependents, impact.dependencies) for step in direction.steps]
    evidence = service.evidence_for_edges(impact.snapshot, edges)
    derivations = service.derivations_for_edges(impact.snapshot, edges)
    return RiImpactResponse(
        schema_version=impact.snapshot.schema_version,
        node_key=impact.node_key,
        depth=impact.depth,
        dependents=_impact_direction(impact.snapshot, impact.dependents, evidence, derivations),
        dependencies=_impact_direction(impact.snapshot, impact.dependencies, evidence, derivations),
    )


def _delta_response(result: SnapshotDelta) -> RiDeltaResponse:
    delta = result.delta
    cap = DELTA_MAX_CHANGES_PER_COLLECTION
    links = delta.correspondence
    return RiDeltaResponse(
        schema_version=result.to_snapshot.schema_version,
        from_snapshot_id=result.from_snapshot.snapshot_id,
        to_snapshot_id=result.to_snapshot.snapshot_id,
        from_revision=result.from_snapshot.revision_value,
        to_revision=result.to_snapshot.revision_value,
        comparability=RiComparabilityResponse(
            producers_differ=delta.producers.producers_differ,
            config_differs=delta.producers.config_differs,
            comparable_without_caveat=delta.producers.comparable_without_caveat,
        ),
        correspondence=RiCorrespondenceSummaryResponse(
            matched=len(links.matched),
            ambiguous=len(links.ambiguous),
            unmatched_from=len(links.unmatched_from),
            unmatched_to=len(links.unmatched_to),
            methods=links.method_counts(),
        ),
        ambiguous=[
            RiCorrespondenceLinkResponse(
                node_kind=link.node_kind,
                from_key=link.from_key,
                to_key=link.to_key,
                method=link.method,
                status=link.status,
                rivals=list(link.rivals),
            )
            for link in links.ambiguous[:cap]
        ],
        nodes=[
            RiNodeChangeResponse(
                node_kind=change.node_kind,
                change=change.change,
                from_key=change.from_key,
                to_key=change.to_key,
                method=change.method,
                changed_fields=list(change.changed_fields),
            )
            for change in delta.nodes[:cap]
        ],
        edges=[
            RiEdgeChangeResponse(
                change=change.change,
                predicate=change.predicate,
                subject_key=change.subject_key,
                object_key=change.object_key,
                producer=change.producer,
                attributable_to=change.attributable_to,
                from_subject_key=change.from_subject_key,
                from_object_key=change.from_object_key,
            )
            for change in delta.edges[:cap]
        ],
        node_counts=delta.node_counts(),
        edge_counts=delta.edge_counts(),
        node_total=result.node_total,
        edge_total=result.edge_total,
        node_limit_reached=result.node_limit_reached,
        edge_limit_reached=result.edge_limit_reached,
    )


@router.get(
    "/{snapshot_id}/delta",
    response_model=RiDeltaResponse,
    responses=documented_responses(
        200,
        "Structural delta between two sealed snapshots of one repository, with "
        "entity correspondence and code-versus-producer attribution.",
        {
            "schemaVersion": "ri.v1",
            "fromSnapshotId": "snap_older",
            "toSnapshotId": "snap_newer",
            "fromRevision": "sha256:" + "a" * 8,
            "toRevision": "sha256:" + "b" * 8,
            "comparability": {
                "producersDiffer": False,
                "configDiffers": False,
                "comparableWithoutCaveat": True,
            },
            "correspondence": {
                "matched": 2,
                "ambiguous": 0,
                "unmatchedFrom": 0,
                "unmatchedTo": 0,
                "methods": {"exact_key": 1, "path_basename": 1},
            },
            "ambiguous": [],
            "nodes": [
                {
                    "nodeKind": "file",
                    "change": "moved",
                    "fromKey": "file:main.py",
                    "toKey": "file:app/main.py",
                    "method": "path_basename",
                    "changedFields": [],
                }
            ],
            "edges": [],
            "nodeCounts": {"moved": 1},
            "edgeCounts": {},
            "nodeTotal": 1,
            "edgeTotal": 0,
            "nodeLimitReached": False,
            "edgeLimitReached": False,
        },
        401,
        404,
        422,
        429,
        500,
    ),
)
def get_delta(
    snapshot_id: str,
    to_snapshot_id: Annotated[
        str,
        Query(
            alias="toSnapshotId",
            min_length=1,
            max_length=48,
            description="The newer sealed snapshot to compare against, in the same repository.",
        ),
    ],
    service: SnapshotQueryService = Depends(get_snapshot_query_service),
) -> RiDeltaResponse:
    return _delta_response(service.delta(snapshot_id, to_snapshot_id))


@router.get(
    "/{snapshot_id}/references",
    response_model=RiReferencesResponse,
    responses=documented_responses(
        200,
        "Stored resolved relationship facts only.",
        {"schemaVersion": "ri.v1", "data": [], "pagination": {"offset": 0, "limit": 50, "total": 0}},
        401,
        404,
        422,
        429,
        500,
    ),
)
def list_references(
    snapshot_id: str,
    service: SnapshotQueryService = Depends(get_snapshot_query_service),
    offset: PaginationOffset = 0,
    limit: PaginationLimit = _DEFAULT_LIMIT,
) -> RiReferencesResponse:
    snapshot, edges, total = service.references(snapshot_id, offset=offset, limit=limit)
    evidence = service.evidence_for_edges(snapshot, edges)
    derivations = service.derivations_for_edges(snapshot, edges)
    return RiReferencesResponse(
        schema_version=snapshot.schema_version,
        data=[_edge(snapshot, edge, evidence, derivations) for edge in edges],
        pagination=_pagination(offset, limit, total),
    )


@router.get(
    "/{snapshot_id}/assertions",
    response_model=RiAssertionsResponse,
    responses=documented_responses(
        200,
        "Stored inferred assertions with their derivations.",
        {"schemaVersion": "ri.v1", "data": [], "pagination": {"offset": 0, "limit": 50, "total": 0}},
        401,
        404,
        422,
        429,
        500,
    ),
)
def list_assertions(
    snapshot_id: str,
    service: SnapshotQueryService = Depends(get_snapshot_query_service),
    offset: PaginationOffset = 0,
    limit: PaginationLimit = _DEFAULT_LIMIT,
) -> RiAssertionsResponse:
    snapshot, assertions, total = service.assertions(snapshot_id, offset=offset, limit=limit)
    derivations = service.derivations_for_assertions(snapshot, assertions)
    return RiAssertionsResponse(
        schema_version=snapshot.schema_version,
        data=[_assertion(assertion, derivations) for assertion in assertions],
        pagination=_pagination(offset, limit, total),
    )


@router.get(
    "/{snapshot_id}/paths",
    response_model=RiPathsResponse,
    responses=documented_responses(
        200,
        "Stored file facts with provenance.",
        {"schemaVersion": "ri.v1", "data": [], "pagination": {"offset": 0, "limit": 50, "total": 0}},
        401,
        404,
        422,
        429,
        500,
    ),
)
def list_paths(
    snapshot_id: str,
    service: SnapshotQueryService = Depends(get_snapshot_query_service),
    offset: PaginationOffset = 0,
    limit: PaginationLimit = _DEFAULT_LIMIT,
) -> RiPathsResponse:
    snapshot, nodes, total = service.paths(snapshot_id, offset=offset, limit=limit)
    evidence = service.evidence_for_nodes(snapshot, nodes)
    return RiPathsResponse(
        schema_version=snapshot.schema_version,
        data=[
            RiPathResponse(path=node.stable_key.removeprefix("file:"), node=_node(snapshot, node, evidence))
            for node in nodes
        ],
        pagination=_pagination(offset, limit, total),
    )


@router.get(
    "/{snapshot_id}/evidence",
    response_model=RiEvidenceResponsePage,
    responses=documented_responses(
        200,
        "Stored evidence spans only.",
        {"schemaVersion": "ri.v1", "data": [], "pagination": {"offset": 0, "limit": 50, "total": 0}},
        401,
        404,
        422,
        429,
        500,
    ),
)
def list_evidence(
    snapshot_id: str,
    service: SnapshotQueryService = Depends(get_snapshot_query_service),
    offset: PaginationOffset = 0,
    limit: PaginationLimit = _DEFAULT_LIMIT,
) -> RiEvidenceResponsePage:
    snapshot, rows, total = service.evidence(snapshot_id, offset=offset, limit=limit)
    identities = service.fact_identity_for_evidence(snapshot, rows)
    data = []
    for item in rows:
        if item.node_ref is not None:
            fact_kind, parent_id = "node", item.node_ref
        elif item.edge_ref is not None:
            fact_kind, parent_id = "edge", item.edge_ref
        else:
            fact_kind, parent_id = "observation", item.observation_ref
        fact_id = identities[(fact_kind, parent_id)]
        data.append(_evidence(snapshot, item, fact_kind=fact_kind, fact_id=fact_id))
    return RiEvidenceResponsePage(
        schema_version=snapshot.schema_version, data=data, pagination=_pagination(offset, limit, total)
    )
