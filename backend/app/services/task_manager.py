from __future__ import annotations

from datetime import datetime, timezone
import threading
import time
from typing import Any, Callable
import uuid


class TaskBusyError(RuntimeError):
    """Raised when a sourcing/background task is already running."""

    def __init__(self, active_snapshot: dict[str, Any]) -> None:
        self.active_snapshot = active_snapshot
        super().__init__(
            f"Another job is already running: {active_snapshot.get('title') or active_snapshot.get('kind')}."
        )


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class TaskContext:
    """Thread-safe progress reporter handed to a background task worker."""

    def __init__(self, manager: "TaskManager", task_id: str) -> None:
        self._manager = manager
        self.task_id = task_id

    @property
    def cancel_requested(self) -> bool:
        return self._manager._is_cancel_requested(self.task_id)

    def set_plan(self, *, total: int, phase: str = "") -> None:
        self._manager._update(self.task_id, total=max(0, total), phase=phase or None)

    def set_phase(self, phase: str, *, total: int | None = None) -> None:
        self._manager._update(self.task_id, phase=phase, total=total)

    def set_current(self, label: str, *, total: int | None = None) -> None:
        self._manager._update(self.task_id, current_label=label, total=total)

    def record_step(self, entry: dict[str, Any], *, increment_done: bool = True) -> None:
        self._manager._record_step(self.task_id, entry, increment_done=increment_done)

    def set_summary(self, summary: dict[str, Any]) -> None:
        self._manager._update(self.task_id, summary=summary)


def _empty_kafka_stats() -> dict[str, int]:
    return {"boards": 0, "fetched": 0, "added": 0, "merged": 0, "filtered_out": 0, "errors": 0}


class TaskManager:
    """In-memory single-flight background task runner surviving tab switches & browser refreshes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state: dict[str, Any] = {
            "task_id": None,
            "kind": "",
            "title": "",
            "status": "idle",  # idle | running | completed | cancelled | failed
            "phase": "",
            "done": 0,
            "total": 0,
            "current_label": "",
            "logs": [],
            "kafka_stats": _empty_kafka_stats(),
            "kafka_run_id": "",
            "kafka_expected": 0,
            "summary": None,
            "error": "",
            "started_at": None,
            "finished_at": None,
            "cancel_requested": False,
        }
        self._kafka_done_ids: set[str] = set()
        self._kafka_error_labels: list[str] = []

    def _copy_state_locked(self) -> dict[str, Any]:
        return {
            **self._state,
            "logs": list(self._state["logs"]),
            "kafka_stats": dict(self._state.get("kafka_stats") or _empty_kafka_stats()),
        }

    def get_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._copy_state_locked()

    def is_running(self) -> bool:
        with self._lock:
            return self._state["status"] == "running"

    def acquire_stream_slot(self, *, kind: str, title: str, initial_phase: str = "Streaming...") -> str:
        """Reserve single-flight lock for a synchronous SSE endpoint (prevents double sync)."""
        with self._lock:
            if self._state["status"] == "running":
                raise TaskBusyError(self._copy_state_locked())
            task_id = uuid.uuid4().hex[:12]
            self._state = {
                "task_id": task_id,
                "kind": kind,
                "title": title,
                "status": "running",
                "phase": initial_phase,
                "done": 0,
                "total": 0,
                "current_label": "",
                "logs": [],
                "kafka_stats": _empty_kafka_stats(),
                "kafka_run_id": "",
                "kafka_expected": 0,
                "summary": None,
                "error": "",
                "started_at": _utc_iso(),
                "finished_at": None,
                "cancel_requested": False,
            }
            self._kafka_done_ids = set()
            self._kafka_error_labels = []
            return task_id

    def release_stream_slot(self, task_id: str, *, status: str = "completed", phase: str = "Completed", error: str = "") -> None:
        with self._lock:
            if self._state["task_id"] != task_id:
                return
            self._state["status"] = status
            self._state["phase"] = phase
            self._state["error"] = error[:400] if error else ""
            self._state["current_label"] = ""
            self._state["finished_at"] = _utc_iso()

    def request_cancel(self) -> dict[str, Any]:
        with self._lock:
            if self._state["status"] == "running":
                self._state["cancel_requested"] = True
                self._state["phase"] = "Cancelling after current step..."
            return self._copy_state_locked()

    def clear_finished(self) -> dict[str, Any]:
        with self._lock:
            if self._state["status"] != "running":
                self._state = {
                    "task_id": None,
                    "kind": "",
                    "title": "",
                    "status": "idle",
                    "phase": "",
                    "done": 0,
                    "total": 0,
                    "current_label": "",
                    "logs": [],
                    "kafka_stats": _empty_kafka_stats(),
                    "kafka_run_id": "",
                    "kafka_expected": 0,
                    "summary": None,
                    "error": "",
                    "started_at": None,
                    "finished_at": None,
                    "cancel_requested": False,
                }
                self._kafka_done_ids = set()
                self._kafka_error_labels = []
            return self._copy_state_locked()

    def start_task(
        self,
        *,
        kind: str,
        title: str,
        worker: Callable[[TaskContext], dict[str, Any] | None],
        initial_phase: str = "Starting...",
    ) -> dict[str, Any]:
        with self._lock:
            if self._state["status"] == "running":
                raise TaskBusyError(self._copy_state_locked())
            task_id = uuid.uuid4().hex[:12]
            self._state = {
                "task_id": task_id,
                "kind": kind,
                "title": title,
                "status": "running",
                "phase": initial_phase,
                "done": 0,
                "total": 0,
                "current_label": "",
                "logs": [],
                "kafka_stats": _empty_kafka_stats(),
                "kafka_run_id": "",
                "kafka_expected": 0,
                "summary": None,
                "error": "",
                "started_at": _utc_iso(),
                "finished_at": None,
                "cancel_requested": False,
            }
            self._kafka_done_ids = set()
            self._kafka_error_labels = []
            snapshot = {**self._state, "logs": []}

        ctx = TaskContext(self, task_id)

        def _runner() -> None:
            t0 = time.monotonic()
            try:
                result = worker(ctx)
                with self._lock:
                    if self._state["task_id"] != task_id:
                        return
                    was_cancelled = bool(self._state["cancel_requested"])
                    if result is not None:
                        self._state["summary"] = result
                    self._state["current_label"] = ""
                    self._state["finished_at"] = _utc_iso()
                    self._state["duration_ms"] = int((time.monotonic() - t0) * 1000)
                    if was_cancelled:
                        self._state["status"] = "cancelled"
                        self._state["phase"] = "Cancelled — completed steps saved"
                    else:
                        self._state["status"] = "completed"
                        if self._state["total"] > 0 and self._state["done"] < self._state["total"]:
                            self._state["done"] = self._state["total"]
                        err_cnt = 0
                        if isinstance(self._state["summary"], dict):
                            errs = self._state["summary"].get("errors")
                            if isinstance(errs, list):
                                err_cnt = len(errs)
                        self._state["phase"] = (
                            f"Completed with {err_cnt} warning/error(s)" if err_cnt > 0 else "Completed cleanly"
                        )
            except Exception as exc:
                with self._lock:
                    if self._state["task_id"] != task_id:
                        return
                    self._state["status"] = "failed"
                    self._state["phase"] = "Failed"
                    self._state["error"] = str(exc)[:400]
                    self._state["current_label"] = ""
                    self._state["finished_at"] = _utc_iso()
                    self._state["duration_ms"] = int((time.monotonic() - t0) * 1000)

        thread = threading.Thread(target=_runner, name=f"task-{kind}-{task_id}", daemon=True)
        thread.start()
        return snapshot

    def _is_cancel_requested(self, task_id: str) -> bool:
        with self._lock:
            return self._state["task_id"] == task_id and bool(self._state["cancel_requested"])

    def _update(
        self,
        task_id: str,
        *,
        phase: str | None = None,
        total: int | None = None,
        current_label: str | None = None,
        summary: dict[str, Any] | None = None,
    ) -> None:
        with self._lock:
            if self._state["task_id"] != task_id:
                return
            if phase is not None:
                self._state["phase"] = phase
            if total is not None:
                self._state["total"] = max(0, total)
            if current_label is not None:
                self._state["current_label"] = current_label
            if summary is not None:
                self._state["summary"] = summary

    def begin_kafka_run(self, run_id: str, expected: int) -> None:
        """Register the active scatter-gather Kafka run so jobs.raw replies correlate strictly to it."""
        with self._lock:
            self._state["kafka_run_id"] = run_id
            self._state["kafka_expected"] = max(0, int(expected))
            self._state["kafka_stats"] = _empty_kafka_stats()
            self._kafka_done_ids = set()
            self._kafka_error_labels = []

    def update_kafka_expected(self, run_id: str, expected: int) -> None:
        """Adjust expected count without resetting already-received replies (e.g. partial relay failure)."""
        with self._lock:
            if self._state.get("kafka_run_id") == run_id:
                self._state["kafka_expected"] = max(0, int(expected))

    def get_kafka_progress(self, run_id: str) -> dict[str, Any]:
        """Return correlated completion progress, counters, and error summaries for run_id."""
        with self._lock:
            if self._state.get("kafka_run_id") != run_id:
                return {
                    "done": 0,
                    "expected": 0,
                    "stats": _empty_kafka_stats(),
                    "errors": [],
                }
            return {
                "done": len(self._kafka_done_ids),
                "expected": int(self._state.get("kafka_expected") or 0),
                "stats": dict(self._state.get("kafka_stats") or _empty_kafka_stats()),
                "errors": list(self._kafka_error_labels),
            }

    def record_kafka_ingest(
        self,
        entry: dict[str, Any],
        *,
        run_id: str = "",
        command_id: str = "",
        fetched: int = 0,
        added: int = 0,
        merged: int = 0,
        filtered_out: int = 0,
        is_error: bool = False,
        increment_done: bool = False,
    ) -> None:
        """Record a jobs.raw result correlated to the active Kafka run (idempotent per command_id)."""
        with self._lock:
            if self._state["task_id"] is None:
                return
            active_run = str(self._state.get("kafka_run_id") or "")
            if not active_run or run_id != active_run:
                # Ignore stale/unscoped messages when no matching Kafka run is active.
                return
            if command_id:
                if command_id in self._kafka_done_ids:
                    return
                self._kafka_done_ids.add(command_id)
            ks = self._state.setdefault("kafka_stats", _empty_kafka_stats())
            ks["boards"] += 1
            ks["fetched"] += max(0, int(fetched))
            ks["added"] += max(0, int(added))
            ks["merged"] += max(0, int(merged))
            ks["filtered_out"] += max(0, int(filtered_out))
            if is_error:
                ks["errors"] += 1
                err_txt = entry.get("error") or "error"
                self._kafka_error_labels.append(f"{entry.get('label') or 'kafka'}: {err_txt}")
            if increment_done and self._state["status"] == "running":
                self._state["done"] += 1
                exp = int(self._state.get("kafka_expected") or 0)
                if exp > 0:
                    done_k = len(self._kafka_done_ids)
                    self._state["current_label"] = f"{entry.get('label') or 'kafka'} ({done_k}/{exp})"
                    self._state["phase"] = f"Stage 1/6 · Go + Kafka fetching ({done_k}/{exp} boards ingested)"
            logs = self._state["logs"]
            logs.insert(0, entry)
            if len(logs) > 1000:
                del logs[1000:]

    def record_external_step(self, entry: dict[str, Any], *, increment_done: bool = False) -> None:
        """Append a step entry from an external consumer (e.g. Kafka fetch.events / jobs.raw) if a task is running."""
        with self._lock:
            if self._state["status"] != "running":
                return
            if increment_done:
                self._state["done"] += 1
            logs = self._state["logs"]
            logs.insert(0, entry)
            if len(logs) > 1000:
                del logs[1000:]

    def _record_step(self, task_id: str, entry: dict[str, Any], *, increment_done: bool = True) -> None:
        with self._lock:
            if self._state["task_id"] != task_id:
                return
            if increment_done:
                self._state["done"] += 1
            logs = self._state["logs"]
            logs.insert(0, entry)
            if len(logs) > 1000:
                del logs[1000:]


task_manager = TaskManager()
# Dedicated independent runner for continuous Gemini AI verification (never collides with sync!)
gemini_task_manager = TaskManager()
