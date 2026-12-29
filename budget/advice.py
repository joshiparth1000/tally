"""Validate AI suggestions against the actions allowed for this evidence."""

import re
from typing import Literal

from pydantic import BaseModel, Field, ValidationError


class Advice(BaseModel):
    explanation: str = Field(min_length=8, max_length=370)
    reason: str = Field(min_length=8, max_length=370)
    action: str
    confidence: Literal["low", "medium", "high"]

    @classmethod
    def checked(cls, value, options):
        try:
            result = cls.model_validate(value)
        except ValidationError:
            raise InvalidAdvice("invalid_schema") from None
        if result.action not in options:
            raise InvalidAdvice("disallowed_action")
        if re.search(
            r"https?://|www[.]|@|\d{6,}", result.reason + result.explanation, re.I
        ):
            raise InvalidAdvice("unsafe_text")
        return result


class InvalidAdvice(ValueError):
    """Only fixed reason codes, never model output."""
