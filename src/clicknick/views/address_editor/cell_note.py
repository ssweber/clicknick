"""Cell note dataclass for managing error, warning and dirty notes."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class CellNote:
    """Represents a cell note with error, warning and dirty information.

    The symbol shows the first note that is set, in the order error, warning, dirty. The
    text shows every note that is set.
    """

    error_note: str | None = None
    dirty_note: str | None = None
    warning_note: str | None = None

    @property
    def symbol(self) -> str:
        """Return symbol based on note type priority (error > warning > dirty).

        Returns:
            "⚠" for errors, "!" for warnings, "✱" for dirty, "ℹ" as fallback
        """
        if self.error_note:
            return "⚠"
        elif self.warning_note:
            return "!"
        elif self.dirty_note:
            return "✱"
        return "ℹ"  # fallback

    def __bool__(self) -> bool:
        """Return True if any note exists."""
        return bool(self.error_note or self.warning_note or self.dirty_note)

    def __str__(self) -> str:
        """Format note text for display in tooltip.

        Joins the error, the warning and the original value, with a blank line between
        each. The warning starts with "Warning: ", so that the user can tell it from an
        error.
        """
        parts = []
        if self.error_note:
            parts.append(self.error_note)
        if self.warning_note:
            parts.append(f"Warning: {self.warning_note}")
        if self.dirty_note:
            parts.append(f"Original: {self.dirty_note}")
        return "\n\n".join(parts) if parts else ""
