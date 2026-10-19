"""Logika filtrowania pomiarów i wykrywania alarmów (czysta, bez I/O)."""

from .config import AlertConfig, load_config

__all__ = ["AlertConfig", "load_config"]
