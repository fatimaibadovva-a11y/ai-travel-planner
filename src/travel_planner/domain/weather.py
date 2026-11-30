"""Daily weather forecast values, always with their source and fetch time."""

from datetime import date

from pydantic import AwareDatetime, Field, model_validator

from travel_planner.domain.common import DomainModel, NonEmptyStr


class WeatherDay(DomainModel):
    """The forecast for one day at one destination, exactly as the provider returned it."""

    date: date
    temp_max_c: float
    temp_min_c: float
    precipitation_probability_pct: int | None = Field(default=None, ge=0, le=100)
    precipitation_sum_mm: float = Field(ge=0)
    weather_code: int = Field(ge=0, le=99)
    """WMO weather interpretation code."""

    source: NonEmptyStr
    fetched_at: AwareDatetime
    """When the forecast was fetched. Must include a timezone."""

    @model_validator(mode="after")
    def _check_temperatures(self) -> "WeatherDay":
        if self.temp_min_c > self.temp_max_c:
            raise ValueError(
                f"temp_min_c ({self.temp_min_c}) is greater than temp_max_c ({self.temp_max_c})"
            )
        return self
