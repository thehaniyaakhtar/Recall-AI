from pydantic import BaseModel, Field, field_validator, model_validator

class MemoryCreate(BaseModel):
    user_id: int = Field(gt=0)
    memory_text: str = Field(min_length=1, max_length=2000)
    memory_type: str = Field(min_length=1, max_length=80)
    importance_score: int = Field(ge=1, le=10)

    @field_validator("memory_text", "memory_type")
    @classmethod
    def strip_required_text(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("This field must not be blank.")
        return value


class MemoryUpdate(BaseModel):
    memory_text: str | None = Field(default=None, min_length=1, max_length=2000)
    memory_type: str | None = Field(default=None, min_length=1, max_length=80)
    importance_score: int | None = Field(default=None, ge=1, le=10)

    @field_validator("memory_text", "memory_type")
    @classmethod
    def strip_optional_text(cls, value):
        if value is None:
            return value
        value = value.strip()
        if not value:
            raise ValueError("This field must not be blank.")
        return value

    @model_validator(mode="after")
    def require_update_field(self):
        if not any(
            getattr(self, field_name) is not None
            for field_name in self.model_fields_set
        ):
            raise ValueError("At least one memory field must be provided.")
        return self