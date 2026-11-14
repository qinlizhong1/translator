from enum import Enum

from pydantic import BaseModel, Field


class TerminologyScope(str, Enum):
    GLOBAL = "global"
    DOMAIN = "domain"
    ARTICLE = "article"


class TerminologyEntry(BaseModel):
    id: str = Field(min_length=1)
    source_term: str = Field(min_length=1)
    target_term: str
    scope: TerminologyScope = TerminologyScope.GLOBAL
    domain: str = ""
    description: str = ""
    priority: int = 0
    enabled: bool = True
