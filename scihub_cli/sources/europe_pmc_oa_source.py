"""
Europe PMC OA source implementation.

Uses the Europe PMC REST search API with an Open Access filter to resolve
DOIs to full text PDF links.
"""

from __future__ import annotations

from .europe_pmc_common import EuropePMCBaseSource


class EuropePMCOASource(EuropePMCBaseSource):
    """Europe PMC open-access source (OA-filtered query)."""

    _SOURCE_NAME = "Europe PMC OA"
    _OPEN_ACCESS_FILTER = True
