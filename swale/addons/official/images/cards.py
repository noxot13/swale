"""Cards for the AI Images tab.

Swale 0.6 and newer: the app's own cards (drag to arrange, resize, remembered layout, Reset layout,
mouse wheel handled app-wide). Older Swale: the add-on's own simpler copy in ``_cards_legacy``.
"""
from __future__ import annotations

try:
    from swale.ui.cards import FIELD_MAX, ONE_COLUMN_MAX, TWO_COLUMNS_AT, Card, CardArea, Field, TabHeader, help_label
    from swale.ui.wheel import guard_wheel
    CORE_CARDS = True
except ImportError:                     # Swale 0.5.x
    from ._cards_legacy import (FIELD_MAX, ONE_COLUMN_MAX, TWO_COLUMNS_AT, Card, CardArea, Field,  # noqa: F401
                                TabHeader, guard_wheel, help_label)
    CORE_CARDS = False

__all__ = ["FIELD_MAX", "ONE_COLUMN_MAX", "TWO_COLUMNS_AT", "Card", "CardArea", "Field", "TabHeader", "guard_wheel",
           "help_label", "CORE_CARDS"]
