"""Report wavelength choices, independent of two-wavelength acquisition."""

from __future__ import annotations

from collections.abc import Sequence


def report_wavelengths(
    model: str, mode: str, requested: Sequence[int] | None = None
) -> tuple[int, ...]:
    pair = (850, 1300) if str(mode).upper() == "MM" else (1310, 1550)
    wavelengths = pair if requested is None else tuple(int(value) for value in requested)
    if wavelengths == pair:
        return wavelengths
    if str(model).upper() == "OSX-150" and str(mode).upper() == "SM" and wavelengths in ((1310,), (1550,)):
        return wavelengths
    raise ValueError("Single-wavelength COCs require an approved OSX-150 SM template.")


def report_scope_label(wavelengths: tuple[int, ...]) -> str:
    return " / ".join(str(value) for value in wavelengths) + " nm"
