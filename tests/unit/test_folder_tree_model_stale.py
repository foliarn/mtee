"""A folder branch that is read again keeps its rows listed until the new ones arrive."""

from __future__ import annotations

from mtee.models.folder_tree_model import FolderTreeModel

ROOT = "root:r1"
CHILD = {"kind": "folder", "id": "folder:r1/a", "name": "a", "path": "a", "hasChildren": False}


def _model() -> FolderTreeModel:
    model = FolderTreeModel()
    model.set_roots(
        [{"id": "r1", "name": "Music", "path": "C:/Music", "availability": "available"}]
    )
    model.set_expanded(ROOT, True)
    model.set_branch(ROOT, [CHILD])
    return model


def _ids(model: FolderTreeModel) -> list[str]:
    return [str(row["id"]) for row in model.rows_snapshot()]


def test_an_invalidated_branch_keeps_its_rows_and_asks_for_a_new_read() -> None:
    model = _model()
    resets: list[bool] = []
    model.modelReset.connect(lambda: resets.append(True))
    removed: list[bool] = []
    model.rowsRemoved.connect(lambda *_: removed.append(True))

    model.invalidate_branch(ROOT)

    assert not model.branch_loaded(ROOT)
    assert _ids(model) == [ROOT, "folder:r1/a"]
    model.set_loading(ROOT, True)
    assert _ids(model) == [ROOT, "folder:r1/a"]
    assert not removed and not resets


def test_invalidate_all_keeps_rows_and_the_new_branch_replaces_them() -> None:
    model = _model()
    model.invalidate_all_branches()
    assert _ids(model) == [ROOT, "folder:r1/a"]
    assert not model.branch_loaded(ROOT)

    model.set_branch(ROOT, [{**CHILD, "id": "folder:r1/b", "name": "b", "path": "b"}])

    assert model.branch_loaded(ROOT)
    assert _ids(model) == [ROOT, "folder:r1/b"]


def test_a_branch_never_read_shows_the_loading_row() -> None:
    model = FolderTreeModel()
    model.set_roots(
        [{"id": "r1", "name": "Music", "path": "C:/Music", "availability": "available"}]
    )
    model.set_expanded(ROOT, True)
    model.set_loading(ROOT, True)
    assert _ids(model) == [ROOT, f"loading:{ROOT}"]
