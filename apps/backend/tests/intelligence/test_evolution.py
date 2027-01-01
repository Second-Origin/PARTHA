"""Cross-revision correspondence and structural delta (#219).

These are pure unit tests: the engine takes fact records and returns results, so
every behaviour below is exercised without a database or a repository checkout.
"""

from __future__ import annotations

from app.intelligence.evolution import (
    ADDED,
    AMBIGUOUS,
    ATTRIBUTABLE_TO_CODE,
    ATTRIBUTABLE_TO_PRODUCER,
    ATTRIBUTABLE_UNKNOWN,
    MATCHED,
    METHOD_EXACT_KEY,
    METHOD_NEIGHBOURHOOD,
    METHOD_PATH_BASENAME,
    METHOD_QUALIFIED_NAME,
    MODIFIED,
    MOVED,
    MOVED_AND_RENAMED,
    REMOVED,
    RENAMED,
    UNCHANGED,
    EdgeFact,
    NodeFact,
    ProducerContext,
    classify_delta,
    correspond,
    split_key,
)


def file_node(path: str, **kwargs) -> NodeFact:
    return NodeFact(stable_key=f"file:{path}", node_kind="file", name=path.rpartition("/")[2], **kwargs)


def symbol_node(path: str, qualified: str) -> NodeFact:
    return NodeFact(stable_key=f"{path}::{qualified}", node_kind="symbol", name=qualified)


def root() -> NodeFact:
    return NodeFact(stable_key="repo:root", node_kind="repository", name="repo")


# ---------------------------------------------------------------------------
# Key decomposition


def test_split_key_handles_every_registered_kind():
    assert split_key("repository", "repo:root") == ("", "repo:root")
    assert split_key("module", "mod:app/core") == ("app/core", "")
    assert split_key("file", "file:app/main.py") == ("app/main.py", "")
    assert split_key("symbol", "app/main.py::create_app") == ("app/main.py", "create_app")
    assert split_key("dependency", "dep:pypi:fastapi") == ("", "dep:pypi:fastapi")
    assert split_key("service", "svc:https://api.example.com") == ("", "svc:https://api.example.com")
    assert split_key("iac_resource", "iac:infra/main.tf::aws_s3_bucket/logs") == (
        "infra/main.tf",
        "aws_s3_bucket/logs",
    )


# ---------------------------------------------------------------------------
# Tier 1: exact key


def test_identical_snapshots_correspond_exactly_and_show_no_delta():
    nodes = [root(), file_node("app/main.py")]
    edges = [EdgeFact("repo:root", "contains", "file:app/main.py", producer="p")]

    links = correspond(nodes, nodes, edges, edges)

    assert len(links.matched) == 2
    assert {link.method for link in links.matched} == {METHOD_EXACT_KEY}
    assert links.unmatched_from == () and links.unmatched_to == ()

    delta = classify_delta(nodes, nodes, edges, edges)
    assert delta.nodes == ()
    assert delta.edges == ()


def test_unchanged_is_reported_only_when_asked_for():
    nodes = [root(), file_node("app/main.py")]
    edges = [EdgeFact("repo:root", "contains", "file:app/main.py", producer="p")]

    delta = classify_delta(nodes, nodes, edges, edges, include_unchanged=True)

    assert {change.change for change in delta.nodes} == {UNCHANGED}
    assert [change.change for change in delta.edges] == [UNCHANGED]
    assert delta.node_counts() == {UNCHANGED: 2}


# ---------------------------------------------------------------------------
# Tier 3: a moved file, and the relationship that survives it


def test_moved_file_is_a_move_not_a_removal_plus_an_addition():
    before = [root(), file_node("main.py")]
    after = [root(), file_node("app/main.py")]
    before_edges = [EdgeFact("repo:root", "contains", "file:main.py", producer="p")]
    after_edges = [EdgeFact("repo:root", "contains", "file:app/main.py", producer="p")]

    delta = classify_delta(before, after, before_edges, after_edges)

    moves = [change for change in delta.nodes if change.change == MOVED]
    assert len(moves) == 1
    assert moves[0].from_key == "file:main.py"
    assert moves[0].to_key == "file:app/main.py"
    assert moves[0].method == METHOD_PATH_BASENAME

    # Nothing was added or removed, and the containment relationship is intact
    # once the endpoint is projected into B's key space.
    assert not [change for change in delta.nodes if change.change in {ADDED, REMOVED}]
    assert delta.edges == ()


def test_directory_move_is_not_also_reported_as_a_rename():
    before = [file_node("src/app/main.py")]
    after = [file_node("app/main.py")]

    delta = classify_delta(before, after)

    assert [change.change for change in delta.nodes] == [MOVED]


def test_renamed_file_in_place_is_a_rename_via_structure():
    before = [root(), file_node("app/old.py")]
    after = [root(), file_node("app/new.py")]
    before_edges = [EdgeFact("repo:root", "contains", "file:app/old.py", producer="p")]
    after_edges = [EdgeFact("repo:root", "contains", "file:app/new.py", producer="p")]

    delta = classify_delta(before, after, before_edges, after_edges)

    renames = [change for change in delta.nodes if change.change == RENAMED]
    assert len(renames) == 1
    assert renames[0].from_key == "file:app/old.py"
    assert renames[0].to_key == "file:app/new.py"
    # The basename changed, so only the structural tier could have paired these.
    assert renames[0].method == METHOD_NEIGHBOURHOOD
    assert "name" in renames[0].changed_fields


# ---------------------------------------------------------------------------
# Tier 2: symbols


def test_symbol_that_moved_file_keeps_its_identity():
    before = [symbol_node("app/old.py", "create_app")]
    after = [symbol_node("app/new_home.py", "create_app")]

    links = correspond(before, after)

    assert len(links.matched) == 1
    assert links.matched[0].method == METHOD_QUALIFIED_NAME

    delta = classify_delta(before, after)
    assert [change.change for change in delta.nodes] == [MOVED]


def test_symbol_renamed_within_one_file_is_a_rename():
    before = [symbol_node("app/main.py", "create_app")]
    after = [symbol_node("app/main.py", "build_app")]
    before_edges = [EdgeFact("app/main.py::create_app", "calls", "dep:pypi:fastapi", producer="p")]
    after_edges = [EdgeFact("app/main.py::build_app", "calls", "dep:pypi:fastapi", producer="p")]

    delta = classify_delta(
        [*before, NodeFact("dep:pypi:fastapi", "dependency")],
        [*after, NodeFact("dep:pypi:fastapi", "dependency")],
        before_edges,
        after_edges,
    )

    renames = [change for change in delta.nodes if change.change == RENAMED]
    assert len(renames) == 1
    assert renames[0].from_key == "app/main.py::create_app"
    assert renames[0].to_key == "app/main.py::build_app"
    # The call relationship survives the rename.
    assert delta.edges == ()


def test_symbol_moved_and_renamed_is_reported_as_both():
    before = [symbol_node("app/old.py", "create_app")]
    after = [symbol_node("app/new.py", "build_app")]
    before_edges = [EdgeFact("app/old.py::create_app", "calls", "dep:pypi:fastapi", producer="p")]
    after_edges = [EdgeFact("app/new.py::build_app", "calls", "dep:pypi:fastapi", producer="p")]
    dep = NodeFact("dep:pypi:fastapi", "dependency")

    delta = classify_delta([*before, dep], [*after, dep], before_edges, after_edges)

    changes = [change for change in delta.nodes if change.node_kind == "symbol"]
    assert [change.change for change in changes] == [MOVED_AND_RENAMED]


# ---------------------------------------------------------------------------
# Honesty: ambiguity is reported, not guessed


def test_two_identically_named_files_moving_together_are_not_paired_arbitrarily():
    # Both sides have two files called utils.py. A basename is not identifying
    # here, and with no relationships there is nothing structural to separate
    # them either.
    before = [file_node("a/utils.py"), file_node("b/utils.py")]
    after = [file_node("x/utils.py"), file_node("y/utils.py")]

    links = correspond(before, after)

    assert links.matched == ()
    assert len(links.unmatched_from) == 2
    assert len(links.unmatched_to) == 2

    delta = classify_delta(before, after)
    counts = delta.node_counts()
    assert counts == {REMOVED: 2, ADDED: 2}


def test_structurally_indistinguishable_candidates_are_ambiguous_not_matched():
    # Two renamed files with byte-identical neighbourhoods: both relate to the
    # same dependency in the same way, so nothing separates them.
    dep = NodeFact("dep:pypi:fastapi", "dependency")
    before = [dep, file_node("app/one.py"), file_node("app/two.py")]
    after = [dep, file_node("app/alpha.py"), file_node("app/beta.py")]
    before_edges = [
        EdgeFact("file:app/one.py", "imports", "dep:pypi:fastapi", producer="p"),
        EdgeFact("file:app/two.py", "imports", "dep:pypi:fastapi", producer="p"),
    ]
    after_edges = [
        EdgeFact("file:app/alpha.py", "imports", "dep:pypi:fastapi", producer="p"),
        EdgeFact("file:app/beta.py", "imports", "dep:pypi:fastapi", producer="p"),
    ]

    links = correspond(before, after, before_edges, after_edges)

    file_matches = [link for link in links.matched if link.node_kind == "file"]
    assert file_matches == []
    assert links.ambiguous
    assert all(link.status == AMBIGUOUS for link in links.ambiguous)
    assert links.ambiguous[0].rivals  # the candidates it could not separate

    # An ambiguous link must not leak into the projection as if it were a fact.
    assert "file:app/one.py" not in links.forward

    delta = classify_delta(before, after, before_edges, after_edges, correspondence=links)
    assert {change.change for change in delta.nodes if change.node_kind == "file"} == {ADDED, REMOVED}


def test_isolated_nodes_do_not_match_each_other_on_empty_neighbourhoods():
    # Two unrelated renames with no relationships at all. An empty signature is
    # an absence of evidence, so these must not be paired.
    before = [file_node("app/alpha.py")]
    after = [file_node("app/zulu.py")]

    links = correspond(before, after, [], [])

    assert links.matched == ()
    assert links.ambiguous == ()
    assert links.unmatched_from == ("file:app/alpha.py",)
    assert links.unmatched_to == ("file:app/zulu.py",)


def test_path_free_kinds_never_enter_the_move_or_rename_tiers():
    # A dependency key carries no path. Replacing one dependency with another is
    # an addition and a removal, never a move.
    before = [NodeFact("dep:pypi:flask", "dependency", name="flask")]
    after = [NodeFact("dep:pypi:fastapi", "dependency", name="fastapi")]

    delta = classify_delta(before, after)

    assert sorted(change.change for change in delta.nodes) == [ADDED, REMOVED]


# ---------------------------------------------------------------------------
# Field-level modification


def test_same_key_with_a_changed_field_is_modified():
    before = [NodeFact("file:app/main.py", "file", name="main.py", language="python")]
    after = [NodeFact("file:app/main.py", "file", name="main.py", language="python3")]

    delta = classify_delta(before, after)

    assert [change.change for change in delta.nodes] == [MODIFIED]
    assert delta.nodes[0].changed_fields == ("language",)


# ---------------------------------------------------------------------------
# Edges and producer attribution


def test_added_and_removed_edges_are_reported_with_their_triples():
    node_a = file_node("app/a.py")
    node_b = file_node("app/b.py")
    before = [node_a, node_b]
    after = [node_a, node_b]
    before_edges = [EdgeFact("file:app/a.py", "imports", "file:app/b.py", producer="resolver")]
    after_edges = [EdgeFact("file:app/b.py", "imports", "file:app/a.py", producer="resolver")]
    producers = ProducerContext(
        from_producers=frozenset({"resolver"}),
        to_producers=frozenset({"resolver"}),
        from_producer_set_hash="h",
        to_producer_set_hash="h",
        from_config_hash="c",
        to_config_hash="c",
    )

    delta = classify_delta(before, after, before_edges, after_edges, producers=producers)

    assert delta.edge_counts() == {ADDED: 1, REMOVED: 1}
    assert all(change.attributable_to == ATTRIBUTABLE_TO_CODE for change in delta.edges)
    assert not delta.has_producer_caveat


def test_an_edge_from_a_producer_that_only_exists_on_one_side_is_not_a_code_change():
    node = file_node("app/main.py")
    dep = NodeFact("dep:pypi:fastapi", "dependency")
    producers = ProducerContext(
        from_producers=frozenset({"resolver"}),
        to_producers=frozenset({"resolver", "iac-extractor"}),
        from_producer_set_hash="h1",
        to_producer_set_hash="h2",
        from_config_hash="c",
        to_config_hash="c",
    )

    delta = classify_delta(
        [node, dep],
        [node, dep],
        [],
        [EdgeFact("file:app/main.py", "depends_on", "dep:pypi:fastapi", producer="iac-extractor")],
        producers=producers,
    )

    assert len(delta.edges) == 1
    assert delta.edges[0].change == ADDED
    assert delta.edges[0].attributable_to == ATTRIBUTABLE_TO_PRODUCER
    # The caller must be able to see that this pair is not cleanly comparable.
    assert delta.has_producer_caveat
    assert delta.producers.producers_differ


def test_config_change_alone_raises_the_caveat():
    node = file_node("app/main.py")
    producers = ProducerContext(
        from_producers=frozenset({"resolver"}),
        to_producers=frozenset({"resolver"}),
        from_producer_set_hash="h",
        to_producer_set_hash="h",
        from_config_hash="c1",
        to_config_hash="c2",
    )

    delta = classify_delta([node], [node], producers=producers)

    assert delta.has_producer_caveat
    assert delta.producers.config_differs
    assert not delta.producers.producers_differ


def test_removed_edge_retains_its_original_endpoints_after_projection():
    before = [root(), file_node("main.py"), NodeFact("dep:pypi:flask", "dependency")]
    after = [root(), file_node("app/main.py")]
    before_edges = [
        EdgeFact("repo:root", "contains", "file:main.py", producer="p"),
        EdgeFact("file:main.py", "imports", "dep:pypi:flask", producer="p"),
    ]
    after_edges = [EdgeFact("repo:root", "contains", "file:app/main.py", producer="p")]

    delta = classify_delta(before, after, before_edges, after_edges)

    removed = [change for change in delta.edges if change.change == REMOVED]
    assert len(removed) == 1
    # Reported in B's key space, but the A-side triple stays inspectable.
    assert removed[0].subject_key == "file:app/main.py"
    assert removed[0].from_subject_key == "file:main.py"
    assert removed[0].object_key == "dep:pypi:flask"


# ---------------------------------------------------------------------------
# Determinism


def test_correspondence_and_delta_are_deterministic_under_input_reordering():
    dep = NodeFact("dep:pypi:fastapi", "dependency")
    before = [root(), dep, file_node("a/one.py"), file_node("b/two.py")]
    after = [root(), dep, file_node("b/two.py"), file_node("a/one_renamed.py")]
    before_edges = [
        EdgeFact("repo:root", "contains", "file:a/one.py", producer="p"),
        EdgeFact("file:a/one.py", "imports", "dep:pypi:fastapi", producer="p"),
        EdgeFact("repo:root", "contains", "file:b/two.py", producer="p"),
    ]
    after_edges = [
        EdgeFact("file:a/one_renamed.py", "imports", "dep:pypi:fastapi", producer="p"),
        EdgeFact("repo:root", "contains", "file:b/two.py", producer="p"),
        EdgeFact("repo:root", "contains", "file:a/one_renamed.py", producer="p"),
    ]

    first = classify_delta(before, after, before_edges, after_edges)
    second = classify_delta(
        list(reversed(before)), list(reversed(after)), list(reversed(before_edges)), list(reversed(after_edges))
    )

    assert first.nodes == second.nodes
    assert first.edges == second.edges
    assert first.correspondence.matched == second.correspondence.matched


def test_method_counts_summarise_how_matches_were_proved():
    before = [root(), file_node("app/main.py"), symbol_node("app/old.py", "handler")]
    after = [root(), file_node("app/main.py"), symbol_node("app/new.py", "handler")]

    links = correspond(before, after)

    assert links.method_counts() == {METHOD_EXACT_KEY: 2, METHOD_QUALIFIED_NAME: 1}
    assert all(link.status == MATCHED for link in links.matched)


def test_correspondence_is_one_to_one():
    # One file on the left could plausibly pair with either of two on the right
    # by basename; uniqueness is required on both sides, so none is paired.
    before = [file_node("a/utils.py")]
    after = [file_node("x/utils.py"), file_node("y/utils.py")]

    links = correspond(before, after)

    assert links.matched == ()
    to_keys = [link.to_key for link in links.matched]
    assert len(to_keys) == len(set(to_keys))


def test_reverse_neighbourhood_ties_are_ambiguous_not_matched():
    dep = NodeFact("dep:pypi:fastapi", "dependency")
    before = [dep, file_node("a.py"), file_node("b.py")]
    after = [dep, file_node("c.py")]
    before_edges = [EdgeFact(f"file:{name}.py", "imports", dep.stable_key) for name in ("a", "b")]
    after_edges = [EdgeFact("file:c.py", "imports", dep.stable_key)]
    links = correspond(before, after, before_edges, after_edges)
    assert not [link for link in links.matched if link.node_kind == "file"]
    assert {link.from_key for link in links.ambiguous} == {"file:a.py", "file:b.py"}
    assert all(link.rivals for link in links.ambiguous)
    delta = classify_delta(before, after, before_edges, after_edges, correspondence=links)
    assert delta.node_counts() == {ADDED: 1, REMOVED: 2}


def test_common_producer_with_changed_version_or_config_is_undetermined():
    node_a = file_node("a.py")
    node_b = file_node("b.py")
    nodes = [node_a, node_b]
    edge = EdgeFact(node_a.stable_key, "imports", node_b.stable_key, producer="resolver")
    for producer_hash, config_hash in (("h2", "c1"), ("h1", "c2"), ("h2", "c2")):
        producers = ProducerContext(
            from_producers=frozenset({"resolver"}),
            to_producers=frozenset({"resolver"}),
            from_producer_set_hash="h1",
            to_producer_set_hash=producer_hash,
            from_config_hash="c1",
            to_config_hash=config_hash,
        )
        added = classify_delta(nodes, nodes, [], [edge], producers=producers)
        removed = classify_delta(nodes, nodes, [edge], [], producers=producers)
        assert added.edges[0].attributable_to == ATTRIBUTABLE_UNKNOWN
        assert removed.edges[0].attributable_to == ATTRIBUTABLE_UNKNOWN
