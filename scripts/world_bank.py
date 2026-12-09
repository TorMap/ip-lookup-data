#!/usr/bin/env python3
"""Builds world-bank-indicators.csv from the World Bank API (CC BY 4.0), using only the standard library.

Writes one row per ISO 3166-1 alpha-2 country and year that has at least one of the two indicators:

    country,year,population,internet_users_percent
    DE,2023,83280000,92.5

- population: SP.POP.TOTL (total population)
- internet_users_percent: IT.NET.USER.ZS (individuals using the internet, % of population)

Regional and income aggregates are left out. Prints the date the data was last updated by the World Bank (the newer
date of both indicators, like 2025-07-01), which names the release.

Usage: world_bank.py <output.csv> [--from-dir <dir with country.json and <indicator>.json>]
"""

import csv
import datetime
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.worldbank.org/v2"
INDICATORS = {"SP.POP.TOTL": "population", "IT.NET.USER.ZS": "internet_users_percent"}
# TorMap's data starts in 2007
FIRST_YEAR = 2007
MAX_RESPONSE_BYTES = 50 * 1024 * 1024
ISO2 = re.compile(r"^[A-Z]{2}$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def fetch(path, from_dir):
    if from_dir:
        return json.loads((Path(from_dir) / path).read_text())
    url = {
        "country.json": f"{API}/country?format=json&per_page=1000",
        # The API answers 400 Bad Request for years after the current one
        **{f"{code}.json": f"{API}/country/all/indicator/{code}?format=json&per_page=20000"
                           f"&date={FIRST_YEAR}:{datetime.date.today().year}"
           for code in INDICATORS},
    }[path]
    request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "TorMap data release"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            body = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as error:
        # The API explains errors in the body, e.g. an invalid parameter
        raise SystemExit(f"{url} answered {error.code}: {error.read(2000).decode(errors='replace')}")
    if len(body) > MAX_RESPONSE_BYTES:
        raise SystemExit(f"{url} is larger than {MAX_RESPONSE_BYTES} bytes")
    return json.loads(body)


def single_page(response, name):
    """The API answers [metadata, rows], or [{"message": ...}] on errors"""
    if not isinstance(response, list) or len(response) != 2 or not isinstance(response[1], list):
        raise SystemExit(f"Unexpected response for {name}: {str(response)[:300]}")
    metadata, rows = response
    if int(metadata.get("pages", 1)) != 1:
        raise SystemExit(f"{name} has more than one page, raise per_page")
    return metadata, rows


def main():
    if len(sys.argv) not in (2, 4) or (len(sys.argv) == 4 and sys.argv[2] != "--from-dir"):
        raise SystemExit(__doc__)
    output = Path(sys.argv[1])
    from_dir = sys.argv[3] if len(sys.argv) == 4 else None

    # Countries have a region, aggregates (World, Euro area, Low income, ...) have the region "Aggregates"
    _, countries = single_page(fetch("country.json", from_dir), "countries")
    iso2_by_id = {}
    for country in countries:
        region = (country.get("region") or {}).get("value", "").strip()
        iso2 = (country.get("iso2Code") or "").strip().upper()
        if region and region != "Aggregates" and ISO2.match(iso2):
            iso2_by_id[country["id"]] = iso2
            iso2_by_id[iso2] = iso2

    values = {}
    updated = []
    for code, column in INDICATORS.items():
        metadata, rows = single_page(fetch(f"{code}.json", from_dir), code)
        last_updated = str(metadata.get("lastupdated", ""))
        if not DATE.match(last_updated):
            raise SystemExit(f"{code} has no valid lastupdated date: {last_updated!r}")
        updated.append(last_updated)
        for row in rows:
            if row.get("value") is None or (row.get("indicator") or {}).get("id") != code:
                continue
            iso2 = iso2_by_id.get(row.get("countryiso3code")) or iso2_by_id.get((row.get("country") or {}).get("id"))
            if not iso2 or not str(row.get("date", "")).isdigit():
                continue
            year = int(row["date"])
            value = float(row["value"])
            if column == "population":
                if value <= 0:
                    raise SystemExit(f"Invalid population {value} for {iso2} {year}")
                value = str(round(value))
            else:
                if not 0 <= value <= 100:
                    raise SystemExit(f"Invalid internet user percentage {value} for {iso2} {year}")
                value = f"{value:.2f}".rstrip("0").rstrip(".")
            values.setdefault((iso2, year), {})[column] = value

    # Plausibility checks, so a broken response never becomes a release
    countries_with_population = {country for (country, _), row in values.items() if "population" in row}
    countries_with_internet = {country for (country, _), row in values.items() if "internet_users_percent" in row}
    if len(countries_with_population) < 180 or len(countries_with_internet) < 150:
        raise SystemExit(f"Too few countries: {len(countries_with_population)} with population, "
                         f"{len(countries_with_internet)} with internet users")
    germany_2020 = int(values.get(("DE", 2020), {}).get("population", 0))
    if not 70_000_000 < germany_2020 < 100_000_000:
        raise SystemExit(f"Implausible population of Germany in 2020: {germany_2020}")

    with output.open("w", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(["country", "year", *INDICATORS.values()])
        for (country, year) in sorted(values):
            row = values[(country, year)]
            writer.writerow([country, year, *(row.get(column, "") for column in INDICATORS.values())])
    print(max(updated))


if __name__ == "__main__":
    main()
