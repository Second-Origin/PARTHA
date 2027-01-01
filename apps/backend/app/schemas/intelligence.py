"""Versioned Repository Intelligence snapshot query responses (#92)."""

from datetime import datetime
from typing import Literal

from pydantic import Field

from app.schemas.base import CamelModel


FactKind = Literal["node", "edge", "observation"]
SchemaVersion = Literal["ri.v1"]


class RiEvidenceResponse(CamelModel):
    schema_version: SchemaVersion
    fact_kind: FactKind
    fact_id: str
    path: str
    start_line: int
    end_line: int
    granularity: Literal["span", "file"]
    extractor: str
    extractor_version: str


class RiNodeResponse(CamelModel):
    stable_key: str
    node_kind: str
    name: str | None = None
    language: str | None = None
    truth_class: Literal["observed"]
    properties: dict | None = None
    evidence: list[RiEvidenceResponse] = Field(default_factory=list)


class RiEdgeResponse(CamelModel):
    edge_id: str
    subject_kind: str
    subject_key: str
    predicate: str
    object_kind: str
    object_key: str
    truth_class: Literal["resolved"]
    producer: str
    producer_version: str
    evidence: list[RiEvidenceResponse] = Field(default_factory=list)
    derived_from: list[dict[str, str]] = Field(default_factory=list)


class RiAssertionResponse(CamelModel):
    assertion_id: str
    subject_kind: str
    subject_key: str
    predicate: str
    value: dict
    truth_class: Literal["inferred"]
    producer: str
    producer_version: str
    derived_from: list[dict[str, str]] = Field(default_factory=list)


class RiPathResponse(CamelModel):
    path: str
    node: RiNodeResponse


class RiPagination(CamelModel):
    offset: int
    limit: int
    total: int


class RiSnapshotMetadataResponse(CamelModel):
    schema_version: SchemaVersion
    snapshot_id: str
    repository_id: str
    revision_kind: Literal["git", "upload"]
    revision_value: str
    revision_ref: str | None = None
    state: Literal["completed"]
    producer_version_set: list[str]
    producer_set_hash: str
    config_hash: str
    canonical_graph_hash: str
    created_at: datetime
    updated_at: datetime
    sealed_at: datetime


class RiSymbolsResponse(CamelModel):
    schema_version: SchemaVersion
    data: list[RiNodeResponse]
    pagination: RiPagination


class RiNeighboursResponse(CamelModel):
    schema_version: SchemaVersion
    node_key: str
    data: list[RiEdgeResponse]
    pagination: RiPagination


class RiImpactStepResponse(CamelModel):
    """A reached node and the stored edge that proves the traversal hop."""

    depth: int = Field(ge=1)
    node_key: str
    via: RiEdgeResponse


class RiImpactDirectionResponse(CamelModel):
    """One bounded traversal direction.

    ``limit_reached`` means the response omitted further reachable nodes at the
    requested depth rather than claiming that the listed nodes are exhaustive.
    """

    data: list[RiImpactStepResponse]
    limit_reached: bool


class RiImpactResponse(CamelModel):
    schema_version: SchemaVersion
    node_key: str
    depth: int = Field(ge=1)
    dependents: RiImpactDirectionResponse
    dependencies: RiImpactDirectionResponse


class RiReferencesResponse(CamelModel):
    schema_version: SchemaVersion
    data: list[RiEdgeResponse]
    pagination: RiPagination


class RiAssertionsResponse(CamelModel):
    schema_version: SchemaVersion
    data: list[RiAssertionResponse]
    pagination: RiPagination


class RiPathsResponse(CamelModel):
    schema_version: SchemaVersion
    data: list[RiPathResponse]
    pagination: RiPagination


class RiEvidenceResponsePage(CamelModel):
    schema_version: SchemaVersion
    data: list[RiEvidenceResponse]
    pagination: RiPagination


# ---------------------------------------------------------------------------
# Cross-revision comparison (#219)

NodeChangeKind = Literal["added", "removed", "unchanged", "modified", "moved", "renamed", "moved_and_renamed"]
EdgeChangeKind = Literal["added", "removed", "unchanged"]
CorrespondenceMethod = Literal["exact_key", "qualified_name", "path_basename", "neighbourhood"]
CorrespondenceStatus = Literal["matched", "ambiguous"]
#: Whether a relationship difference can be read as a change to the repository.
#: ``producer_change`` means an extractor present on only one side produced it,
#: and ``undetermined`` means the evidence does not support either reading.
ChangeAttribution = Literal["code", "producer_change", "undetermined"]


class RiCorrespondenceLinkResponse(CamelModel):
    node_kind: str
    from_key: str
    to_key: str
    #: The rule that proved this link. There is no confidence score: a match is
    #: justified by a stated method or it is not reported as a match.
    method: CorrespondenceMethod
    status: CorrespondenceStatus
    #: Only populated for an ambiguous link: the candidates the evidence could
    #: not separate.
    rivals: list[str] = Field(default_factory=list)


class RiCorrespondenceSummaryResponse(CamelModel):
    matched: int
    ambiguous: int
    unmatched_from: int
    unmatched_to: int
    #: Matched links by the method that proved them.
    methods: dict[str, int] = Field(default_factory=dict)


class RiComparabilityResponse(CamelModel):
    """Whether the two snapshots were produced the same way.

    When either flag is true, part of the difference is attributable to the
    extraction rather than to the repository.
    """

    producers_differ: bool
    config_differs: bool
    comparable_without_caveat: bool


class RiNodeChangeResponse(CamelModel):
    node_kind: str
    change: NodeChangeKind
    from_key: str | None = None
    to_key: str | None = None
    #: Empty for a pure addition or removal, where no correspondence was needed.
    method: str = ""
    changed_fields: list[str] = Field(default_factory=list)


class RiEdgeChangeResponse(CamelModel):
    change: EdgeChangeKind
    predicate: str
    #: Endpoints are reported in the newer snapshot's key space, so a
    #: relationship that survived a move reads as unchanged.
    subject_key: str
    object_key: str
    producer: str = ""
    attributable_to: ChangeAttribution
    #: The original endpoints, when they were projected through a
    #: correspondence, so the older triple stays inspectable.
    from_subject_key: str | None = None
    from_object_key: str | None = None


class RiDeltaResponse(CamelModel):
    schema_version: SchemaVersion
    from_snapshot_id: str
    to_snapshot_id: str
    from_revision: str
    to_revision: str
    comparability: RiComparabilityResponse
    correspondence: RiCorrespondenceSummaryResponse
    #: Links the evidence could not decide, reported rather than guessed. Their
    #: endpoints also appear as a removal and an addition.
    ambiguous: list[RiCorrespondenceLinkResponse] = Field(default_factory=list)
    nodes: list[RiNodeChangeResponse] = Field(default_factory=list)
    edges: list[RiEdgeChangeResponse] = Field(default_factory=list)
    #: Counts are computed over every change, including any the caps truncated.
    node_counts: dict[str, int] = Field(default_factory=dict)
    edge_counts: dict[str, int] = Field(default_factory=dict)
    node_total: int
    edge_total: int
    node_limit_reached: bool
    edge_limit_reached: bool
