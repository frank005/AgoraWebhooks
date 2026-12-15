import sqlite3


def test_missing_columns_are_added(tmp_path, monkeypatch):
    """An older database (fewer columns) gets new model columns on startup."""
    from sqlalchemy import create_engine
    import database
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE channel_sessions (id INTEGER PRIMARY KEY, app_id VARCHAR(50) NOT NULL, "
                "channel_name VARCHAR(255) NOT NULL, uid INTEGER NOT NULL, join_time DATETIME NOT NULL)")
    con.commit(); con.close()
    monkeypatch.setattr(database, "engine", create_engine(f"sqlite:///{path}"))
    database.create_tables()
    database.create_tables()  # idempotent
    cols = {r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(channel_sessions)")}
    assert {"last_client_seq", "is_host", "role_switches", "sid"} <= cols


def test_wal_mode_enabled(client):
    import database
    with database.engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
