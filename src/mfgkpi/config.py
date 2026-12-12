"""Shared constants for the simulated plant."""

from __future__ import annotations

from dataclasses import dataclass

LINES = ["Line-1", "Line-2", "Line-3"]

SHIFTS = ["A", "B", "C"]
SHIFT_START_HOUR = {"A": 6, "B": 14, "C": 22}
SHIFT_MINUTES = 480
PLANNED_BREAK_MIN = 30
PLANNED_TIME_MIN = SHIFT_MINUTES - PLANNED_BREAK_MIN

# Ideal (theoretical best) cycle time per unit, seconds.
IDEAL_CYCLE_S = {"Line-1": 24.0, "Line-2": 30.0, "Line-3": 36.0}
# Typical speed loss per line (mean performance factor before noise).
PERFORMANCE_MEAN = {"Line-1": 0.82, "Line-2": 0.80, "Line-3": 0.77}

DOWNTIME_REASONS = [
    "changeover",
    "minor_stops",
    "material_shortage",
    "equipment_failure",
]

DEFECT_TYPES = [
    "solder_bridge",
    "scratch",
    "misalignment",
    "contamination",
    "dimension_out_of_spec",
]
BASE_DEFECT_MIX = [0.22, 0.20, 0.25, 0.18, 0.15]
BASE_REJECT_RATE = {"Line-1": 0.025, "Line-2": 0.030, "Line-3": 0.035}

SENSORS = ["temperature_c", "vibration_mm_s", "pressure_bar", "motor_current_a"]
SAMPLE_MINUTES = 5

FAULT_TYPES = ["overheating", "bearing_wear", "pressure_leak", "jam"]
BASE_FAULTS_PER_WEEK = 1.0

# Storylines injected so the weekly report has something worth saying.
# Keys are (line, week_index) with week_index 0-based from the start date.
STORY_FAULT_COUNT = {("Line-2", 8): 5}
STORY_PERFORMANCE_DELTA = {("Line-2", 8): -0.05}
STORY_REJECT_RATE = {("Line-3", 6): 0.075, ("Line-3", 7): 0.07}
STORY_DEFECT_MIX = {
    ("Line-3", 6): [0.10, 0.60, 0.10, 0.10, 0.10],
    ("Line-3", 7): [0.10, 0.60, 0.10, 0.10, 0.10],
}


@dataclass(frozen=True)
class SimConfig:
    """Controls the synthetic data generation. Start date should be a Monday."""

    start: str = "2026-09-07"
    weeks: int = 12
    seed: int = 42
