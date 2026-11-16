"""Request and response models for foods."""

from pydantic import BaseModel, ConfigDict, Field, field_validator


class FoodOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source: str
    source_ref: str | None
    name: str
    brand: str | None
    kcal_100g: float
    protein_100g: float
    carbs_100g: float
    fat_100g: float
    default_serving_g: float | None


class FoodSearchOut(BaseModel):
    items: list[FoodOut]
    # False when the online database could not be searched; items then holds cached foods only.
    remote_ok: bool


class CustomFoodIn(BaseModel):
    """A food entered by hand. Values are per 100 g."""

    name: str = Field(min_length=1, max_length=255)
    brand: str | None = Field(default=None, max_length=255)
    # Pure fat is about 900 kcal per 100 g, so nothing real exceeds that.
    kcal_100g: float = Field(ge=0, le=900)
    protein_100g: float = Field(ge=0, le=100)
    carbs_100g: float = Field(ge=0, le=100)
    fat_100g: float = Field(ge=0, le=100)
    default_serving_g: float | None = Field(default=None, gt=0, le=5000)

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value
