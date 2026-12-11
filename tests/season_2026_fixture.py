"""Recreate the standings and race results between Qatar and Abu Dhabi from saved race data."""
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import sqlite3


@contextmanager
def after_qatar(stats, generator=None, connection=None):
    original = stats.RAW
    history = original.parents[1] / "2026" / "history"
    with TemporaryDirectory() as folder, ExitStack() as stack:
        raw = Path(folder)
        for source in original.iterdir():
            if source.name not in {"standings", "results"}:
                (raw / source.name).symlink_to(source, target_is_directory=source.is_dir())
        for name in ("standings", "results"):
            target = raw / name
            target.mkdir()
            for source in (original / name).iterdir():
                if source.name not in {"driver-2026.json", "constructor-2026.json", "2026-23.json"}:
                    (target / source.name).symlink_to(source)
        for kind in ("driver", "constructor"):
            doc = json.loads((history / f"2026-12-01-{kind}-standings.json").read_text())["standings"]
            assert doc["round"] == "22"
            (raw / "standings" / f"{kind}-2026.json").write_text(json.dumps(doc))
        stack.enter_context(patch.object(stats, "RAW", raw))
        stack.enter_context(patch.object(stats, "COMPLETED", None))
        if generator is not None:
            stack.enter_context(patch.object(generator, "RAW", raw))
        if connection is None:
            yield
            return

        con = sqlite3.connect(":memory:")
        stack.callback(con.close)
        connection.backup(con)
        con.row_factory = sqlite3.Row
        con.execute("DELETE FROM results WHERE season=2026 AND round=23")
        con.execute("UPDATE seasons SET status='in_progress' WHERE year=2026")
        for row in json.loads((raw / "standings/driver-2026.json").read_text())["DriverStandings"]:
            con.execute("UPDATE driver_standings SET position=?, position_text=?, points=?, wins=? "
                        "WHERE season=2026 AND driver_id=?",
                        (row["position"], row["positionText"], row["points"], row["wins"], row["Driver"]["driverId"]))
        yield con
