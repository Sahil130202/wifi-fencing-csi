"""
Alarm and Forensic Logging Manager.
Handles threat logging, forensic timestamping, CSV export, and alert notifications.
"""

import csv
from datetime import datetime
import json
import os
from typing import Callable, List, Optional
from .detector import BreachEvent


class AlarmManager:
    """
    Manages security alarms, forensic event history, and file logging.
    """

    def __init__(
        self,
        log_file_path: str = "logs/breach_audit_log.csv",
        max_stored_events: int = 500,
        enable_csv_logging: bool = True,
    ):
        self.log_file_path = log_file_path
        self.max_stored_events = max_stored_events
        self.enable_csv_logging = enable_csv_logging
        self.events: List[BreachEvent] = []
        self._subscribers: List[Callable[[BreachEvent], None]] = []

        if self.enable_csv_logging:
            self._init_csv_log()

    def _init_csv_log(self):
        """Creates parent folder and CSV header if file does not exist."""
        os.makedirs(os.path.dirname(self.log_file_path) or ".", exist_ok=True)
        if not os.path.exists(self.log_file_path):
            with open(self.log_file_path, mode="w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow([
                    "Event ID",
                    "ISO Timestamp",
                    "Start UNIX Time",
                    "Duration (sec)",
                    "Peak Disturbance Score",
                    "Confidence (%)",
                    "Status",
                    "Description"
                ])

    def register_breach(self, event: BreachEvent):
        """Records a new breach event and dispatches notification."""
        self.events.insert(0, event)
        if len(self.events) > self.max_stored_events:
            self.events.pop()

        if self.enable_csv_logging:
            self._write_csv_event(event)

        for callback in self._subscribers:
            try:
                callback(event)
            except Exception:
                pass

    def _write_csv_event(self, event: BreachEvent):
        """Appends event to forensic CSV log."""
        try:
            iso_time = datetime.fromtimestamp(event.start_time).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
            with open(self.log_file_path, mode="a", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow([
                    event.event_id,
                    iso_time,
                    f"{event.start_time:.3f}",
                    f"{event.duration_sec:.2f}",
                    f"{event.peak_score:.3f}",
                    f"{event.confidence_percent:.1f}%",
                    event.status,
                    event.notes
                ])
        except Exception:
            pass

    def subscribe(self, callback: Callable[[BreachEvent], None]):
        """Subscribe to live breach events."""
        self._subscribers.append(callback)

    def get_recent_events(self, limit: int = 50) -> List[dict]:
        """Returns list of recent events formatted for JSON API."""
        return [
            {
                "event_id": ev.event_id,
                "timestamp": datetime.fromtimestamp(ev.start_time).strftime("%Y-%m-%d %H:%M:%S"),
                "start_time": ev.start_time,
                "end_time": ev.end_time,
                "duration_sec": round(ev.duration_sec, 2),
                "peak_score": round(ev.peak_score, 3),
                "confidence": round(ev.confidence_percent, 1),
                "status": ev.status,
                "notes": ev.notes,
            }
            for ev in self.events[:limit]
        ]

    def clear_events(self):
        """Clear event list."""
        self.events.clear()
