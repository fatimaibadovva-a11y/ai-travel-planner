"""Repositories: the only code that runs SQL. Parameterized queries only.

Repositories never commit. The caller owns the transaction, e.g. ``with conn: repo.add(...)``.
"""

from travel_planner.db.repositories.cities import CityRepository
from travel_planner.db.repositories.places import PlaceCategoryRepository, PlaceRepository
from travel_planner.db.repositories.prices import PriceEstimateRepository
from travel_planner.db.repositories.reference import CountryRepository, CurrencyRepository

__all__ = [
    "CityRepository",
    "CountryRepository",
    "CurrencyRepository",
    "PlaceCategoryRepository",
    "PlaceRepository",
    "PriceEstimateRepository",
]
