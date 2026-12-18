import ast
from io import StringIO
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

BACKEND = Path(__file__).resolve().parents[2]


def test_migration_revision_ids_are_unique_before_alembic_loads_them() -> None:
    revisions: dict[str, Path] = {}
    for path in (BACKEND / "app/db/migrations/versions").glob("*.py"):
        if path.name.startswith("_"):
            continue
        module = ast.parse(path.read_text(encoding="utf-8"))
        declared = [
            node.value
            for node in module.body
            if isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "revision"
        ]
        declared.extend(
            node.value
            for node in module.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == "revision" for target in node.targets
            )
        )
        assert len(declared) == 1, path.name
        revision = ast.literal_eval(declared[0])
        assert isinstance(revision, str)
        assert revision not in revisions, (
            f"Duplicate {revision}: {revisions.get(revision)} and {path}"
        )
        revisions[revision] = path


def test_canonical_graph_keeps_planner_0006_and_places_task_change_after_it() -> None:
    script = ScriptDirectory.from_config(Config(str(BACKEND / "alembic.ini")))
    assert script.get_heads() == ["0015_merge_calendar_events"]
    planner = script.get_revision("0006")
    tasks = script.get_revision("0007")
    assert planner is not None and tasks is not None
    assert Path(planner.path).name == "0006_planner_integration.py"
    assert planner.down_revision == "0005" and tasks.down_revision == "0006"
    receipts = script.get_revision("0008")
    assert receipts is not None and receipts.down_revision == "0007"
    date_lock = script.get_revision("0009")
    assert date_lock is not None and date_lock.down_revision == "0008"
    oauth = script.get_revision("0010_oauth_identities")
    assert oauth is not None and oauth.down_revision == "0009"
    registration = script.get_revision("0011_oauth_registration")
    assert registration is not None and registration.down_revision == "0010_oauth_identities"
    settings = script.get_revision("0010")
    assert settings is not None and settings.down_revision == "0009"
    merged = script.get_revision("0012_merge_oauth_profile")
    assert merged is not None and set(merged.down_revision) == {"0010", "0011_oauth_registration"}
    history = script.get_revision("0013_protect_schedule_history")
    assert history is not None and history.down_revision == "0012_merge_oauth_profile"
    calendars = script.get_revision("0014_calendar_storage")
    assert calendars is not None and calendars.down_revision == "0013_protect_schedule_history"
    events = script.get_revision("0014_imported_events")
    assert events is not None and events.down_revision == "0013_protect_schedule_history"
    merge = script.get_revision("0015_merge_calendar_events")
    assert merge is not None
    assert set(merge.down_revision) == {"0014_calendar_storage", "0014_imported_events"}
    assert len(list(script.walk_revisions())) == 17


def test_profile_settings_migration_renders_defaults_constraints_and_downgrade() -> None:
    output = StringIO()
    config = Config(str(BACKEND / "alembic.ini"), output_buffer=output)
    config.attributes["configure_logger"] = False
    config.set_main_option("sqlalchemy.url", "postgresql+asyncpg://test:test@localhost/test")
    command.upgrade(config, "0009:0010", sql=True)
    sql = output.getvalue()
    for field, default in (
        ("short_break_duration_min", 15),
        ("long_break_duration_min", 30),
        ("short_break_after_min", 90),
        ("long_break_after_min", 120),
        ("intensity_gap_min", 10),
    ):
        assert f"ADD COLUMN {field} SMALLINT DEFAULT {default} NOT NULL" in sql
    for constraint in ("break_durations", "break_thresholds", "intensity_gap_range"):
        assert f"ADD CONSTRAINT ck_user_profiles_{constraint} CHECK" in sql
    output.truncate(0)
    output.seek(0)
    command.downgrade(config, "0010:0009", sql=True)
    assert output.getvalue().count("DROP COLUMN") == 5
    assert output.getvalue().count("DROP CONSTRAINT") == 3
