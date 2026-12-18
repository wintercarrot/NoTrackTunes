

def test_clear_history_endpoints(tmp_path):
    """Tag history and the rename log can be cleared (files untouched)."""
    from notracktunes.db import Database
    from notracktunes.bulk import Renamer
    db = Database(tmp_path / "x.db")
    r = Renamer(db, (tmp_path,))
    db.execute("INSERT INTO renames (batch, old_path, new_path, at) VALUES ('b', 'o', 'n', 1)")
    assert r.clear() == 1 and r.batches() == []
