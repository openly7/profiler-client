"""The reports kept on this machine, for My reports in ``profiler-client app``.

Each report ``app`` made or ``open`` opened is kept in ``~/.local/share/profiler-client/reports/``, outside the
installed package, so an upgrade of the client leaves it there. ``<id>.json`` is the report as it came from Openly7,
its names still pseudonyms unless the dataset kept them; ``<id>.about.json`` is its name, when it was made, its
datasets' hashes, whether Compare is on for it, and which of its fixes the user said they made. The id is the SHA-256 of the report, as for the decisions about it. Nothing is sent anywhere.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from .pseudonym import TOKEN
from .report import decisions_dir, last_report_path, task_dir, write_owner_only

VERSION = 1
LOCK = threading.Lock()  # held by the app around each change and read, as its requests run side by side. Taken last
MAX_NAME = 120
ID = re.compile(r"[a-f0-9]{64}")
COMPARE = re.compile(rb'"compare_reports"\s*:\s*true')  # in a JSON string its quotes would be escaped
# a file name that says nothing about what is in it: a downloaded report, or a coding agent's session
_SAYS_NOTHING = re.compile(r"report[\s()\d_-]*|rollout-.*|[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}|", re.IGNORECASE)


def reports_dir() -> Path:
    return last_report_path().parent / "reports"


def report_id(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _path(report: Any) -> Path:
    if not isinstance(report, str) or not ID.fullmatch(report):
        raise ValueError("there is no such report")
    return reports_dir() / f"{report}.json"


def _about_path(report: str) -> Path:
    return reports_dir() / f"{report}.about.json"


def clean_name(name: Any) -> str:
    text = "".join(c if c.isprintable() else " " for c in name) if isinstance(name, str) else ""
    return " ".join(text.split())[:MAX_NAME].strip()


def files_name(labels: list[str]) -> str:
    """What the trace files of one report are called together: the file, the folder or ZIP they came in, or the
    first of them and how many more."""
    parts = [label.replace("\\", "/").strip("/").split("/") for label in labels]
    if not parts:
        return ""
    if len(parts) > 1 and all(len(p) > 1 for p in parts) and len({p[0] for p in parts}) == 1:
        return _stem(parts[0][0])
    return _stem(parts[0][-1]) + (f" and {len(parts) - 1:,} more" if len(parts) > 1 else "")


def _stem(name: str) -> str:
    return re.sub(r"\.(jsonl?|zip)$", "", name, flags=re.IGNORECASE)


def name_for(files: str, report: dict) -> str:
    """The name a report starts with: its files' name, or its workflow's when that says nothing. ``report``
    has its names restored."""
    if not _SAYS_NOTHING.fullmatch(files):
        return clean_name(files) or "Report"
    overview, observe = (report.get(k) if isinstance(report.get(k), dict) else {} for k in ("overview", "observe"))
    workflows = next((w for w in (overview.get("workflows"), observe.get("workflows")) if isinstance(w, list) and w), [])
    first = workflows[0].get("name") if workflows and isinstance(workflows[0], dict) else None
    workflow = clean_name(observe.get("selected_workflow") or first)
    if not workflow or TOKEN.search(workflow):
        return "Report"
    more = len(workflows) - 1
    return workflow + (f" and {more:,} more" if more > 0 else "")


def keep(raw: bytes, name: str, datasets: list[str], created: float | None = None) -> bool:
    """Keep a report, owner-only (0600). One already kept stays as it is, with the name the user gave it. False when
    the disk can't be written, which doesn't stop the report being shown."""
    report = report_id(raw)
    path = _path(report)
    part = path.with_name(f"{report}.{os.getpid()}.part")
    try:
        if path.is_file():
            return True
        write_owner_only(_about_path(report), json.dumps(
            {"version": VERSION, "name": clean_name(name) or "Report", "created": created or time.time(),
             "datasets": datasets, "compare": bool(COMPARE.search(raw))}, ensure_ascii=False))
        part.unlink(missing_ok=True)
        with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), "wb") as f:
            f.write(raw)
        os.replace(part, path)  # listed only once it is whole
        return True
    except OSError:
        for old in (part, _about_path(report)):
            try:
                old.unlink(missing_ok=True)
            except OSError:
                pass
        try:
            path.parent.rmdir()  # only when it holds nothing
        except OSError:
            pass
        return False


def _about(path: Path) -> dict:
    """What is known of the report at ``path``. Without a readable note, its file's time."""
    try:
        data = json.loads(_about_path(path.stem).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        data = {}
    data = data if isinstance(data, dict) else {}
    created = data.get("created")
    good = isinstance(created, (int, float)) and not isinstance(created, bool) and 0 < created < 1e11
    done = data.get("done") if isinstance(data.get("done"), list) else []
    return {"name": clean_name(data.get("name")) or "Report", "created": created if good else path.stat().st_mtime,
            "datasets": data.get("datasets") if isinstance(data.get("datasets"), list) else None,
            "compare": data["compare"] if isinstance(data.get("compare"), bool) else None,
            "done": [x for x in done if isinstance(x, str)]}


def _change(path: Path, **changed: Any) -> None:
    about = {k: v for k, v in _about(path).items() if v is not None}
    part = path.with_name(f"{path.stem}.{os.getpid()}.about.part")  # a full disk leaves the old note whole
    try:
        write_owner_only(part, json.dumps({"version": VERSION, **about, **changed}, ensure_ascii=False))
        os.replace(part, _about_path(path.stem))
    finally:
        part.unlink(missing_ok=True)


def _paths() -> list[Path]:
    return [p for p in sorted(reports_dir().glob("*.json")) if ID.fullmatch(p.stem)]


def listed() -> list[dict]:
    """The kept reports, newest first."""
    found = []
    for path in _paths():
        try:
            about = _about(path)
            if about["compare"] is None:  # kept by an older client: look once, and remember it
                about["compare"] = bool(COMPARE.search(path.read_bytes()))
                with contextlib.suppress(OSError):  # a disk that can't be written still lists the report
                    _change(path, compare=about["compare"])
            found.append({"id": path.stem, "name": about["name"], "created": about["created"], "size": path.stat().st_size,
                          "compare": about["compare"]})
        except OSError:  # deleted meanwhile
            continue
    return sorted(found, key=lambda r: r["created"], reverse=True)


def read(report: Any) -> bytes:
    try:
        return _path(report).read_bytes()
    except FileNotFoundError:
        raise ValueError("this report is no longer on this computer") from None


def name_of(report: str) -> str:
    return _about(_path(report))["name"]


def rename(report: Any, name: Any) -> None:
    path = _path(report)
    if not path.is_file():
        raise ValueError("this report is no longer on this computer")
    name = clean_name(name)
    if not name:
        raise ValueError("a report needs a name")
    _change(path, name=name)


def done(report: Any) -> list[str]:
    """The findings of this report whose fix the user said they made."""
    return _about(_path(report))["done"]


def set_done(report: Any, finding: str, made: bool) -> None:
    path = _path(report)
    if not path.is_file():
        raise ValueError("this report is no longer on this computer")
    _change(path, done=sorted({*_about(path)["done"], finding} - (set() if made else {finding})))


def last_id() -> str | None:
    """The report the client showed last."""
    try:
        return report_id(last_report_path().read_bytes())
    except OSError:
        return None


def adopt_last() -> None:
    """Add the report shown last to the kept ones when it isn't there: an older client kept only that one, and the
    next report shown replaces it."""
    from .cli import parse_report, restore_names  # cli imports this module
    try:
        raw, shown = last_report_path().read_bytes(), last_report_path().stat().st_mtime
        if not _path(report_id(raw)).is_file():
            data, _, _, hashes, _ = restore_names(parse_report(raw))
            keep(raw, name_for("", data), hashes, shown)
    except (OSError, ValueError, TypeError):  # none, or not a report
        pass


def delete(report: Any) -> None:
    """Delete one report, the decisions about it and its task. The name list stays: a downloaded JSON of the report
    still opens with its names, until ``forget``."""
    path = _path(report)
    if last_id() == path.stem:  # first: what is left of a last report would be listed again
        last_report_path().unlink(missing_ok=True)
    path.unlink(missing_ok=True)
    _about_path(path.stem).unlink(missing_ok=True)
    (decisions_dir() / f"{path.stem}.json").unlink(missing_ok=True)
    shutil.rmtree(task_dir(path.stem), ignore_errors=True)


def forget(payload_sha256: str | None = None, everything: bool = False) -> int:
    """Delete every kept report, or those made from one dataset. Returns how many."""
    from .cli import _dataset_hashes, parse_report  # cli imports this module
    count = 0
    for path in _paths():
        if not everything:
            datasets = _about(path)["datasets"]
            if datasets is None:
                try:
                    datasets = _dataset_hashes(parse_report(path.read_bytes()))
                except (ValueError, TypeError):
                    continue
            if not payload_sha256 or payload_sha256 not in datasets:
                continue
        path.unlink(missing_ok=True)
        _about_path(path.stem).unlink(missing_ok=True)
        count += 1
    return count
