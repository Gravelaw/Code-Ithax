"""Module clusters for the overview (ADPT-01, ADR-43)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.graph import clusters as gc
from codeithax.graph.clusters import Cluster, cluster_files, folder_of
from codeithax.index.indexer import index_workspace
from codeithax.mcp.lean import unpack
from codeithax.services.core import Services
from codeithax.store.repo import Store


def _ring(names: list[str], weight: int = 3) -> list[tuple[str, str, int]]:
    """Every file of a group linked to every other: a dense community."""
    return [(a, b, weight) for a in names for b in names if a < b]


A = [f"shop/cart/m{i}.py" for i in range(5)]
B = [f"shop/pay/m{i}.py" for i in range(5)]
LINKS = [*_ring(A), *_ring(B), (A[0], B[0], 1)]  # one weak link between the groups


def test_dense_groups_become_clusters_named_by_folder_and_most_linked_file() -> None:
    out = cluster_files("", A + B, LINKS)
    assert sorted(c.members for c in out) == [tuple(A), tuple(B)]
    named = {c.members: (c.name, c.folder) for c in out}
    assert named[tuple(A)] == ("cart: m0.py", "shop/cart")
    assert named[tuple(B)] == ("pay: m0.py", "shop/pay")
    assert cluster_files("", A + B, LINKS) == out  # the same input gives the same clusters
    assert cluster_files("", list(reversed(A + B)), list(reversed(LINKS))) == out


def test_a_cluster_keeps_its_id_while_most_of_its_files_stay() -> None:
    first = cluster_files("", A + B, LINKS)
    grown = [*A, "shop/cart/m5.py"]
    links = [*_ring(grown), *_ring(B), (A[0], B[0], 1)]
    second = cluster_files("", grown + B, links, previous=first)
    assert {c.id for c in second} == {c.id for c in first}
    assert (
        next(c for c in second if "shop/cart/m5.py" in c.members).id == next(c for c in first if A[0] in c.members).id
    )
    # Ids another sub-project uses are never taken, even by a new cluster.
    fresh = cluster_files("", A + B, LINKS, taken={c.id for c in first})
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
    out = cluster_files("", [*A, *B, hub], links)
    assert seen == [set(A + B)]  # the hub is left out of community detection (it slows it down)
    assert len(out) == 2
    assert hub in next(c for c in out if B[0] in c.members).members


def test_files_without_links_are_grouped_by_folder() -> None:
    loose = ["docs/a.py", "docs/b.py", "tools/x.py"]
    out = cluster_files("", A + loose, _ring(A))
    assert sorted(c.members for c in out) == [("docs/a.py", "docs/b.py"), tuple(A), ("tools/x.py",)]


def test_a_file_without_links_joins_the_group_with_most_files_near_it() -> None:
    near = ["shop/cart/__init__.py", "shop/__init__.py", "shop/pay/deep/down/x.py", "setup.py"]
    out = cluster_files("", A + B + near, LINKS)
    assert sorted(c.members for c in out) == [
        ("setup.py",),  # never by the root alone: that folder holds everything
        tuple(sorted([*A, "shop/__init__.py", "shop/cart/__init__.py"])),  # shop/: a tie, so the first group
        tuple(sorted([*B, "shop/pay/deep/down/x.py"])),
    ]


def test_files_linked_only_to_a_hub_are_grouped_by_folder_or_go_with_it() -> None:
    core, pair = "src/core.py", ("src/x.py", "src/y.py")
    plugins = [f"src/plugins/p{i:02}.py" for i in range(60)]
    files = [core, *pair, *plugins, "tools/only.py"]
    links = [(*pair, 1), *((p, core, 1) for p in plugins), ("tools/only.py", core, 1)]
    out = cluster_files("", files, links)
    # The pair is linked to none of them, so it stays a cluster of its own.
    assert sorted(c.members for c in out) == [(core, *plugins, "tools/only.py"), pair]


def test_a_cluster_is_named_by_places_in_the_file_tree() -> None:
    def name(links: list[tuple[str, str, int]]) -> str:
        [only] = cluster_files("", sorted({f for a, b, _n in links for f in (a, b)}), links)
        return only.name

    # The file most links meet at, not the first; the folder most of the code is in, not the common one.
    hub = [("web/ui/src/a.ts", "web/ui/src/z.ts", 2), ("web/ui/src/b.ts", "web/ui/src/z.ts", 2)]
    assert name(hub) == "ui: z.ts"  # src/ says where the code is, not what it is
    assert name([*hub, ("tools/x.py", "web/ui/src/z.ts", 1)]) == "ui: z.ts"
    # Tests and index files do not name code, however linked they are.
    more = [("web/ui/src/z.test.ts", "web/ui/src/a.ts", 3), ("web/ui/src/index.ts", "web/ui/src/a.ts", 3)]
    more += [("web/ui/src/z.test.ts", "web/ui/src/z.ts", 9), ("web/ui/src/index.ts", "web/ui/src/z.ts", 9)]
    assert name([*hub, *more]) == "ui: z.ts"
    assert name([("tests/test_a.py", "tests/test_b.py", 1)]) == "tests: test_a.py"  # nothing else to name it by
    assert name([("a.py", "b.py", 1)]) == "a.py"


def test_names_are_unique_and_folders_common() -> None:
    assert folder_of(["a/b/c.py", "a/b/d/e.py"]) == "a/b"
    assert folder_of(["a/x.py", "b/y.py"]) == "."
    out = cluster_files(
        "", ["x/a.py", "x/b.py", "x/c.py", "x/d.py"], [("x/a.py", "x/b.py", 1), ("x/c.py", "x/d.py", 1)]
    )
    assert sorted(c.name for c in out) == ["x: a.py", "x: c.py"]
    twins = [("a/x/m.py", "a/x/n.py", 1), ("b/x/m.py", "b/x/n.py", 1)]
    out = cluster_files("", ["a/x/m.py", "a/x/n.py", "b/x/m.py", "b/x/n.py"], twins)
    assert sorted(c.name for c in out) == ["x: m.py", "x: m.py 2"]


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
    assert (cart["folder"], cart["subproject"], cart["files"]) == ("cart", "", 5)  # with its empty __init__.py
    graph = services.module_graph(wid, level="cluster")
    assert graph["level"] == "cluster"
    node = next(n for n in graph["nodes"] if n["id"] == f"cluster:{cart['id']}")
    assert (node["name"], node["folder"], node["files"]) == (cart["name"], "cart", 5)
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


def test_a_dense_group_is_split_by_louvain_not_taken_out_whole_as_hubs() -> None:
    left = [f"left/f{i:02}.py" for i in range(60)]
    right = [f"right/f{i:02}.py" for i in range(60)]
    links = [*_ring(left, 1), *_ring(right, 1), (left[0], right[0], 1)]  # every file has degree 59 or more
    out = cluster_files("", left + right, links)
    assert sorted(c.members for c in out) == [tuple(left), tuple(right)]


def test_the_input_key_covers_files_links_and_pins() -> None:
    base = gc.input_key(A, LINKS)
    assert gc.input_key(A, LINKS) == base
    assert gc.input_key(A[1:], LINKS) != base and gc.input_key(A, LINKS[1:]) != base
    assert gc.input_key(A, LINKS, [Cluster("c1", "", "", "", (A[0],))]) != base


def test_a_pinned_cluster_keeps_its_id_and_files() -> None:
    pin = Cluster("cpinned", "", "", "", (A[0], A[1], B[0], "gone.py"))
    out = cluster_files("", A + B, LINKS, pinned=[pin])
    held = next(c for c in out if c.id == "cpinned")
    assert held.members == (A[0], A[1], B[0])  # files that no longer exist drop out
    rest = [c for c in out if c.id != "cpinned"]
    assert sorted(c.members for c in rest) == [tuple(A[2:]), tuple(B[1:])]  # the others clustered without it
    assert not {p for c in rest for p in c.members} & set(held.members)
    # An old cluster with the pinned id is not matched again.
    again = cluster_files("", A + B, LINKS, previous=out, pinned=[pin])
    assert again == out


def test_renames_and_pins_are_kept_while_clusters_are_computed_again(ws: tuple[Services, str, Path]) -> None:
    services, wid, root = ws
    listing = services.clusters(wid)["clusters"]
    cart = next(c for c in listing if "cart/m0.py" in c["members"])
    renamed = services.update_cluster(wid, cart["id"], name="  Shopping   cart ")
    assert (renamed["name"], renamed["auto_name"], renamed["renamed"], renamed["pinned"]) == (
        "Shopping cart",
        cart["name"],
        True,
        False,
    )
    graph = services.module_graph(wid, level="cluster")
    assert next(n for n in graph["nodes"] if n["id"] == f"cluster:{cart['id']}")["name"] == "Shopping cart"
    # An index rebuild loses the stored clusters, so a cluster that also gained a file gets a new id:
    # the rename moves with it, to the cluster that shares most of its files.
    (root / "cart" / "m4.py").write_text("from cart.m0 import f0\n\ndef f4():\n    return f0()\n")
    store = services.workspaces.get(wid).store
    index_workspace(services.workspaces.get(wid).root, store)
    store.replace_clusters("", [])
    grown = next(c for c in services.clusters(wid)["clusters"] if "cart/m0.py" in c["members"])
    assert grown["id"] != cart["id"] and "cart/m4.py" in grown["members"]
    assert grown["name"] == "Shopping cart" and grown["renamed"]
    stored = services.workspaces.get(wid).store.cluster_overrides()
    assert [(o.id, o.members) for o in stored] == [(grown["id"], tuple(grown["members"]))]  # it followed
    # '' gives the computed name back, and with no pin the override is gone.
    back = services.update_cluster(wid, grown["id"], name="")
    assert (back["name"], back["renamed"]) == (grown["auto_name"], False)
    assert services.workspaces.get(wid).store.cluster_overrides() == []


def test_a_pinned_cluster_keeps_its_files_when_links_change(ws: tuple[Services, str, Path]) -> None:
    services, wid, root = ws
    pay = next(c for c in services.clusters(wid)["clusters"] if "pay/p0.py" in c["members"])
    assert services.update_cluster(wid, pay["id"], pinned=True)["pinned"]
    # p3 now calls only the cart files: unpinned, it would move to the cart cluster.
    (root / "pay" / "p3.py").write_text(
        "".join(f"from cart.m{i} import f{i}\n" for i in range(4)) + "\ndef g3():\n    return f0() + f1() + f2()\n"
    )
    (root / "pay" / "p2.py").write_text("def g2():\n    return 2\n")
    index_workspace(services.workspaces.get(wid).root, services.workspaces.get(wid).store)
    after = next(c for c in services.clusters(wid)["clusters"] if c["id"] == pay["id"])
    assert sorted(after["members"]) == sorted(pay["members"]) and after["pinned"]
    unpinned = services.update_cluster(wid, pay["id"], pinned=False)
    assert not unpinned["pinned"] and services.workspaces.get(wid).store.cluster_overrides() == []


def test_a_cluster_is_named_again_when_its_links_meet_elsewhere(ws: tuple[Services, str, Path]) -> None:
    services, wid, root = ws
    before = next(c for c in services.clusters(wid)["clusters"] if "pay/p0.py" in c["members"])
    assert before["name"] == "pay: p0.py"
    for i in (0, 1, 3):
        (root / "pay" / f"p{i}.py").write_text(f"from pay.p2 import g2\n\n\ndef g{i}():\n    return g2()\n")
    index_workspace(services.workspaces.get(wid).root, services.workspaces.get(wid).store)
    after = next(c for c in services.clusters(wid)["clusters"] if "pay/p0.py" in c["members"])
    assert after["id"] == before["id"] and after["name"] == "pay: p2.py"


def test_changing_an_unknown_cluster_or_a_long_name_is_refused(ws: tuple[Services, str, Path]) -> None:
    services, wid, _ = ws
    with pytest.raises(CodeIthaxError) as e:
        services.update_cluster(wid, "nope", name="x")
    assert e.value.code == "not_found"
    some = services.clusters(wid)["clusters"][0]["id"]
    with pytest.raises(CodeIthaxError) as e:
        services.update_cluster(wid, some, name="x" * 201)
    assert e.value.code == "bad_request"


def test_each_store_computes_under_its_own_lock(tmp_path: Path) -> None:
    from codeithax.services import clusters as sc

    one, two = Store(tmp_path / "a"), Store(tmp_path / "b")
    try:
        assert sc._lock(one) is sc._lock(one) and sc._lock(one) is not sc._lock(two)
    finally:
        one.close()
        two.close()


async def test_list_clusters_over_mcp(ws: tuple[Services, str, Path]) -> None:
    import json

    from codeithax.mcp.server import LocalBackend, build_mcp

    services, wid, _ = ws
    cart = next(c for c in services.clusters(wid)["clusters"] if "cart/m0.py" in c["members"])
    services.update_cluster(wid, cart["id"], name="Shop")
    res = await build_mcp(LocalBackend(services)).call_tool("list_clusters", {"workspace": wid, "path_prefix": "cart"})
    sc = getattr(res, "structuredContent", None)
    out = sc.get("result", sc) if sc else unpack(json.loads(res.content[0].text))
    got = {c["id"]: (c["name"], c["auto_name"]) for c in out["clusters"]}
    assert got[cart["id"]] == ("Shop", cart["name"])
    assert all(any(p.startswith("cart/") for p in c["members"]) for c in out["clusters"])


def test_a_rename_keeps_the_cluster_that_kept_its_id(tmp_path: Path) -> None:
    from codeithax.services import clusters as sc
    from codeithax.store.repo import ClusterOverride, ClusterRow

    store = Store(tmp_path / "d")
    try:
        one = ClusterOverride("c1", "", "One", False, tuple(A))
        two = ClusterOverride("c2", "", "Two", False, tuple(B))
        store.put_cluster_override(one)
        store.put_cluster_override(two)
        # c1 and c2 merged into one cluster that kept the id c2; each shares half of its files.
        merged = [ClusterRow("c2", "", "shop", "shop", tuple(sorted(A + B)), "k")]
        assert [r.name for r in sc._apply(store, merged, [one, two])] == ["Two"]
    finally:
        store.close()


def test_a_rename_that_matches_no_cluster_is_kept_until_one_does(tmp_path: Path) -> None:
    from codeithax.services import clusters as sc
    from codeithax.store.repo import ClusterOverride, ClusterRow

    store = Store(tmp_path / "d")
    try:
        gone = ClusterOverride("c9", "", "Payments", False, tuple(B))
        store.put_cluster_override(gone)
        others = [ClusterRow("c1", "", "cart", "shop/cart", tuple(A), "k")]
        assert [r.name for r in sc._apply(store, others, store.cluster_overrides())] == ["cart"]
        assert store.cluster_overrides() == [gone]  # kept, unshown
        back = [*others, ClusterRow("cnew", "", "pay", "shop/pay", tuple(B), "k")]
        assert [r.name for r in sc._apply(store, back, store.cluster_overrides())] == ["cart", "Payments"]
        assert [(o.id, o.name) for o in store.cluster_overrides()] == [("cnew", "Payments")]  # moved with it
    finally:
        store.close()


def test_a_change_reads_the_override_under_the_same_hold_as_the_clusters(
    ws: tuple[Services, str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    from codeithax.services import clusters as sc

    services, wid, _ = ws
    store = services.workspaces.get(wid).store
    cid = services.clusters(wid)["clusters"][0]["id"]
    services.update_cluster(wid, cid, name="Kept")
    held: list[bool] = []
    compute = sc.ensure

    def spy(st: Store) -> object:
        rows = compute(st)  # then, still inside the change, may another caller take the lock?
        free = [False]

        def probe() -> None:
            if sc._lock(store).acquire(timeout=0):
                free[0] = True
                sc._lock(store).release()

        t = threading.Thread(target=probe)
        t.start()
        t.join()
        held.append(not free[0])
        return rows

    monkeypatch.setattr(sc, "ensure", spy)
    out = services.update_cluster(wid, cid, pinned=True)
    assert held and all(held)  # no other caller could move the rename in between
    assert (out["name"], out["pinned"]) == ("Kept", True)
