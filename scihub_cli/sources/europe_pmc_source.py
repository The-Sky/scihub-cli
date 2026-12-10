"""
Europe PMC source implementation.

Uses the Europe PMC REST search API to resolve DOIs to open-access full text
links (core result type includes full text links).
"""

from __future__ import annotations

from .europe_pmc_common import EuropePMCBaseSource


class EuropePMCSource(EuropePMCBaseSource):
    """Europe PMC open-access source."""

    _SOURCE_NAME = "Europe PMC"
    _OPEN_ACCESS_FILTER = False
