from fastapi import APIRouter
from pydantic import BaseModel, Field, field_validator

from app.signals.models import ParsedSignal
from app.signals.parser import parse_signal

MAX_SIGNAL_LENGTH = 2000

router = APIRouter(prefix="/signals", tags=["signals"])


class ParseRequest(BaseModel):
    text: str = Field(max_length=MAX_SIGNAL_LENGTH)

    @field_validator("text")
    @classmethod
    def text_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Signal text must not be empty")
        return value


@router.post("/parse", response_model=ParsedSignal)
def parse(request: ParseRequest) -> ParsedSignal:
    """Parse a pasted signal. Stateless: nothing is stored or logged."""
    return parse_signal(request.text)
