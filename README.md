# Spotter Fuel Cost Optimization API

A Django REST Framework foundation for US route calculation and dataset-backed
fuel-stop optimization. It uses OpenRouteService for driving directions and
Nominatim for geocoding. SQLite is the local development database.

## Current integration status

The assessment CSV is imported into `FuelStation` and `FuelPrice` records with
`python manage.py import_fuel_data`. Route geocoding and OpenRouteService
directions are implemented. The CSV has no station coordinates; use the
separate, rate-limited Geoapify station-geocoding command to populate and
verify locations. Until stations are verified, a trip needing refuelling
returns HTTP 503 with the calculated route and no recommendations. No
coordinates are fabricated. Trips fully covered by the configured starting
fuel can return with zero stops without needing station coordinates.

The geocoding and route clients are implemented with request timeouts, response
validation, explicit upstream/configuration errors, and API-key configuration.
Only one OpenRouteService directions request is made per valid request.
Nominatim is used only for the route's start and destination. Station
geocoding uses Geoapify; do not bulk-geocode station data through public
Nominatim.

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

## Fuel-station geocoding

Station geocoding is a separate, explicitly bounded management command. It
uses the Geoapify Geocoding API, not public Nominatim. Geoapify currently
documents a free-plan allowance of 3,000 geocoding requests per day and up to
5 requests per second; this application defaults to a 0.25-second interval
and limits each command invocation to 1,000 stations (5 by default). The API
key and account quota are managed by Geoapify; a simple geocoding request
normally costs one credit. The 6,967 station profiles in this CSV therefore
require at least three daily quota windows if each needs a distinct request,
plus any retries. The application limits each batch, but does not track the
account-wide daily quota. Check current details in the
[pricing and limits](https://www.geoapify.com/pricing/) before processing data.

Set `GEOAPIFY_API_KEY` in `.env`, import the dataset, then start with a small
batch:

```powershell
python manage.py migrate
python manage.py import_fuel_data
python manage.py geocode_fuel_stations --batch-size 1
```

`--batch-size` is an alias for `--limit`; both default to 5 and accept at most
1,000 per invocation. Queries include the station name, normalized address,
city, and state. Up to five results are evaluated so a matching station is not
missed simply because the provider's first result is a city or road. Candidate
names are normalized for case, punctuation, and diacritics before exact
comparison; this is deliberately not fuzzy matching.

Each result stores coordinates, provider place ID, formatted address,
confidence, provider match/result types, matched name, provider data source,
attribution, timestamp, status, and any reason it was not verified. A station
is marked verified only when its coordinates are valid, country/state/city and
normalized station name match the imported record, the provider reports a
full-match building/amenity with confidence at least 0.8, and source
attribution is present. Other results remain unverified and are excluded from
route optimization.

Network timeouts and connection failures are retried up to three total
attempts with bounded backoff. HTTP 408, 429, and 5xx responses are also retried; `Retry-After` values in
seconds or HTTP-date form are honored up to 30 seconds. Other HTTP errors are
reported without retrying. When retries are exhausted, the command marks the
station failed and stops that batch; failed stations remain eligible for
`--retry-failed`. A failed retry preserves any previous candidate coordinate
and geocoding metadata, and already verified stations are not overwritten.
Retry failed or ambiguous records after review:

```powershell
python manage.py geocode_fuel_stations --retry-failed --limit 25
```

To retry exactly one failed/unverified OPIS station profile, supply its
`--station-id` together with `--retry-failed`. The command errors if the ID
matches zero or multiple eligible profiles:

```powershell
python manage.py geocode_fuel_stations --retry-failed --station-id 68542
```

That option retries only failed or unverified records and bypasses cached
results. To process pending records gradually, run sequential batches, for
example `--batch-size 500`, and monitor usage in the Geoapify dashboard. Keep total
requests within the account's daily quota, do not run overlapping batch
commands, and account for retries when budgeting requests. The command stops
on an upstream/configuration error rather than continuing to issue requests.
Monitor the account's daily usage because quotas are account-wide and are not
enforced by this application.
No database prices or station identifiers are changed.

`GEOAPIFY_API_KEY` is required for station batches. The route endpoint still
requires `NOMINATIM_USER_AGENT` for start/destination geocoding and `ORS_API_KEY`
for directions. Station matching continues to use the configurable
`FUEL_STATION_ROUTE_BUFFER_MILES` corridor. Fuel-stop responses include
geocoding attribution so API consumers can display it as required by their
provider/data-source terms.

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
- `GEOAPIFY_API_KEY`: Geoapify API key for the bounded station-geocoding
  command; set account quota/usage alerts before production batches.
- `GEOAPIFY_BASE_URL`: Geoapify geocoding endpoint; defaults to
  `https://api.geoapify.com/v1/geocode/search`.
- `GEOAPIFY_MIN_INTERVAL_SECONDS`: minimum time between station-geocoding
  requests; defaults to 0.25 seconds and cannot be configured below 0.2
  seconds (five requests/second).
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

The route comes directly from OpenRouteService: its distance and duration are
converted for display, and its GeoJSON geometry is returned unchanged. The
route client sends coordinates in `[longitude, latitude]` order. Tests mock
the upstream response; they do not prove live provider availability.

The response contains route distance, duration and GeoJSON geometry; vehicle
settings; route and estimated total fuel consumption; gallons purchased and
remaining; total estimated USD cost; and stop details including the station ID,
name, address, Rack ID, verified coordinates, price, purchase quantity and
estimated stop cost. Financial values are returned as decimal strings.
Responses also include the optimizer description, assumptions and warnings.

If there are no verified, priced stations, a trip needing a fuel stop returns
HTTP 503 `station_coordinates_unavailable`, including the calculated route.
Use `geocode_fuel_stations` to populate station locations before requesting
fuel stops. For a route covered by starting fuel, the API can return zero
stops; its cost covers only new en-route purchases, not the pre-paid starting
fuel.

When station coordinates are unavailable, the response includes an actionable
`error.next_step`. Error response excerpt (the complete response also contains
the calculated route, with actual distance, duration and GeoJSON from the
routing request):

```json
{
  "success": false,
  "error": {
    "code": "station_coordinates_unavailable",
    "message": "No fuel-station coordinates are verified. Fuel recommendations are withheld until station locations have been verified.",
    "next_step": "Verify stations in small batches with `python manage.py geocode_fuel_stations --batch-size 1`, then retry the route."
  }
}
```

Postman: start Django with `python manage.py runserver`; create a `POST`
request to `http://127.0.0.1:8000/api/v1/route/optimize/`; select **Body →
raw → JSON** and send:

```json
{
  "start_location": "New York, NY, USA",
  "destination": "Chicago, IL, USA",
  "initial_fuel_gallons": "50"
}
```

For a complete live request, configure `NOMINATIM_USER_AGENT` and `ORS_API_KEY`
in `.env`. With no verified stations, expect HTTP 503 with the route and the
actionable error above; no fuel recommendation is fabricated. A shorter trip
that fits the configured starting fuel can return HTTP 200 with no fuel stops.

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
- Only stations with both coordinates, `geocoding_status="verified"`,
  `coordinates_verified=True`, and a coordinate source are considered.
- Geoapify verification is conservative. Ambiguous results remain unverified
  and require review/retry; address geocoding alone cannot independently
  guarantee that a business still operates at that address.
- Route geocoding and routing require `NOMINATIM_USER_AGENT` and `ORS_API_KEY`.
  Station batches require `GEOAPIFY_API_KEY`. `ORS_BASE_URL` selects the
  routing service base URL. Responses are cached where appropriate, and
  external calls have timeouts. API keys are read from `.env` and are never
  included in responses.
- Invalid input returns HTTP 400, invalid locations return HTTP 400,
  configuration or insufficient station data returns HTTP 503, route service
  failures return HTTP 502, and unreachable trips return HTTP 422.
- Live route testing requires working Nominatim and OpenRouteService
  configuration. Unit tests mock these services; no API credentials or live
  geocoding are needed to run tests.

## Tests and checks

Run the focused automated suite and Django system checks:

```powershell
python manage.py test
python manage.py check
```

The tests cover request validation, route geocoding and OpenRouteService
failures/caching, mocked Geoapify results and rate limiting, station import and
model constraints, verified-only route matching, multiple refuelling stops,
purchase costs, and range limits. No tests make external API calls.
