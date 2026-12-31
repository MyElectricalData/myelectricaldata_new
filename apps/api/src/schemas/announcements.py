"""Corps des écritures d'administration des messages d'information (MED-317)."""

from typing import Annotated, Literal, Optional, Self
from urllib.parse import urlsplit

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator

from ..utils import is_searchable_text

# [0-9] et non \d, qui accepte aussi les chiffres d'autres écritures
BEFORE_VERSION_PATTERN = r"^[0-9]+(\.[0-9]+)*$"
VERSION_MAX = 32


def _empty_to_none(value: object) -> object:
    return None if isinstance(value, str) and not value.strip() else value


class AnnouncementWrite(BaseModel):
    """Message complet : un PUT remplace tout, un champ absent est vidé.

    `extra="forbid"` : un `before_version` mal orthographié viserait sinon tout le monde sans le dire.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(..., min_length=1, max_length=120)
    body: str = Field(..., min_length=1, max_length=1000)
    severity: Literal["info", "warning", "end_of_support"]
    active: bool
    link: Annotated[Optional[str], BeforeValidator(_empty_to_none)] = Field(None, max_length=500)
    before_version: Annotated[Optional[str], BeforeValidator(_empty_to_none)] = Field(
        None, max_length=VERSION_MAX, pattern=BEFORE_VERSION_PATTERN
    )
    # Fuseau exigé : une date naïve serait lue en UTC, une à deux heures à côté de l'heure de Paris
    starts_at: Optional[AwareDatetime] = None
    ends_at: Optional[AwareDatetime] = None

    @field_validator("title", "body", "link")
    @classmethod
    def reject_unstorable(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and not is_searchable_text(value):  # PostgreSQL le refuse (500)
            raise ValueError("Caractère interdit")
        return value

    @field_validator("link")
    @classmethod
    def require_https(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        parts = urlsplit(value)  # lève ValueError sur une adresse malformée
        if parts.scheme != "https" or not parts.hostname or any(c.isspace() for c in value):
            raise ValueError("Le lien doit être une adresse https://")
        return value

    @model_validator(mode="after")
    def check_window(self) -> Self:
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            raise ValueError("La fin doit être postérieure au début")
        return self
