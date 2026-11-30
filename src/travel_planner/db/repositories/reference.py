"""Repositories for currencies and countries."""

import sqlite3

from travel_planner.domain import Country, Currency


class CurrencyRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def add(self, currency: Currency) -> None:
        self._conn.execute(
            "INSERT INTO currencies (code, name, minor_unit) VALUES (?, ?, ?)",
            (currency.code, currency.name, currency.minor_unit),
        )

    def get(self, code: str) -> Currency | None:
        row = self._conn.execute(
            "SELECT code, name, minor_unit FROM currencies WHERE code = ?", (code.strip().upper(),)
        ).fetchone()
        return None if row is None else Currency(**dict(row))

    def exists(self, code: str) -> bool:
        return self.get(code) is not None

    def list_all(self) -> list[Currency]:
        rows = self._conn.execute("SELECT code, name, minor_unit FROM currencies ORDER BY code")
        return [Currency(**dict(row)) for row in rows]


class CountryRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def add(self, country: Country) -> None:
        self._conn.execute(
            "INSERT INTO countries (code, name, default_currency) VALUES (?, ?, ?)",
            (country.code, country.name, country.default_currency),
        )

    def get(self, code: str) -> Country | None:
        row = self._conn.execute(
            "SELECT code, name, default_currency FROM countries WHERE code = ?",
            (code.strip().upper(),),
        ).fetchone()
        return None if row is None else Country(**dict(row))
