# Spotter Fuel Cost Optimization API

A Django REST Framework foundation for US route calculation and dataset-backed
fuel-stop optimization. It uses OpenRouteService for driving directions and
Nominatim for geocoding. SQLite is the local development database.

## Current integration status

The assessment CSV is imported into `FuelStation` and `FuelPrice` records with
`python manage.py import_fuel_data`. Route geocoding and OpenRouteService
directions are implemented. The CSV has no station coordinates, and all
imported station coordinate fields are currently null and unverified.
Consequently, a trip requiring refuelling returns an explicit HTTP 503 with
the calculated route but no recommended stops until station coordinates are
verified. No station is bulk-geocoded and no coordinates are fabricated.
Trips fully covered by the configured starting fuel can return with zero
stops, without needing station coordinates.

The geocoding and route clients are implemented with request timeouts, response
validation, explicit upstream/configuration errors, and API-key configuration.
Only one OpenRouteService directions request is made per valid request. The
Nominatim client restricts search to the US, caches successful lookups for 24
hours, and enforces a one-request-per-second interval within a process. For
multi-worker production deployments, use a shared rate limiter or a hosted
geocoder that supports the expected traffic. Follow the public Nominatim and
OpenStreetMap attribution and usage policies.

## Fuel dataset import

Place the original file at
`fuel_data/fuel-prices-for-be-assessment.csv`, then run:

```powershell
python manage.py makemigrations
python manage.py migrate
python manage.py import_fuel_data
```

The importer accepts UTF-8 (including a BOM) and falls back to Windows-1252.
It validates the exact seven-column assessment header, stores station IDs and
Rack IDs as strings, and parses retail prices as decimals without rounding.
Rows with invalid required fields, malformed field counts, or prices that do
not fit the model are rejected and reported. Imports run transactionally.

Repeated OPIS IDs are preserved. A station profile is unique by OPIS ID, name,
address, city, and state; the CSV contains IDs with conflicting metadata, so
those variants are stored separately instead of overwriting one another.
Fuel prices are unique by station profile, Rack ID, and numeric retail price.
Repeated rows with that exact key are counted as skipped duplicates; distinct
Rack IDs or prices remain separate records. Re-running the importer does not
create duplicates or update existing prices.

### Inspected assessment CSV

- Encoding: UTF-8 with BOM; delimiter: comma.
- Exact columns: `OPIS Truckstop ID`, `Truckstop Name`, `Address`, `City`,
  `State`, `Rack ID`, and `Retail Price`. IDs and Rack IDs are numeric-looking
  strings; station description columns are text, and retail price is decimal.
- 8,151 data rows; no blank lines, malformed CSV records, incorrect field
  counts, or missing values.
- 6,738 distinct OPIS Truckstop IDs. 678 IDs appear more than once, accounting
  for 1,413 additional rows.
- 227 IDs have differing station metadata, resulting in 6,967 distinct
  station metadata profiles (229 profiles beyond one per ID).
- 26 extra exact duplicate rows across 15 distinct row values; the source
  therefore contains 8,125 distinct station-profile/Rack-ID/price records.
- All 8,151 retail prices parse as positive decimals, from 2.68733333 through
  6.399, with up to 8 decimal places.
- No latitude or longitude columns are present. The CSV also provides no
  observation timestamp, so no time-series history is inferred.
- Some city, address, and truckstop-name values have surrounding whitespace;
  the importer trims surrounding whitespace from descriptive fields. OPIS IDs
  and Rack IDs are preserved verbatim as strings, not converted to numbers.

## Requirements

- Python 3.14
- Django 5.2.20
- Django REST Framework 3.18.3
- Requests and python-dotenv (see `requirements.txt`)

The pinned dependency versions are those verified in the project environment.
No fuel-data, mapping, or GIS dependencies are required for the foundation.

## Setup

From this directory, activate the existing Python 3.14 environment if present,
then install dependencies. Do not remove or recreate an existing environment:

```powershell
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

If you are setting up a fresh checkout with no environment, create `.venv`
once with `py -3.14 -m venv .venv` and activate it with
`.\.venv\Scripts\Activate.ps1`.

Edit `.env` and set:

- `DJANGO_SECRET_KEY`: a unique secret for the deployment.
- `DJANGO_DEBUG` and `DJANGO_ALLOWED_HOSTS`: deployment-specific Django
  settings; disable debug outside local development.
- `ORS_API_KEY`: an API key from OpenRouteService.
- `ORS_BASE_URL`: routing service base URL; defaults to
  `https://api.openrouteservice.org`.
- `NOMINATIM_USER_AGENT`: an identifiable application name and a valid contact
  address. The public Nominatim endpoint should not be used for high-volume
  production workloads.
- `EXTERNAL_API_TIMEOUT_SECONDS`: timeout applied to external HTTP requests.
- `NOMINATIM_MIN_INTERVAL_SECONDS`: minimum time between Nominatim requests.
- `VEHICLE_MAXIMUM_RANGE_MILES`, `VEHICLE_MILEAGE_MPG`, and
  `VEHICLE_TANK_CAPACITY_GALLONS`: positive vehicle values. The maximum range
  cannot exceed the range of a full tank.
- `VEHICLE_INITIAL_FUEL_GALLONS`: default starting fuel; can be overridden per
  request. It defaults to 50 gallons (a full tank). The starting fuel is
  treated as already paid for; its original purchase cost is excluded.
- `FUEL_STATION_ROUTE_BUFFER_MILES`: maximum straight-line distance from route
  geometry for a verified station to be considered; defaults to 5 miles.

Initialize the local database and start Django:

```powershell
python manage.py migrate
python manage.py import_fuel_data
python manage.py runserver
```

## Route and fuel optimization API

### `POST /api/optimize/`

The existing versioned path `POST /api/v1/route/optimize/` remains available.
The short path accepts `start`; the versioned path also accepts the existing
`start_location` field for compatibility.

Request:

```json
{
  "start": "Dallas, TX",
  "destination": "Austin, TX"
}
```

`initial_fuel_gallons` is optional and defaults to
`VEHICLE_INITIAL_FUEL_GALLONS` (50 gallons). Both locations are required and
Nominatim searches are restricted to the USA and must include verifiable US
country metadata.

The response contains route distance, duration and GeoJSON geometry; vehicle
settings; route and estimated total fuel consumption; gallons purchased and
remaining; total estimated USD cost; and stop details including the station ID,
name, address, Rack ID, verified coordinates, price, purchase quantity and
estimated stop cost. Financial values are returned as decimal strings.
Responses also include the optimizer description, assumptions and warnings.

At present, any trip needing a fuel stop returns HTTP 503
`station_coordinates_unavailable`. The successfully calculated route is
included in the error response. No fuel stop is returned until station
coordinates have been verified and associated with the imported records.
For a route covered by starting fuel, the API can return zero stops; its cost
covers only new en-route purchases, not the pre-paid starting fuel.

The optimizer uses a continuous-refuelling greedy strategy: at each station it
buys only enough to reach the next cheaper reachable station, otherwise it
fills to continue within the configured range. It supports multiple stops,
partial purchases, and fails with HTTP 422 when the destination is unreachable.
Reachability includes route miles and the straight-line station-to-route offset.
Actual access-road mileage is not routed separately, so reported stop-leg
distances are estimates.

Assumptions and limitations:

- Defaults are 500 miles maximum range, 10 MPG, 50-gallon capacity, and a
  full 50-gallon starting tank. Starting fuel is treated as prepaid.
- All imported retail price records are treated as interchangeable fuel. The
  dataset does not identify fuel grade, station operating status, or a price
  observation timestamp; the API warns that prices may be stale.
- Only stations with both coordinates and `coordinates_verified=True` plus a
  coordinate source are considered. No station geocoding is performed by this
  endpoint, and the assessment CSV currently has no verified coordinates.
- Geocoding and routing require `NOMINATIM_USER_AGENT` and `ORS_API_KEY`.
  `ORS_BASE_URL` selects the routing service base URL. Responses are cached
  where appropriate, and external calls have timeouts. API keys are read from
  `.env` and are never included in responses.
- Invalid input returns HTTP 400, invalid locations return HTTP 400,
  configuration or insufficient station data returns HTTP 503, route service
  failures return HTTP 502, and unreachable trips return HTTP 422.

## Tests and checks

Run the focused automated suite and Django system checks:

```powershell
python manage.py test
python manage.py check
```

The tests cover request validation, US-country verification, route failures and
caching, missing station coordinates, fuel import and model constraints,
multiple refuelling stops, purchase costs, and range limits. Actual station
matching and successful stop optimization remain blocked on verified
coordinates for the imported stations.
