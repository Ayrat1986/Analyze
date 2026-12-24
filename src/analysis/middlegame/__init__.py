# File: src/analysis/middlegame/__init__.py
# Repo: Ayrat1986/Analyze
# Version: v25.1
# Date: 2026-12-24
# Изменения v25.1:
#  - Пакет экспортирует функции с дефолтными user_id/time_class.
#  - §28: удалённые ранее отчёты не возвращаются.
# ============================================================
from .advantage_speed import report_advantage_speed
from .transition import report_transition_errors
from .tactics import report_tactical_motifs
from .win_loss_conversion import report_win_loss_conversion
from .position_types import report_position_types
from .summary import report_summary

__all__ = [
    "report_advantage_speed",
    "report_transition_errors",
    "report_tactical_motifs",
    "report_win_loss_conversion",
    "report_position_types",
    "report_summary",
]