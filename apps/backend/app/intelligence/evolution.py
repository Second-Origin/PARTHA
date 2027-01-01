"""Cross-revision entity correspondence and structural graph delta (#219).

Two sealed ``ri.v1`` snapshots of the same repository can be compared only after
deciding *which entity in B is which entity in A*. Stable keys alone cannot
answer that: RFC §4.3 registers path-bearing keys for modules, files, symbols
and IaC resources, so moving a file or renaming a function changes its key. A
naive set difference over keys therefore reports a move as one removal plus one
addition, which is the single most misleading thing a revision comparison can
say.

This module is in two halves:

:func:`correspond`
    Decide correspondence between the two key spaces, in tiers, cheapest and
    strongest first. Every accepted match records the **method** that proved it.
    There is deliberately no confidence score: a number between 0 and 1 implies
    a calibrated probability that nothing here measures, and an unfalsifiable
    score is exactly what this project refuses to emit. A match is either
    justified by a stated method or it is not a match. Where the evidence does
    not separate candidates, the result is ``ambiguous`` rather than a guess.

:func:`classify_delta`
    Project A's graph through that correspondence into B's key space and
    classify what differs, separating **code change** from **producer change**.
    If the two snapshots were not produced by the same extractor set, some of
    the difference is attributable to the tooling rather than the repository,
    and saying so is the difference between a useful diff and a plausible one.

Both halves are pure functions over fact records. Nothing here touches the
database or repository storage, so the behaviour is testable without either,
and the service layer stays responsible for owner scoping.

Determinism is a contract, not a convenience: every tier sorts its candidates
by an explicit total order, so the same pair of snapshots always yields exactly
the same correspondence and the same delta ordering.

**Not provided here.** This compares two snapshots that already exist. It does
not re-analyse a revision, infer intent behind a change, rank changes by
severity, or compute a blast radius: a delta says what differs, and the
single-snapshot impact query says what is reachable. Combining them is a
separate piece of work and is not claimed by this module.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

__all__ = [
    "AMBIGUOUS",
    "EdgeChange",
    "EdgeFact",
    "GraphDelta",
    "MATCHED",
    "NodeChange",
    "NodeFact",
    "ProducerContext",
    "Correspondence",
    "CorrespondenceSet",
    "classify_delta",
    "correspond",
]

# Correspondence status values.
MATCHED = "matched"
AMBIGUOUS = "ambiguous"

# Methods, strongest first. The order here is the tier order in `correspond`.
METHOD_EXACT_KEY = "exact_key"
METHOD_QUALIFIED_NAME = "qualified_name"
METHOD_PATH_BASENAME = "path_basename"
METHOD_NEIGHBOURHOOD = "neighbourhood"

#: Minimum neighbourhood agreement before a structural match is considered at
#: all. Below this the two nodes share so little of their resolved context that
#: calling them the same entity would not be supportable.
NEIGHBOURHOOD_FLOOR = 0.5

#: Node kinds whose stable key embeds a repository path, and which can therefore
#: change key without the entity changing (RFC §4.3).
PATH_BEARING_KINDS = frozenset({"module", "file", "symbol", "iac_resource"})


@dataclass(frozen=True, slots=True)
class NodeFact:
    """The identity-bearing fields of one ``ri_nodes`` row."""

    stable_key: str
    node_kind: str
    name: str | None = None
    language: str | None = None


@dataclass(frozen=True, slots=True)
class EdgeFact:
    """One resolved relationship, as stored in ``ri_edges``."""

    subject_key: str
    predicate: str
    object_key: str
    producer: str = ""


@dataclass(frozen=True, slots=True)
class ProducerContext:
    """Which extractors produced each side, for attributing edge differences.

    ``producer_set_hash`` and ``config_hash`` come from the snapshot rows. When
    either differs between the two snapshots, the extraction itself changed and
    a bare graph difference can no longer be read as a statement about the code.
    """

    from_producers: frozenset[str] = frozenset()
    to_producers: frozenset[str] = frozenset()
    from_producer_set_hash: str = ""
    to_producer_set_hash: str = ""
    from_config_hash: str = ""
    to_config_hash: str = ""

    @property
    def producers_differ(self) -> bool:
        return self.from_producer_set_hash != self.to_producer_set_hash

    @property
    def config_differs(self) -> bool:
        return self.from_config_hash != self.to_config_hash

    @property
    def comparable_without_caveat(self) -> bool:
        """True when neither the extractor set nor its configuration moved."""

        return not self.producers_differ and not self.config_differs


@dataclass(frozen=True, slots=True)
class Correspondence:
    """One decided (or explicitly undecided) identity link between snapshots."""

    node_kind: str
    from_key: str
    to_key: str
    method: str
    status: str = MATCHED
    #: Populated only when ``status`` is :data:`AMBIGUOUS`: the candidates the
    #: evidence could not separate, so a reader can see what was considered.
    rivals: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CorrespondenceSet:
    matched: tuple[Correspondence, ...] = ()
    ambiguous: tuple[Correspondence, ...] = ()
    unmatched_from: tuple[str, ...] = ()
    unmatched_to: tuple[str, ...] = ()

    @property
    def forward(self) -> dict[str, str]:
        """``from_key`` -> ``to_key`` for confident matches only.

        Ambiguous links are deliberately excluded: projecting an edge through a
        guess would launder that guess into the delta as a fact.
        """

        return {link.from_key: link.to_key for link in self.matched}

    def method_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for link in self.matched:
            counts[link.method] = counts.get(link.method, 0) + 1
        return counts


# Node-level classifications.
ADDED = "added"
REMOVED = "removed"
UNCHANGED = "unchanged"
MODIFIED = "modified"
MOVED = "moved"
RENAMED = "renamed"
MOVED_AND_RENAMED = "moved_and_renamed"

# Edge-level attribution.
ATTRIBUTABLE_TO_CODE = "code"
ATTRIBUTABLE_TO_PRODUCER = "producer_change"
ATTRIBUTABLE_UNKNOWN = "undetermined"


@dataclass(frozen=True, slots=True)
class NodeChange:
    node_kind: str
    change: str
    from_key: str | None = None
    to_key: str | None = None
    #: Why the two keys are considered the same entity. Empty for pure
    #: additions and removals, where no correspondence was needed.
    method: str = ""
    #: Field names that differ on a corresponded node, e.g. ``("name",)``.
    changed_fields: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class EdgeChange:
    change: str
    predicate: str
    subject_key: str
    object_key: str
    producer: str = ""
    attributable_to: str = ATTRIBUTABLE_TO_CODE
    #: Set when the endpoints were projected through a correspondence, so the
    #: original A-side triple remains inspectable.
    from_subject_key: str | None = None
    from_object_key: str | None = None


@dataclass(frozen=True, slots=True)
class GraphDelta:
    correspondence: CorrespondenceSet
    nodes: tuple[NodeChange, ...] = ()
    edges: tuple[EdgeChange, ...] = ()
    producers: ProducerContext = field(default_factory=ProducerContext)

    def node_counts(self) -> dict[str, int]:
        return _tally(change.change for change in self.nodes)

    def edge_counts(self) -> dict[str, int]:
        return _tally(change.change for change in self.edges)

    @property
    def has_producer_caveat(self) -> bool:
        return not self.producers.comparable_without_caveat


def _tally(values: Iterable[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return counts


# ---------------------------------------------------------------------------
# Key decomposition


def split_key(node_kind: str, stable_key: str) -> tuple[str, str]:
    """Split a stable key into ``(path, qualified_name)`` for its kind.

    Returns an empty string for a component the kind does not carry. Keys whose
    kind embeds no path -- ``repository``, ``dependency``, ``service`` -- yield
    ``("", key)``, which makes them compare by identity alone and keeps them out
    of the move and rename tiers, where they have no meaning.
    """

    if node_kind == "symbol":
        path, separator, qualified = stable_key.partition("::")
        if separator:
            return path, qualified
        return "", stable_key
    if node_kind == "module" and stable_key.startswith("mod:"):
        return stable_key[4:], ""
    if node_kind == "file" and stable_key.startswith("file:"):
        return stable_key[5:], ""
    if node_kind == "iac_resource" and stable_key.startswith("iac:"):
        path, separator, qualified = stable_key[4:].partition("::")
        if separator:
            return path, qualified
        return stable_key[4:], ""
    return "", stable_key


def _basename(path: str) -> str:
    return path.rpartition("/")[2] if path else ""


def _dirname(path: str) -> str:
    return path.rpartition("/")[0] if path else ""


# ---------------------------------------------------------------------------
# Neighbourhood signatures


def _signature(
    keys: Iterable[str],
    edges: Sequence[EdgeFact],
    *,
    translate: Mapping[str, str] | None = None,
) -> dict[str, set[tuple[str, str, str]]]:
    """Build each node's set of incident, context-bearing relationships.

    A node's signature is the set of ``(direction, predicate, other endpoint)``
    triples around it. When ``translate`` is given, the *other endpoint* is
    rewritten through an already-decided correspondence, so that two nodes are
    compared on whether they relate to the same entities rather than on whether
    those entities happen to be spelled the same way in both revisions. That
    rewriting is what lets a file that moved still look like itself: its own key
    changed, and so did its neighbours', but the relationships did not.
    """

    wanted = set(keys)
    signatures: dict[str, set[tuple[str, str, str]]] = {key: set() for key in wanted}
    for edge in edges:
        if edge.subject_key in wanted:
            other = edge.object_key
            if translate is not None:
                other = translate.get(other, other)
            signatures[edge.subject_key].add(("out", edge.predicate, other))
        if edge.object_key in wanted:
            other = edge.subject_key
            if translate is not None:
                other = translate.get(other, other)
            signatures[edge.object_key].add(("in", edge.predicate, other))
    return signatures


def _agreement(left: set[tuple[str, str, str]], right: set[tuple[str, str, str]]) -> float:
    """Jaccard overlap of two neighbourhood signatures.

    Two nodes with no relationships at all score 0 rather than 1: an empty
    signature is an absence of evidence, and treating it as perfect agreement
    would pair every isolated node with every other one.
    """

    if not left or not right:
        return 0.0
    intersection = len(left & right)
    if not intersection:
        return 0.0
    return intersection / len(left | right)


# ---------------------------------------------------------------------------
# Correspondence


def _unique_bucket_matches(
    from_keys: Sequence[str],
    to_keys: Sequence[str],
    discriminator: Mapping[str, str],
) -> list[tuple[str, str]]:
    """Pair keys that sit alone in the same bucket on both sides.

    Uniqueness on *both* sides is the whole point. Two files called
    ``utils.py`` moving in the same revision is precisely the case where a
    basename is not identifying, so those fall through to the structural tier
    instead of being paired arbitrarily.
    """

    from_buckets: dict[str, list[str]] = defaultdict(list)
    to_buckets: dict[str, list[str]] = defaultdict(list)
    for key in from_keys:
        value = discriminator.get(key, "")
        if value:
            from_buckets[value].append(key)
    for key in to_keys:
        value = discriminator.get(key, "")
        if value:
            to_buckets[value].append(key)

    pairs: list[tuple[str, str]] = []
    for value in sorted(from_buckets):
        left = from_buckets[value]
        right = to_buckets.get(value, [])
        if len(left) == 1 and len(right) == 1:
            pairs.append((left[0], right[0]))
    return pairs


def correspond(
    from_nodes: Sequence[NodeFact],
    to_nodes: Sequence[NodeFact],
    from_edges: Sequence[EdgeFact] = (),
    to_edges: Sequence[EdgeFact] = (),
    *,
    neighbourhood_floor: float = NEIGHBOURHOOD_FLOOR,
) -> CorrespondenceSet:
    """Decide which entity in ``to_nodes`` is which entity in ``from_nodes``.

    Tiers run strongest first, and each tier only sees what earlier tiers left
    undecided:

    1. ``exact_key`` -- same kind and same stable key. Exact and free.
    2. ``qualified_name`` -- a symbol whose qualified name is unique on both
       sides. The function moved file; it is still that function.
    3. ``path_basename`` -- a path-bearing node whose filename is unique on both
       sides.
    4. ``neighbourhood`` -- whatever is left, matched on the relationships
       around it, with neighbours rewritten through the correspondence decided
       so far. A candidate must clear ``neighbourhood_floor`` and be the unique best
       match in both directions; a tie is reported as ambiguous.

    Correspondence is one-to-one. Nothing is matched twice, and anything left
    over is reported as unmatched rather than forced into a pair.
    """

    matched: list[Correspondence] = []
    ambiguous: list[Correspondence] = []

    from_by_kind: dict[str, list[NodeFact]] = defaultdict(list)
    to_by_kind: dict[str, list[NodeFact]] = defaultdict(list)
    for node in from_nodes:
        from_by_kind[node.node_kind].append(node)
    for node in to_nodes:
        to_by_kind[node.node_kind].append(node)

    open_from: dict[str, set[str]] = {}
    open_to: dict[str, set[str]] = {}

    # Tier 1: exact key, per kind.
    for kind in sorted(set(from_by_kind) | set(to_by_kind)):
        from_keys = {node.stable_key for node in from_by_kind.get(kind, ())}
        to_keys = {node.stable_key for node in to_by_kind.get(kind, ())}
        for key in sorted(from_keys & to_keys):
            matched.append(Correspondence(node_kind=kind, from_key=key, to_key=key, method=METHOD_EXACT_KEY))
        remaining_from = from_keys - to_keys
        remaining_to = to_keys - from_keys
        if remaining_from:
            open_from[kind] = remaining_from
        if remaining_to:
            open_to[kind] = remaining_to

    # Tiers 2 and 3 use name-based discriminators, which only mean anything for
    # the path-bearing kinds.
    for kind in sorted(set(open_from) & set(open_to)):
        if kind not in PATH_BEARING_KINDS:
            continue
        for method, pick in (
            (METHOD_QUALIFIED_NAME, lambda k, key: split_key(k, key)[1]),
            (METHOD_PATH_BASENAME, lambda k, key: _basename(split_key(k, key)[0])),
        ):
            left = sorted(open_from.get(kind, ()))
            right = sorted(open_to.get(kind, ()))
            if not left or not right:
                break
            discriminator = {key: pick(kind, key) for key in (*left, *right)}
            for from_key, to_key in _unique_bucket_matches(left, right, discriminator):
                matched.append(Correspondence(node_kind=kind, from_key=from_key, to_key=to_key, method=method))
                open_from[kind].discard(from_key)
                open_to[kind].discard(to_key)

    # Tier 4: structural. Neighbours are rewritten through tiers 1-3 so the
    # comparison is about relationships, not spelling.
    translate = {link.from_key: link.to_key for link in matched}
    for kind in sorted(set(open_from) & set(open_to)):
        left = sorted(open_from.get(kind, ()))
        right = sorted(open_to.get(kind, ()))
        if not left or not right:
            continue
        from_signatures = _signature(left, from_edges, translate=translate)
        to_signatures = _signature(right, to_edges)

        scored: list[tuple[float, str, str]] = []
        for from_key in left:
            for to_key in right:
                score = _agreement(from_signatures[from_key], to_signatures[to_key])
                if score >= neighbourhood_floor:
                    scored.append((score, from_key, to_key))
        # Deterministic order: best score first, then lexicographic.
        scored.sort(key=lambda item: (-item[0], item[1], item[2]))

        best_by_from: dict[str, list[tuple[float, str]]] = defaultdict(list)
        best_by_to: dict[str, list[tuple[float, str]]] = defaultdict(list)
        for score, from_key, to_key in scored:
            best_by_from[from_key].append((score, to_key))
            best_by_to[to_key].append((score, from_key))

        taken_from: set[str] = set()
        taken_to: set[str] = set()
        for score, from_key, to_key in scored:
            if from_key in taken_from:
                continue
            # A one-sided win is not sufficient evidence. Never fall back to
            # a runner-up after a better candidate was matched elsewhere.
            if score != best_by_from[from_key][0][0] or score != best_by_to[to_key][0][0]:
                continue
            rivals = {
                other for other_score, other in best_by_from[from_key] if other_score == score and other != to_key
            } | {other for other_score, other in best_by_to[to_key] if other_score == score and other != from_key}
            if rivals:
                ambiguous.append(
                    Correspondence(
                        node_kind=kind,
                        from_key=from_key,
                        to_key=to_key,
                        method=METHOD_NEIGHBOURHOOD,
                        status=AMBIGUOUS,
                        rivals=tuple(sorted(rivals)),
                    )
                )
                taken_from.add(from_key)
                continue
            matched.append(
                Correspondence(node_kind=kind, from_key=from_key, to_key=to_key, method=METHOD_NEIGHBOURHOOD)
            )
            taken_from.add(from_key)
            taken_to.add(to_key)

        open_from[kind] -= taken_from
        open_to[kind] -= taken_to

    unmatched_from = sorted({key for keys in open_from.values() for key in keys})
    unmatched_to = sorted({key for keys in open_to.values() for key in keys})

    matched.sort(key=lambda link: (link.node_kind, link.from_key, link.to_key))
    ambiguous.sort(key=lambda link: (link.node_kind, link.from_key, link.to_key))

    return CorrespondenceSet(
        matched=tuple(matched),
        ambiguous=tuple(ambiguous),
        unmatched_from=tuple(unmatched_from),
        unmatched_to=tuple(unmatched_to),
    )


# ---------------------------------------------------------------------------
# Delta


def _classify_node(
    kind: str,
    from_node: NodeFact,
    to_node: NodeFact,
    method: str,
) -> NodeChange:
    from_path, from_qualified = split_key(kind, from_node.stable_key)
    to_path, to_qualified = split_key(kind, to_node.stable_key)

    # Location and name are different components, and which part of the key
    # carries each depends on the kind. A symbol is named by its qualified name
    # and located in a file, so moving it changes the path. A file is named by
    # its basename and located in a directory, so renaming it in place changes
    # the path too -- and calling that a move would be wrong.
    if from_qualified or to_qualified:
        moved = from_path != to_path
        renamed = from_qualified != to_qualified
    else:
        moved = _dirname(from_path) != _dirname(to_path)
        renamed = _basename(from_path) != _basename(to_path)

    changed_fields: list[str] = []
    if from_node.name != to_node.name:
        changed_fields.append("name")
    if from_node.language != to_node.language:
        changed_fields.append("language")

    if moved and renamed:
        change = MOVED_AND_RENAMED
    elif moved:
        change = MOVED
    elif renamed:
        change = RENAMED
    elif changed_fields:
        change = MODIFIED
    else:
        change = UNCHANGED

    return NodeChange(
        node_kind=kind,
        change=change,
        from_key=from_node.stable_key,
        to_key=to_node.stable_key,
        method=method,
        changed_fields=tuple(changed_fields),
    )


def _attribute(producer: str, producers: ProducerContext, *, side: str) -> str:
    """Decide whether an edge difference can be read as a code change.

    An edge produced by an extractor that only exists on one side says nothing
    about the repository: the tooling changed under it. Where the producer is
    not recorded at all, the honest answer is ``undetermined`` rather than an
    assumption in either direction.
    """

    if not producer:
        return ATTRIBUTABLE_UNKNOWN if not producers.comparable_without_caveat else ATTRIBUTABLE_TO_CODE
    known_both = producer in producers.from_producers and producer in producers.to_producers
    if known_both:
        # A common producer name does not establish unchanged version or configuration.
        return ATTRIBUTABLE_TO_CODE if producers.comparable_without_caveat else ATTRIBUTABLE_UNKNOWN
    present_other_side = producer in (producers.from_producers if side == "to" else producers.to_producers)
    if not present_other_side:
        return ATTRIBUTABLE_TO_PRODUCER
    return ATTRIBUTABLE_UNKNOWN


def classify_delta(
    from_nodes: Sequence[NodeFact],
    to_nodes: Sequence[NodeFact],
    from_edges: Sequence[EdgeFact] = (),
    to_edges: Sequence[EdgeFact] = (),
    *,
    producers: ProducerContext | None = None,
    correspondence: CorrespondenceSet | None = None,
    include_unchanged: bool = False,
) -> GraphDelta:
    """Classify what differs between two sealed snapshots of one repository.

    Nodes are classified against the correspondence: ``moved``, ``renamed``,
    ``moved_and_renamed`` or ``modified`` for corresponded entities, and
    ``added`` / ``removed`` only where no correspondence was found.

    Edges are compared after projecting A's endpoints into B's key space, so a
    relationship that survived a file move is ``unchanged`` rather than one
    removal and one addition. Each difference carries ``attributable_to``, which
    separates a change in the code from a change in the extractor set.

    ``include_unchanged`` is off by default because an unchanged graph is the
    overwhelming majority of a typical revision pair, and a caller that wants
    counts can read :meth:`GraphDelta.node_counts`.
    """

    producer_context = producers or ProducerContext()
    links = correspondence or correspond(from_nodes, to_nodes, from_edges, to_edges)

    from_index = {node.stable_key: node for node in from_nodes}
    to_index = {node.stable_key: node for node in to_nodes}

    node_changes: list[NodeChange] = []
    for link in links.matched:
        from_node = from_index.get(link.from_key)
        to_node = to_index.get(link.to_key)
        if from_node is None or to_node is None:
            continue
        change = _classify_node(link.node_kind, from_node, to_node, link.method)
        if change.change == UNCHANGED and not include_unchanged:
            continue
        node_changes.append(change)

    corresponded_from = {link.from_key for link in links.matched}
    corresponded_to = {link.to_key for link in links.matched}
    # An ambiguous link is not a match, so both of its endpoints remain
    # outstanding and are reported as a removal and an addition. That is less
    # satisfying than a guess and considerably more honest.
    for key in sorted(set(from_index) - corresponded_from):
        node_changes.append(NodeChange(node_kind=from_index[key].node_kind, change=REMOVED, from_key=key))
    for key in sorted(set(to_index) - corresponded_to):
        node_changes.append(NodeChange(node_kind=to_index[key].node_kind, change=ADDED, to_key=key))

    # Edges: project A into B's key space before comparing.
    forward = links.forward
    projected: dict[tuple[str, str, str], EdgeFact] = {}
    for edge in from_edges:
        subject = forward.get(edge.subject_key, edge.subject_key)
        obj = forward.get(edge.object_key, edge.object_key)
        projected[(subject, edge.predicate, obj)] = edge

    to_triples: dict[tuple[str, str, str], EdgeFact] = {
        (edge.subject_key, edge.predicate, edge.object_key): edge for edge in to_edges
    }

    edge_changes: list[EdgeChange] = []
    for triple in sorted(projected.keys() | to_triples.keys()):
        subject, predicate, obj = triple
        in_from = triple in projected
        in_to = triple in to_triples
        if in_from and in_to:
            if include_unchanged:
                edge_changes.append(
                    EdgeChange(
                        change=UNCHANGED,
                        predicate=predicate,
                        subject_key=subject,
                        object_key=obj,
                        producer=to_triples[triple].producer,
                    )
                )
            continue
        if in_to:
            edge = to_triples[triple]
            edge_changes.append(
                EdgeChange(
                    change=ADDED,
                    predicate=predicate,
                    subject_key=subject,
                    object_key=obj,
                    producer=edge.producer,
                    attributable_to=_attribute(edge.producer, producer_context, side="to"),
                )
            )
            continue
        edge = projected[triple]
        edge_changes.append(
            EdgeChange(
                change=REMOVED,
                predicate=predicate,
                subject_key=subject,
                object_key=obj,
                producer=edge.producer,
                attributable_to=_attribute(edge.producer, producer_context, side="from"),
                from_subject_key=edge.subject_key,
                from_object_key=edge.object_key,
            )
        )

    node_changes.sort(key=lambda change: (change.change, change.node_kind, change.from_key or "", change.to_key or ""))

    return GraphDelta(
        correspondence=links,
        nodes=tuple(node_changes),
        edges=tuple(edge_changes),
        producers=producer_context,
    )
