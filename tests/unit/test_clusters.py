"""Module clusters for the overview (ADPT-01, ADR-43)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.graph import clusters as gc
from codeithax.graph.clusters import Cluster, cluster_files, folder_of
from codeithax.index.indexer import index_workspace
from codeithax.services.core import Services
from codeithax.store.repo import Store


def _ring(names: list[str], weight: int = 3) -> list[tuple[str, str, int]]:
    """Every file of a group linked to every other: a dense community."""
    return [(a, b, weight) for a in names for b in names if a < b]


A = [f"shop/cart/m{i}.py" for i in range(5)]
B = [f"shop/pay/m{i}.py" for i in range(5)]
LINKS = [*_ring(A), *_ring(B), (A[0], B[0], 1)]  # one weak link between the groups
NAMES = {**{p: ["CartItem", "add_to_cart"] for p in A}, **{p: ["charge_card", "PaymentCard"] for p in B}}


def test_dense_groups_become_clusters_named_by_folder_and_symbol_words() -> None:
    out = cluster_files("", A + B, LINKS, NAMES)
    assert sorted(c.members for c in out) == [tuple(A), tuple(B)]
    named = {c.members: (c.name, c.folder) for c in out}
    assert named[tuple(A)] == ("cart", "shop/cart")  # the folder already says cart
    assert named[tuple(B)] == ("pay: card", "shop/pay")  # "card" is in every file's symbols
    assert cluster_files("", A + B, LINKS, NAMES) == out  # the same input gives the same clusters
    assert cluster_files("", list(reversed(A + B)), list(reversed(LINKS)), NAMES) == out


def test_a_cluster_keeps_its_id_while_most_of_its_files_stay() -> None:
    first = cluster_files("", A + B, LINKS, NAMES)
    grown = [*A, "shop/cart/m5.py"]
    links = [*_ring(grown), *_ring(B), (A[0], B[0], 1)]
    second = cluster_files("", grown + B, links, NAMES, previous=first)
    assert {c.id for c in second} == {c.id for c in first}
    assert (
        next(c for c in second if "shop/cart/m5.py" in c.members).id == next(c for c in first if A[0] in c.members).id
    )
    # Ids another sub-project uses are never taken, even by a new cluster.
    fresh = cluster_files("", A + B, LINKS, NAMES, taken={c.id for c in first})
    assert not {c.id for c in fresh} & {c.id for c in first}


def test_a_hub_joins_the_cluster_it_depends_on_most(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gc, "MIN_HUB_DEGREE", 7)  # the hub has 10 links, the others at most 6
    hub = "shop/common.py"
    links = [*LINKS, *((hub, p, 1) for p in A), *((hub, p, 5) for p in B)]
    seen: list[set[str]] = []
    louvain = gc.nx.community.louvain_communities

    def spy(graph: gc.nx.Graph, **kw: object) -> object:
        seen.append(set(graph))
        return louvain(graph, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(gc.nx.community, "louvain_communities", spy)
    out = cluster_files("", [*A, *B, hub], links, NAMES)
    assert seen == [set(A + B)]  # the hub is left out of community detection (it slows it down)
    assert len(out) == 2
    assert hub in next(c for c in out if B[0] in c.members).members


def test_files_without_links_are_grouped_by_folder() -> None:
    loose = ["docs/a.py", "docs/b.py", "tools/x.py"]
    out = cluster_files("", A + loose, _ring(A), {})
    assert sorted(c.members for c in out) == [("docs/a.py", "docs/b.py"), tuple(A), ("tools/x.py",)]


def test_names_are_unique_and_folders_common() -> None:
    assert folder_of(["a/b/c.py", "a/b/d/e.py"]) == "a/b"
    assert folder_of(["a/x.py", "b/y.py"]) == "."
    out = cluster_files(
        "", ["x/a.py", "x/b.py", "x/c.py", "x/d.py"], [("x/a.py", "x/b.py", 1), ("x/c.py", "x/d.py", 1)], {}
    )
    assert len({c.name for c in out}) == 2 and all(c.name.startswith("x") for c in out)


FILES = {
    **{
        f"cart/m{i}.py": f"from cart.m{(i + 1) % 4} import f{(i + 1) % 4}\n\ndef f{i}():\n    return f{(i + 1) % 4}()\n"
        for i in range(4)
    },
    **{
        f"pay/p{i}.py": f"from pay.p{(i + 1) % 4} import g{(i + 1) % 4}\n\ndef g{i}():\n    return g{(i + 1) % 4}()\n"
        for i in range(4)
    },
    "cart/__init__.py": "",
    "pay/__init__.py": "",
}


@pytest.fixture
def ws(tmp_path: Path) -> Iterator[tuple[Services, str, Path]]:
    root = tmp_path / "p"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    services = Services(workers=1)
    wid = str(services.open_workspace(root)["id"])
    index_workspace(services.workspaces.get(wid).root, services.workspaces.get(wid).store)
    yield services, wid, root
    services.close()


def test_the_module_graph_by_cluster(ws: tuple[Services, str, Path]) -> None:
    services, wid, _ = ws
    listing = services.clusters(wid)["clusters"]
    by_file = {p: c["id"] for c in listing for p in c["members"]}
    assert by_file["cart/m0.py"] == by_file["cart/m3.py"] != by_file["pay/p0.py"] == by_file["pay/p2.py"]
    cart = next(c for c in listing if "cart/m0.py" in c["members"])
    assert (cart["folder"], cart["subproject"], cart["files"]) == ("cart", "", 4)
    graph = services.module_graph(wid, level="cluster")
    assert graph["level"] == "cluster"
    node = next(n for n in graph["nodes"] if n["id"] == f"cluster:{cart['id']}")
    assert (node["name"], node["folder"], node["files"]) == (cart["name"], "cart", 4)
    # Files carry their cluster, and one cluster's files can be drawn alone.
    files = services.module_graph(wid, level="file")["nodes"]
    assert {n["id"]: n.get("cluster") for n in files}["cart/m1.py"] == cart["id"]
    folders = services.module_graph(wid)["nodes"]
    assert next(n for n in folders if n["id"] == "cart")["cluster"] == cart["id"]
    alone = services.module_graph(wid, level="file", cluster=cart["id"])
    assert sorted(n["id"] for n in alone["nodes"]) == sorted(cart["members"])
    assert services.clusters(wid, "pay")["clusters"] == [c for c in listing if c["folder"] == "pay"]
    with pytest.raises(CodeIthaxError) as e:
        services.module_graph(wid, level="file", cluster="nope")
    assert e.value.code == "not_found"


def test_clusters_are_computed_again_only_when_the_index_changed(
    ws: tuple[Services, str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    services, wid, root = ws
    writes: list[str] = []
    replace = Store.replace_clusters

    def spy(self: Store, subproject: str, rows: object) -> None:
        writes.append(subproject)
        replace(self, subproject, rows)  # type: ignore[arg-type]

    monkeypatch.setattr(Store, "replace_clusters", spy)
    first = services.clusters(wid)["clusters"]
    assert services.clusters(wid)["clusters"] == first and writes == [""]  # stored, not computed again
    (root / "pay" / "p4.py").write_text("from pay.p0 import g0\n\ndef g4():\n    return g0()\n")
    index_workspace(services.workspaces.get(wid).root, services.workspaces.get(wid).store)
    after = services.clusters(wid)["clusters"]
    assert writes == ["", ""]
    pay = next(c for c in after if "pay/p4.py" in c["members"])
    assert pay["id"] == next(c["id"] for c in first if "pay/p0.py" in c["members"])  # same cluster, grown


def test_a_store_drops_the_clusters_of_a_sub_project_that_is_gone(tmp_path: Path) -> None:
    from codeithax.store.repo import ClusterRow

    store = Store(tmp_path / "d")
    try:
        store.replace_clusters("old", [ClusterRow("c1", "old", "n", ".", ("a.py",), "k")])
        store.replace_clusters("", [ClusterRow("c2", "", "n", ".", ("b.py",), "k")])
        store.drop_clusters_except({""})
        assert [c.id for c in store.clusters()] == ["c2"]
        assert isinstance(store.clusters()[0], ClusterRow) and Cluster  # members round-trip as a tuple
        assert store.clusters()[0].members == ("b.py",)
    finally:
        store.close()


def test_file_and_folder_views_tag_nodes_without_computing_clusters(
    ws: tuple[Services, str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    services, wid, root = ws
    files = services.module_graph(wid, level="file")["nodes"]
    assert not any("cluster" in n for n in files)  # none computed yet: no tags, and none computed now
    listing = services.clusters(wid)["clusters"]
    writes: list[str] = []
    monkeypatch.setattr(Store, "replace_clusters", lambda self, sub, rows: writes.append(sub))
    (root / "pay" / "p4.py").write_text("from pay.p0 import g0\n\ndef g4():\n    return g0()\n")
    index_workspace(services.workspaces.get(wid).root, services.workspaces.get(wid).store)
    tagged = {n["id"]: n.get("cluster") for n in services.module_graph(wid, level="file")["nodes"]}
    assert writes == []  # the file view did not compute clusters again
    assert tagged["pay/p0.py"] == next(c["id"] for c in listing if "pay/p0.py" in c["members"])
    assert tagged["pay/p4.py"] is None  # not in the clusters as last computed
    services.module_graph(wid, level="cluster")
    assert writes == [""]  # the cluster view did
