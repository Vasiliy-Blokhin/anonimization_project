from app.storage import db_name_for

from conftest import requires_pg

pytestmark = requires_pg


def test_project_lifecycle(manager, tmp_path):
    p1 = manager.create_project("Проект А", str(tmp_path / "a"))
    p2 = manager.create_project("Проект А", str(tmp_path / "b"))   # дубль имени
    assert p1["slug"] != p2["slug"]
    assert len(manager.list_projects()) == 2
    assert manager.get_project(p1["slug"])["name"] == "Проект А"
    assert p1["dbname"].startswith("anontest_")
    assert manager.delete_project(p1["slug"])
    assert not manager.delete_project("missing")
    assert len(manager.list_projects()) == 1


def test_separate_db_per_project(manager, tmp_path):
    a = manager.create_project("A", str(tmp_path / "a"))
    b = manager.create_project("B", str(tmp_path / "b"))
    assert a["dbname"] != b["dbname"]


def test_db_name_for_ascii():
    assert db_name_for("e2e-demo") == "anon_e2e-demo"
    pure = db_name_for("проект-Демо", "t_")
    assert pure == "t_project"
    assert all(c.isascii() for c in pure)


def test_changes_roundtrip(manager, tmp_path):
    project = manager.create_project("Журнал", str(tmp_path / "x"))
    storage = manager.storage_for(project["slug"])
    sid = storage.create_session("code", "apply")
    storage.add_change(session_id=sid, scope="code", path="a.py",
                       kind="identifier", original="customer_name", replaced="d1_name", line=3)
    storage.add_change(session_id=sid, scope="db", path="s.t.c",
                       kind="column", original="customer_id", replaced="fld_1_id")
    assert storage.count_changes() == 2
    assert storage.count_changes(scope="code") == 1
    code_changes = storage.list_changes(scope="code")
    assert code_changes[0]["original"] == "customer_name"

    n = storage.mark_scope_restored("code")
    assert n == 1
    assert storage.count_changes(scope="code", status="applied") == 0
    assert storage.count_changes(scope="db", status="applied") == 1
    storage.close()


def test_file_backups(manager, tmp_path):
    project = manager.create_project("Бэкапы", str(tmp_path / "x"))
    storage = manager.storage_for(project["slug"])
    sid = storage.create_session("code", "apply")
    storage.save_file_backup("src/a.py", "original content", sid)
    storage.save_file_backup("src/a.py", "updated content", sid)  # upsert
    backups = storage.list_file_backups(sid)
    assert backups == [("src/a.py", "updated content")]
    storage.close()


def test_pg_object_backups(manager, tmp_path):
    project = manager.create_project("Объекты", str(tmp_path / "x"))
    storage = manager.storage_for(project["slug"])
    sid = storage.create_session("db", "apply")
    storage.save_pg_object_backup(
        session_id=sid, obj_type="view", schema_name="billing",
        name="v_customer_summary", definition="CREATE VIEW ... AS SELECT 1")
    backups = storage.list_pg_object_backups(sid)
    assert len(backups) == 1
    assert backups[0]["definition"].startswith("CREATE VIEW")
    storage.close()


def test_meta(manager, tmp_path):
    project = manager.create_project("Мета", str(tmp_path / "x"))
    storage = manager.storage_for(project["slug"])
    storage.set_meta("keywords", "customer, invoice")
    storage.set_meta("keywords", "customer")  # upsert
    assert storage.get_meta("keywords") == "customer"
    assert storage.get_meta("missing", "default") == "default"
    storage.close()
