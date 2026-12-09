# errorgeopy

Python geocoding in a disagreeing world.

[![CI](https://github.com/alpha-beta-soup/errorgeopy/actions/workflows/ci.yml/badge.svg)](https://github.com/alpha-beta-soup/errorgeopy/actions/workflows/ci.yml)
[![PyPI version](https://badge.fury.io/py/errorgeopy.svg)](https://pypi.org/project/errorgeopy/)
[![Documentation](https://readthedocs.org/projects/errorgeopy/badge/?version=latest)](https://errorgeopy.readthedocs.io/)

Wraps [geopy](https://github.com/geopy/geopy) to run one geocoding query
against many providers at once, and treats the set of answers as a single,
uncertain, spatial result rather than a single point.

1. Configure your desired geocoding providers (YAML or JSON file, Python
   dictionary, or geopy instances), or use the free, no-sign-up defaults.
2. Forward geocode an address with `GeocoderPool.geocode`.
3. Receive a `Location`: the multipoint of every provider's answer, its convex
   and concave hulls, its minimum bounding circle and that circle's radius in
   metres, several centroids, and clusters of agreeing providers, while keeping
   access to the original geopy results.

Reverse geocoding is also supported, returning an `Address`: the set of
candidate address strings, with fuzzy de-duplication, extraction of the
candidates that best match an expected string, and the longest common substring.

All hull, circle and cluster computation happens in a local azimuthal
equidistant projection centred on the candidates, so distances are in metres,
and all returned geometries are Shapely objects in WGS84 longitude/latitude
(with `__geo_interface__`, so they drop straight into GeoJSON, GeoPandas, and
friends). The package is fully type-annotated.

![Seven candidate geocodes for "High Street, Lower Hutt", with their convex hull, concave hull, minimum bounding circle and clusters](docs/img/high-street.svg)

## Installation

Requires Python 3.9 or later.

```sh
pip install errorgeopy
```

## Usage

```python
from errorgeopy import GeocoderPool

pool = GeocoderPool()  # Nominatim, ArcGIS and Photon: free, no sign-up
location = pool.geocode("High Street, Lower Hutt, New Zealand")

location.addresses             # what each provider called the place
location.multipoint            # shapely MultiPoint of every answer (WGS84)
location.mbc_radius            # radius of the minimum bounding circle, metres
location.mbc                   # ... and the circle itself, as a polygon
location.convex_hull           # polygon of disagreement
location.get_concave_hull(0.3) # tighter polygon of disagreement
location.centroid              # geometric centre of all answers
location.most_central_location # the answer nearest that centre

for cluster in location.clusters:  # DBSCAN, 1 km neighbourhood, largest first
    print(cluster.label, len(cluster), cluster.centroid)
    cluster.location.multipoint  # each cluster is itself a Location

location.get_clusters(epsilon=500)                    # DBSCAN, 500 m
location.get_clusters("dbscan", min_samples=2).noise  # lone answers
location.get_clusters("hierarchical", distance=2000)  # complete linkage, 2 km
location.get_clusters("hierarchical", n_clusters=2)
location.clusters.labels                              # one label per answer
```

Reverse geocoding:

```python
address = pool.reverse((-41.2296258, 174.8828724))

address.addresses                       # every provider's answer
address.dedupe(threshold=95)            # fuzzily de-duplicated
address.extract("Aurora Street, Petone")  # best matches, with scores
address.longest_common_substring()
```

### Configuring providers

Anything geopy supports can be used. Configuration is keyed by geopy geocoder
name; the `geocode` and `reverse` keys hold keyword arguments for those
methods, and everything else goes to the geocoder's constructor. Values may
refer to environment variables as `${NAME}` or `${NAME:-default}`, so API keys
can stay out of the file.

```yaml
# config.yml
Nominatim:
  user_agent: my-application
  geocode:
    country_codes: nz
    exactly_one: false
ArcGIS:
  geocode:
    exactly_one: true
GoogleV3:
  api_key: ${GOOGLE_API_KEY}
```

```python
pool = GeocoderPool.fromfile("config.yml")      # YAML or JSON
pool = GeocoderPool({"Nominatim": {"user_agent": "my-application"}})

from geopy.geocoders import Nominatim, Photon
pool = GeocoderPool(geocoders=[Nominatim(user_agent="my-application"), Photon()])
```

A reference to an unset variable with no default raises `ConfigError` when the
pool is built, not when the first query fails. Providers that fail at query
time (timeouts, quota, outages) are skipped with a warning by default; pass
`skip_errors=False` to raise instead. Please respect each provider's usage
policy, in particular Nominatim's request for a descriptive user agent and at
most one request per second.

## Why?

Geocoding is very hard, although consumer-grade APIs make the process seem very
easy. Intuitively, it does seem easy: address goes in, point comes out.

But what if two different geocoding services both claim a successful
address-level match, but the output location is different? If it is a subtle
difference, it probably doesn't matter, especially if both addresses are within
the same parcel. If it is a significant difference, it is possible that the two
services have identified an ambiguity in the input address, or that one of them
is just wrong, or that one of them can only match down to the suburb, and not
the street or numbered address. Using more services may help you identify such
a situation and ignore such "minority opinions". **This is exactly what
errorgeopy can do for you.**

For a vague query like "High Street, Lower Hutt" (there are several), the
default pool returns a handful of answers a few kilometres apart, as in the
figure above. If you know your input to be well specified, you might pick the
largest cluster and disregard the stragglers. If the input really is vague, the
radius of the bounding circle tells you how vague, in metres, and the hull
tells you where.

### Reading material

- [Why does Google think Vermont is in Morristown?](http://www.sevendaysvt.com/vermont/wtf-why-does-google-think-vermont-is-in-morristown/Content?oid=3348157)

## Development

```sh
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest                 # offline tests, run in CI on every push
pytest -m network      # tests against live providers, run weekly in CI
ruff check . && ruff format --check . && mypy
python docs/make_figure.py   # regenerate the README figure
```

Documentation is built with Sphinx from the docstrings:

```sh
cd docs && make html
```

The roadmap lives in [TODO.md](TODO.md).

### Releasing

```sh
python -m build
twine upload dist/*
```

Any issue, pull request, feature request, or general comment is more than
welcome.

## Acknowledgements

This was the first Python project I really took care to make generally
accessible to the public in a standard manner, and I am indebted to Jeff
Knupp's [*Open Sourcing a Python Project the Right Way*](https://jeffknupp.com/blog/2013/08/16/open-sourcing-a-python-project-the-right-way/).
