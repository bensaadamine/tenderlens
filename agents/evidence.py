"""
WHAT M2 AND M3 HAND TO M4 - a finding and its evidence, defined in one
place. Built as a Finding, it travels as a plain dict (Finding.to_dict()).
"""

from dataclasses import asdict, dataclass
from typing import Optional


@dataclass
class Evidence:
    """Where a finding comes from: what a person opens to check it."""
    # the document or record
    file: Optional[str]
    # where in it: page and line, or what was counted
    where: Optional[str]
    # the words themselves
    line: Optional[str]
    # the lines around them
    context: Optional[str] = None
    # True when code found the words in the source
    checked: Optional[bool] = None
    # how they were checked
    checked_how: Optional[str] = None
    # other places the same words appear
    also_at: Optional[list] = None


@dataclass
class Finding:
    """One thing a component found; only a checked source can score (M4)."""
    # what was found: brand_without_equivalent, recurring_supplier...
    kind: str
    # 0 the notice, 1 the documents, 3 the award history
    level: int
    # the finding in one sentence
    claim: str
    # its Evidence
    source: Evidence
    # high, medium or low
    confidence: str = "medium"
    # more about it
    detail: Optional[str] = None
    # context: ranks a case, never makes one
    weight: Optional[str] = None
    # the brand named (brand findings)
    brand: Optional[str] = None
    # other spellings counted with it
    also_written: Optional[list] = None
    # who settled it: a rule or an agent
    decided_by: Optional[str] = None
    # its line in the document
    line_no: Optional[int] = None
    # the M2 agent's letter, when it gave one
    agent_letter: Optional[str] = None

    def to_dict(self):
        """The finding as a plain dict, empty fields left out."""
        d = {k: v for k, v in asdict(self).items() if v is not None}
        d["source"] = {k: v for k, v in d["source"].items() if v is not None}
        return d
