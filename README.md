# errorgeopy

Python geocoding in a disagreeing world.

[![CI](https://github.com/alpha-beta-soup/errorgeopy/actions/workflows/ci.yml/badge.svg)](https://github.com/alpha-beta-soup/errorgeopy/actions/workflows/ci.yml) [![PyPI version](https://badge.fury.io/py/errorgeopy.svg)](https://pypi.org/project/errorgeopy/) [![Documentation](https://readthedocs.org/projects/errorgeopy/badge/?version=latest)](https://errorgeopy.readthedocs.io/)

Wraps [geopy](https://github.com/geopy/geopy) to run one geocoding query against many providers at once, and treats the set of answers as a single, uncertain, spatial result rather than a single point.

1. Configure your desired geocoding providers (YAML or JSON file, Python dictionary, or geopy instances), or use the free, no-sign-up defaults.
2. Forward geocode an address with `GeocoderPool.geocode`.
3. Receive a `Geocode`: every provider's answer as a `Candidate` that knows which provider gave it, how precisely and how confidently that provider claims to have located it, and the parts of the address it reported; the multipoint of those answers, its hulls, minimum bounding circle and covariance ellipse, measures of how far apart the answers are and whether they contradict each other, and clusters of agreeing providers.

Reverse geocoding is also supported, returning a `ReverseGeocode`: the candidate addresses, with fuzzy de-duplication, extraction of the candidates that best match an expected string, a consensus address, agreement on each part of the address, and how far each provider's answer lies from the point that was asked about. Everything geometric that a forward result offers is available on a reverse result too.

All hull, circle and cluster computation happens in a local azimuthal equidistant projection centred on the candidates, so distances are in metres, and all returned geometries are Shapely objects in WGS84 longitude/latitude. Results export as GeoJSON feature collections whose features carry the provider, rank, address and cluster of each answer. The package is fully type-annotated.

![Seven candidate geocodes for "High Street, Lower Hutt", with their convex hull, concave hull, minimum bounding circle and clusters](docs/img/high-street.svg)

## Installation

Requires Python 3.11 or later.

```sh
pip install errorgeopy
pip install "errorgeopy[geopandas]"   # adds to_geodataframe()
pip install "errorgeopy[map]"         # adds explore(), a folium map
pip install "errorgeopy[countries]"   # adds pycountry, for country and region codes
```

## Quick start

```python
from errorgeopy import GeocoderPool

pool = GeocoderPool()  # Nominatim, ArcGIS and Photon: free, no sign-up
result = pool.geocode("High Street, Lower Hutt, New Zealand")

for candidate in result:  # one Candidate per answer per provider
    candidate.provider  # "Nominatim", "ArcGIS", ...
    candidate.address  # what that provider called the place
    candidate.point  # geopy Point; .location is the whole geopy result
    candidate.rank  # 0 for a provider's first choice
    candidate.precision  # Precision.POINT, STREET, LOCALITY, ...
    candidate.confidence  # the provider's match score, 0 to 1, or None
    candidate.bbox  # the provider's own box, (west, south, east, north), or None
    candidate.components  # {"house_number": ..., "street": ..., "city": ..., ...}

result.providers  # the providers that answered at all
result.multipoint  # shapely MultiPoint of every answer (WGS84)
result.mbc_radius  # radius of the minimum bounding circle, metres
result.mbc  # ... and the circle itself, as a polygon
result.convex_hull  # polygon of disagreement
result.concave_hull(0.3)  # tighter polygon of disagreement
result.centroid  # geometric centre of all answers
result.medoid  # the Candidate with the least total distance to the others
result.central  # the Candidate nearest the centroid: a stray between groups can be it
result.agreement(500)  # share of answers within 500 m of the medoid
result.contradiction()  # share of pairs further apart than their providers allow

for cluster in result.clusters():  # DBSCAN, 1 km neighbourhood, largest first
    cluster.providers  # which providers agree
    cluster.medoid  # a representative answer for the cluster

result.to_geojson()  # FeatureCollection: provider, rank, address, precision, ...
```

Reverse geocoding:

```python
result = pool.reverse((-41.2296258, 174.8828724))  # 2A Tory Street, Petone

result.addresses  # every provider's answer
result.dedupe(
    threshold=95
)  # fuzzily de-duplicated: wordings differing only in order, case or punctuation
result.extract("Tory Street, Petone")  # best (Candidate, score) pairs, 0 to 100
result.consensus  # the Candidate whose wording is most like all the others
result.similarities  # how alike each answer is to the consensus, 0 to 1
result.similarity()  # mean pairwise similarity of the addresses, 0 to 1
result.agreed_components  # the parts of the address every answer agrees on
result.component_agreement()  # ... and the share agreeing on each part
result.common_tokens()  # words every answer contains: a fallback for providers without components
result.displacements  # metres from the point asked about to each answer
result.nearest  # the Candidate that moved least (not one that echoes the point)
(
    result.medoid,
    result.mbc_radius,
    result.clusters(),
)  # the geometry of Geocode, over the matched features
```

`extract()` sorts the answers by how closely each matches an address you expected, which helps check a stored address against its coordinates. It scores with rapidfuzz's `token_set_ratio` after lower-casing and replacing punctuation (pass `processor=None` to compare the strings as sent, or a function of your own). Nothing else is normalised: "St" and "Street", or "Taitā" and "Taita", are different words, because how providers write an address is part of what is being measured. The scores rank answers against one expectation; they are not a pass mark. Words you expected that an answer leaves out count for little, so for the point at 2A Tory Street, Petone, "Cuba Street, Wellington" scores 87 against ArcGIS's "2A Tory Street, Lower Hutt, Wellington 5012, NZL", higher than "2A Tory Street, Petone" does (80).

To pick one address to report, as the medoid picks one position, take the consensus among each provider's first choice, leaving out answers that name only an area (a suburb, a town):

```python
result.first_choices().at_least(Precision.STREET).consensus
```

`consensus` compares addresses with `token_sort_ratio`, which counts words missing from either side, so the answer that wins is the most typical wording: at 2A Tory Street, Petone, OpenCage's "2A Tory Street, Petone, Lower Hutt 5012, New Zealand", not Nominatim's "2A, Tory Street, Petone, Lower Hutt, Lower Hutt City, Wellington, 5012, New Zealand / Aotearoa" nor Geocode.earth's "2A Tory Street". (Under `token_set_ratio`, as in `extract()`, an address containing all the others' words, or contained in all of them, is as alike as can be, so those extremes win; `consensus_by(scorer)` takes another scorer.) Points of interest are `POINT` precision, so they stay in, but they are outvoted: at Marienplatz, Munich, HERE's "Finanzgarten" and Nominatim's "Tabak-Lotto-Presse, Marienplatz, ..." lose to Photon's "Marienplatz, 80331, München, Bayern, Deutschland"; at the Empire State Building, the two radio stations lose to Mapbox's "350 Fifth Avenue, New York, New York 10118, United States". The most typical wording is not proof of the right address, though. Check it against `component_agreement()`, which shows whether providers agree on the street and house number. `nearest` is a weaker check: it says which provider found something closest, not whether it is the right thing.

ArcGIS's displacement is usually 0 m, and that is not a distance. When the point you ask about falls on an address ArcGIS knows (a `PointAddress`), ArcGIS sends that point back as the answer's position: `X` and `Y` in its raw response equal `InputX` and `InputY`, and the response holds no other position for the address. So at (51.5034, -0.1276) it names 11 Downing Street at 0 m, meaning "this point is on 11 Downing Street", while the other providers' answers lie 1 to 12 m away. Its points of interest and street ranges carry their own positions (Chopt Creative Salad, 1.7 m from (40.7484, -73.9857)). ArcGIS's `locationType=street` gives the street-side access point instead, metres away, and `featureTypes=PointAddress` gives the rooftop point only for a point off the building; geopy sends neither, and neither is the address's own position for a point on it. `displacements` keeps the 0 m, and `nearest` passes over answers that echo the point asked about, since they would always win whichever address they named.

The sections below take each part in turn. Their numbers come from real queries, some against a pool of keyed providers larger than the default, so yours will differ.

## Demo

A small interactive demo serves a local web page with a tab for each direction. Forward: geocode whatever you type across the free providers and map the disagreement: every candidate coloured by provider, the medoid, the bounding circle, hull, covariance ellipse, medoid circle and providers' boxes (each switched on and off under the map), agreement by address part, the clustering tree, and the agreement score and clusters recomputed as you drag the sliders. Reverse: click the map and see where each provider placed its answer, how far it moved from the point you asked about, the bounding circle and medoid of the answers, and how alike the addresses are. Responses are cached in memory, or in a file with `--cache demo.sqlite`.

```sh
python docs/demo.py                       # opens http://127.0.0.1:8765/
python docs/demo.py --config config.yml   # your own providers and keys
```

It needs nothing beyond the package: the server is the standard library's, and the page loads Leaflet and OpenStreetMap tiles from the web.

### Slides

A slide deck introduces the library, starting with the problem and ending with a batch report. The examples run live. Each example slide has a default query, point or list of queries that can be changed, and shows the Python that produces the result. The final slides summarise the batch that was just run. It uses the demo's server and the same options (`--config`, `--cache`); arrow keys move between slides, and the slide number is in the address.

```sh
python docs/slides.py                     # opens http://127.0.0.1:8766/
python docs/slides.py --cache slides.sqlite
```

## Working with results

### Composing views

A result is an ordered collection of candidates, and every way of narrowing it returns a collection of the same kind. So the filters compose, and every geometric property, score and clustering method is available on whatever is left:

```python
from errorgeopy import Precision

result.by_provider("ArcGIS")  # one provider's answers
result.first_choices()  # each provider's best-ranked answer only
result.at_least(Precision.STREET)  # drop suburb-level and vaguer answers
result.at_most(Precision.LOCALITY)  # drop streets and addresses
result.exactly(Precision.LOCALITY)  # places only
result.confident(0.9)  # only answers whose provider is at least 90% sure

# Disagreement among the providers' precise first choices, one vote each.
# Filter first: each provider is then represented by its best answer that
# passes, rather than dropped when its top answer does not.
confident = result.at_least(Precision.INTERPOLATED).first_choices()
confident.mbc_radius
confident.agreement(250)
confident.clusters()

# A cluster's members are a Geocode too, so the same questions apply inside it:
best = result.clusters()[0]
best.members.at_least(Precision.POINT).centroid
```

To compare like with like, `first_choices(precision)` takes each provider's best-ranked answer of exactly that precision, and leaves out providers with none. For "Petone", Photon ranks Petone railway station above the suburb, so its first choice is a point while everyone else's is the suburb:

```python
result = pool.geocode("Petone")
result.first_choices().agreement(500)  # 0.50; Photon's is the station
result.first_choices(Precision.LOCALITY).agreement(500)  # 0.62; its suburb
```

The same holds for reverse geocoding: `dedupe()`, `by_provider()`, `first_choices()`, `at_least()`, `at_most()`, `exactly()` and `confident()` all return a `ReverseGeocode`, so `result.dedupe().extract(...)` and `result.at_least(Precision.POINT).addresses` both work.

### Who answered

A provider that finds nothing, or fails and is skipped, adds no candidates, so a query that only one of five providers answered can still score perfect agreement. Every result records which providers were asked, in pool order, and how each responded:

```python
result.asked  # ['Nominatim', 'ArcGIS', 'Photon', 'GeocodeEarth', 'OpenCage']
result.answered  # ['ArcGIS']: returned at least one candidate
result.no_match  # ['Nominatim', 'Photon', 'OpenCage']
result.failed  # ['GeocodeEarth']: raised an error and was skipped
result.response_rate  # 0.2, len(answered) / len(asked)
result.agreement(100)  # 1.0, from one provider agreeing with itself

# These describe the query as sent, so views keep them; providers follows the view.
street = result.at_least(Precision.STREET)
street.providers  # the providers with an answer left after the filter
street.no_match  # unchanged: a provider filtered out is not "no match"
len(street.providers) / len(street.asked)  # the share the view still represents
```

A cached "no match" counts as no match. Failures are not cached, so a provider that fails is asked again next time. A collection built by hand has `asked`, `answered`, `no_match`, `failed` and `response_rate` of None unless it is given `asked=` (and optionally `no_match=` and `failed=`). When `asked` is known, `to_geojson()` adds `asked`, `answered`, `no_match` and `failed` as members of the FeatureCollection.

### Match precision

Providers describe how precisely they matched a query in their own terms: ArcGIS has an `Addr_type`, Google a `location_type`, Nominatim a `place_rank`, Photon a `type`. errorgeopy reads these into one ordered scale, `Precision`, so that a suburb centroid is never mistaken for a rooftop:

| `Precision` | Meaning |
|---|---|
| `POINT` | rooftop, parcel, building or point of interest |
| `INTERPOLATED` | a house number placed along a street segment |
| `STREET` | a whole street or an intersection |
| `LOCALITY` | city, town, suburb, neighbourhood or postcode |
| `REGION` | county, state, country |
| `UNKNOWN` | the provider did not say, or errorgeopy cannot read it |

`result.precisions` lists each answer's precision, and `at_least()`, `at_most()`, `exactly()` and `first_choices(precision)` filter on it. `at_least()` keeps `UNKNOWN` only when asked for `UNKNOWN` itself; `at_most()` never keeps it.

Mappings for Nominatim, Photon, ArcGIS, Geocode.earth (and so Pelias), OpenCage, HERE, MapBox, Geocodio, BANFrance and DataBC are tested against responses recorded from the live services; GoogleV3 follows its documentation. Anything else is `UNKNOWN`, and `register_precision(name, func)` adds your own. ArcGIS only reports its `Addr_type` when asked, so the pool requests it unless you set `out_fields` yourself. BANFrance's house numbers are `POINT` (the BAN positions each address itself) and its communes and *lieux-dits* `LOCALITY`; DataBC's `BLOCK` matches, and civic numbers it says were interpolated along a block, are `INTERPOLATED`.

### Match confidence

Precision says how finely a place was located; confidence says how sure the provider is that it is the right place. The two are independent: a provider can be certain of the suburb and unsure of the house. `candidate.confidence` is the provider's own match score normalised to 0 to 1, or None for providers that report none, and `result.confident(threshold)` keeps only the candidates at or above a score, dropping those without one. ArcGIS (`score`), Pelias and Geocode.earth (`confidence`), HERE (`queryScore`), Mapbox (`relevance`), Geocodio (`accuracy`), OpenCage (`confidence`, 1 to 10), BANFrance (`score`) and DataBC are mapped; Nominatim's `importance` is prominence rather than confidence and is deliberately not, and Google reports only a partial-match flag. DataBC's `score` is its points for the match's precision (68 for a town) less a penalty for each fault, so errorgeopy takes 100 less the penalties: an exact match on "Victoria, BC" is certain, and its precision says it is a town. BANFrance's reverse `score` falls with distance from the point asked about, as Pelias's reverse confidence does. `register_confidence(name, func)` adds your own.

### Bounding boxes

Most providers send a box with each answer: a few metres across for a rooftop, the size of the city for a match on the city. `candidate.bbox` is that box as `(west, south, east, north)`, so each provider's own sense of how vague its answer is can be combined with everyone else's:

```python
result = pool.geocode("Petone")

result.bboxes  # [(174.86, -41.239, 174.901, -41.218), ..., None]: None where no box was sent
result.bbox_union  # everywhere any provider's box reaches (a shapely geometry, WGS84)
result.bbox_intersection  # where every box overlaps: empty if any two disagree outright
result.bbox_coverage(3)  # where at least 3 boxes overlap

# One box per provider, when some were asked for several results:
result.first_choices().bbox_coverage(3)
```

The boxes mean different things: Nominatim, Photon, Pelias, Geocode.earth, OpenCage, Mapbox (for areas only) and Google's `bounds` give the extent of the matched place, while ArcGIS's `extent`, HERE's `mapView` and Google's `viewport` are map views suggested for showing it, padded around an address. Geocodio, BANFrance and DataBC send none, and Photon and ArcGIS none for reverse results. Candidates without a box take no part, so `bbox_coverage(k)` counts boxes, not answers. `register_bbox(name, func)` adds your own mapping.

### Address components

Each answer's `components` are the parts of the address as its provider reported them, read from the raw response by a mapping per provider: `house_number`, `street`, `locality` (the suburb), `city`, `subregion`, `region`, `postcode` and `country`, then `subregion_code`, `region_code` and `country_code`; None where the provider gave nothing. Comparing parts rather than whole address strings means a shared word in different parts (every answer on some "Road") never counts as agreement:

```python
result.components  # {"street": ["High Street", ...], "city": [...], ...}: each part, per answer
result.component_agreement()  # {"street": 1.0, "locality": 0.67, ...}: share agreeing on each part
result.agreed_components  # {"street": "High Street", "city": "Lower Hutt", ...}: parts every answer agrees on
```

Values are compared as normalised tokens, so `2A` and `2a` agree, and a missing value counts as disagreement. `COMPARED_COMPONENTS` lists the parts that are compared. Nominatim is asked for `addressdetails` and ArcGIS for its address fields by default, and `register_components(name, func)` adds a mapping for another provider.

### Countries and regions

Providers name the same country and region differently, in different languages: for "Marienplatz, München", four of seven say "Deutschland" and "Bayern", the rest "Germany" and "Bavaria". Most also send an ISO 3166 code, so each answer carries `country_code` (ISO 3166-1 alpha-2) and `region_code` (the first-level ISO 3166-2 subdivision) beside the names, and agreement on the country and region is counted by code:

```python
result = pool.geocode("Marienplatz, München").first_choices()

[c.components["country"] for c in result]  # ["Deutschland", ..., "Germany", ...]
[c.components["country_code"] for c in result]  # ["DE", "DE", ..., "DE"]
[c.components["region_code"] for c in result]  # ["DE-BY", "DE-BY", ..., "DE-BY"]

result.component_agreement()["region"]  # 1.0; by name alone, 4/7 = 0.57
result.agreed_components  # {"region": "Bayern", "country": "Deutschland",
#                            "region_code": "DE-BY", "country_code": "DE"}
```

Providers send codes in several forms ("de", "DEU", "BY", "DE-BY"). With the `countries` extra, [pycountry](https://pypi.org/project/pycountry/) turns them into one form, drops codes that are not ISO (Geocode.earth sends "WG" for Wellington, which is "NZ-WGN"), and looks up names where no code was sent (Photon sends no region code: "Bayern" becomes "DE-BY"). pycountry knows each country's English name and each region's name in ISO's list, usually the local one, so "Bavaria" alone is not found. Without the extra, only codes already in final form are kept, unchecked.

An answer without a code still agrees with a code when it uses the same name as an answer that has that code, as Photon's "Bayern" does with Nominatim's "Bayern" (`DE-BY`).

Providers also disagree on which level is the region. Most give the first level of ISO 3166-2 (England, Catalunya, Toscana), but Geocode.earth gives the level below (London, Barcelona, Firenze) and Mapbox does in some countries (the province of Barcelona, the Rhône department). `region_code` is always the first level: with pycountry, a lower-level code or name is rolled up to the region that contains it (`ES-B` to `ES-CT`, "Rhône" to `FR-ARA`), and Geocode.earth's `macroregion` is read as its region. The names stay as each provider wrote them, so Mapbox's "Florence" comes with `IT-52`, Tuscany. In Ireland, ISO's first level is the province, so County Dublin is `IE-L`, Leinster.

The level below the region is kept too, for reading, but not compared:

```python
result = pool.geocode("Lyon").first_choices()

result.subregions  # ["Métropole de Lyon", "Rhône", ..., "Rhône"]
result.subregion_codes  # ["FR-69M", None, ..., "FR-69"]: ISO 3166-2, where sent
result[0].subregion  # "Métropole de Lyon"
"subregion" in result.component_agreement()  # False
```

Providers' second levels differ in kind, not just in name: for Lyon some give the Métropole de Lyon and others the Rhône department, which since 2015 no longer includes the city; for London, the City of Westminster, London or Greater London. There is no common level to roll them into, so comparing them would count different levels as disagreement.

## Measuring disagreement

### Distance and agreement

`mbc_radius` says how far apart the answers are, in metres: the radius of the smallest circle that holds them all. `agreement(d)` is its dimensionless companion: the share of answers within `d` metres of the medoid, from 1 when everyone agrees down to `1/n` when nobody does. Choose `d` to suit the question: tens of metres for "is this the same building?", a kilometre for "is this the same neighbourhood?".

The bounding circle is set by the two answers furthest apart, so one wild answer stretches it. The medoid circle is not: it is the smallest circle about the medoid that holds a given share of the answers, and those left outside cannot move it. The covariance ellipse shows which way the answers spread, for example along a street:

```python
result.medoid_distances  # metres from each answer to the medoid
result.medoid_radius(0.75)  # metres about the medoid holding 3 in 4 answers
result.medoid_circle(0.75)  # ... and that circle, as a polygon
result.ellipse_axes()  # Ellipse(semi_major=8932.3, semi_minor=924.4, bearing=48.2)
result.ellipse(0.95)  # ... and the covariance ellipse itself, as a polygon
```

The ellipse's axes are in metres and its bearing in degrees clockwise from north. With the handful of answers a pool returns, it describes their spread rather than giving a calibrated interval.

### Contradiction and cluster entropy

Two more measures need no distance at all. `contradiction()` asks whether the disagreement matters, given what each provider claimed: two answers 2 km apart are compatible as suburb matches and contradictory as rooftops. Each answer gets a claimed radius: half the diagonal of its bounding box, but at least a rule-of-thumb radius for its precision (`TYPICAL_RADII`: 500 m for a street), since OpenStreetMap's box for a street is one short segment of it. Without a box, the rule of thumb alone is used. A pair contradicts when it is further apart than the sum of their radii. `cluster_entropy()` says how split the answers are, cutting the clustering tree (below) at its natural distance:

```python
result.claimed_radii()  # [14.2, 2500.0, None, ...]: metres, from boxes or precision
result.claimed_radii(typical=None)  # boxes only, no rule of thumb
result.displacement_ratios()  # (n, n): distance / (r_i + r_j); over 1 contradicts
result.contradiction()  # share of pairs that contradict, 0 to 1
result.first_choices().contradiction()  # ... one answer per provider
result.contradiction(typical=None)  # boxes only

result.cluster_entropy()  # 0.35 for High Street: 0 all together, 1 all apart
result.cluster_entropy(distance=500)  # ... at a cut of your choosing
```

### Leaving each provider out

Which provider is the odd one out? Asked for "Petone", seven providers answer Petone, New Zealand, and Geocodio answers Peotone, Illinois:

```python
first = result.first_choices()  # one answer per provider
first.odd_one_out()  # "Geocodio"
first.dissent()
# {"Geocodio": Dissent(provider="Geocodio", removed=1, mbc_shrink=6699975.1,
#                      agreement_gain=0.125, contradiction_drop=0.25),
#  "OpenCage": Dissent(provider="OpenCage", removed=1, mbc_shrink=2.3,
#                      agreement_gain=-0.018, contradiction_drop=-0.036),
#  ...}
```

`dissent()` leaves each provider's answers out in turn and reports how the measures change: how many metres smaller `mbc_radius` gets, how much higher `agreement(d)` gets and how much lower `contradiction()` gets, so that positive means the others agree better without it. Providers come most dissenting first, by the shrink of the bounding circle. `odd_one_out()` names the provider whose removal shrinks the circle most, but only if it stands out: by more than `d / 2` metres beyond any other provider (`d` defaults to 1000, as for `agreement`). With fewer than three providers, or when the answers form groups, or when two strays pull in opposite directions, there is no odd one out. Ask of `first_choices()`, so that each provider counts once and a provider's own scattered results do not count as dissent.

`medoid_distances` answers a different question: how far each answer is from the representative one. When the answers split into two groups, every answer in the smaller group is far from the medoid, but no single provider is the odd one out, since leaving any one out leaves the rest of its group holding the circle open. Distances are about each answer; dissent is about what each provider does to the set.

### Clustering

`clusters()` groups the answers, and so the providers that agree. Each cluster's `members` is itself a collection of the same type as the result, so everything above applies to it:

```python
for cluster in result.clusters():  # DBSCAN, 1 km neighbourhood, largest first
    cluster.label  # 0 for the largest cluster
    cluster.providers  # which providers agree
    cluster.precision  # the best precision among them
    cluster.confidence  # the best match confidence among them
    cluster.medoid  # a representative answer for the cluster
    cluster.members.multipoint  # each cluster is itself a Geocode

result.clusters().medoids  # one representative answer per cluster, largest first
result.clusters(epsilon=500)  # DBSCAN, 500 m
result.clusters("dbscan", min_samples=2).noise  # lone answers
result.clusters("hierarchical", distance=2000)  # complete linkage, 2 km
result.clusters("hierarchical", n_clusters=2)
result.clusters("hierarchical")  # cut at the natural distance (below)
result.clusters().labels  # one label per answer, -1 for noise
```

Distances are in metres. `clusters()` also takes a function of your own, from an `(n, 2)` array of coordinates in metres to `n` integer labels.

### The clustering tree

Hierarchical clustering cuts a tree, and `linkage()` returns that tree as a scipy linkage matrix, with heights in metres. Here it is for the seven High Street answers in the figure at the top:

```python
result.linkage()
# leaf a  leaf b  height (m)  size
# [[4,     5,       130.3,     2],   -> node 7:  Lower Hutt 5010 + Lower Hutt Central
#  [0,     3,       370.2,     2],   -> node 8:  Taita + Manor Park
#  [1,     7,      1323.3,     3],   -> node 9:  Boulcott joins node 7
#  [2,     8,      3010.4,     3],   -> node 10: Avalon joins node 8
#  [6,     9,      3602.7,     4],   -> node 11: Petone joins node 9
#  [10,    11,     9493.2,     7]]   -> node 12: everything
```

Each row merges two groups into a new node. Ids below the number of answers (here 7) are single answers, in the collection's order, and id `7 + k` is the group made by row `k`. Under complete linkage a merge happens at the distance between the groups' furthest members, so the height is the diameter of the new group: every answer in it lies within that distance of every other.

The other tree methods read off the same matrix:

```python
result.merge_distances()  # [130.3, 370.2, 1323.3, 3010.4, 3602.7, 9493.2]: the heights column
result.natural_distance()  # 6548.0: the middle of the largest gap (3.6 km to 9.5 km)
result.clusters("hierarchical").labels  # [1, 0, 1, 1, 0, 0, 0]: cut there, two clusters
result.clusters("hierarchical", distance=2000)  # four clusters: Avalon, Petone alone
result.join_distances()  # {("Nominatim", "Photon"): 3.1, ...}: when each pair of providers first agrees
```

The natural distance is a heuristic, and under complete linkage tends to favour few clusters; look at the merge distances themselves before trusting it.

It also has a noise floor. A tree always has a largest gap, so without one, three rooftop answers a metre apart would be split at the larger of their tiny gaps. Merges at or below `min_distance` are not counted as structure: when every merge is below it the candidates are one cluster, and otherwise the largest gap is sought from the floor up. By default the floor is `noise_floor()`, twice the smallest of the candidates' `claimed_radii()` (two answers each within that radius of the truth can be that far apart and both be right): 20 m when the most precise answer is a rooftop, 1 km when it is a street, and 0 when no answer claims a precision. `cluster_entropy()` and `clusters("hierarchical")` take `min_distance` too; pass 0 to count every merge.

![The complete-linkage tree of the seven High Street answers, with joins from 130 m to 9.5 km and the natural cut at about 6.5 km splitting them into two clusters](docs/img/high-street-tree.svg)

errorgeopy draws no plots itself, but scipy draws the dendrogram from the matrix, given matplotlib:

```python
import matplotlib.pyplot as plt
from scipy.cluster.hierarchy import dendrogram

dendrogram(
    result.linkage(),
    labels=[c.address for c in result.candidates],
    color_threshold=result.natural_distance(),
    orientation="right",
)
plt.xlabel("merge distance (m)")
plt.show()
```

The demo draws the tree for each live query too. Click it to cut there.

### Ratios

Other unitless measures fall straight out of the numbers above. For the High Street answers:

```python
# Separation: how cleanly the groups part. The merge just above the natural
# cut over the one just below it; near 1 is a smear, well above is a clean split.
heights, cut = result.merge_distances(), result.natural_distance()
i = next(k for k, h in enumerate(heights) if h > cut)
heights[i] / heights[i - 1]  # 9493 / 3603 = 2.63

# Elongation: near 0, the answers lie along a line (a long street, a
# valley); near 1, they scatter evenly.
axes = result.ellipse_axes()
axes.semi_minor / axes.semi_major  # 0.10: strung along the Hutt Valley

# Outlier dominance: well below 1, a few far-off answers set the bounding
# circle. Above 1, as here, the answers form separate groups, so the medoid
# sits in one of them, off-centre.
result.medoid_radius(0.75) / result.mbc_radius  # 1.18
```

## Maps and export

```python
result.to_geojson()  # FeatureCollection: provider, rank, address, precision, confidence
result.clusters().to_geojson()  # ... plus a cluster label per feature
result.to_geodataframe()  # the same as a GeoDataFrame, with the geopandas extra
result.explore()  # a folium map to eyeball it, with the map extra; .save("map.html")
result.clusters().explore()  # ... coloured by cluster
result.explore(boxes=False)  # layers: hull, circle, ellipse, medoid_circle, boxes
```

Results also have `__geo_interface__`, so other GeoJSON-aware libraries accept them directly.

Answers either side of the 180° meridian (Fiji, Chukotka, the Aleutians) are measured correctly, since the local projection is centred on the circular mean of their longitudes. A shape returned in longitude and latitude (a hull, circle or ellipse) that crosses that meridian is split there into a `MultiPolygon` (or `MultiLineString`) with every longitude from -180 to 180, as GeoJSON ([RFC 7946](https://www.rfc-editor.org/rfc/rfc7946#section-3.1.9)) asks, so a hull around 179.99 and -179.99 is two slivers either side of the meridian rather than a band around the world; shapes that do not cross are unchanged. `explore()` draws such shapes joined up, with the answers beside them at 180.01 rather than -179.99, since Leaflet takes longitudes past 180. Providers' bounding boxes that cross the meridian are still read as no box (see `errorgeopy.bbox`).

`explore()` colours each answer by provider (or by cluster) and rings the medoid. Its layers, each switched on and off in the map's layer control and left out altogether by passing False, are the bounding circle, convex hull, 95% covariance ellipse, 75% medoid circle and each provider's own box; the boxes start switched off, since many answers make many boxes. A reverse result also shows the point asked about, with a line to each answer. A circle or ellipse with a radius over 2,500 km (`errorgeopy.explore.MAX_SHAPE_RADIUS`, usually because of an answer on the wrong continent) is listed as too large rather than drawn distorted: filter the outlier out first, for example with `result.clusters()[0].members.explore()`.

A saved map opened straight from disk shows "access blocked" tiles, because OpenStreetMap's tile servers want a Referer and browsers send none for `file://` pages: view it in a notebook, serve it (`python -m http.server`, then `http://localhost:8000/map.html`), or pass `tiles=` another provider.

## Configuring providers

Anything geopy supports can be used. Configuration is keyed by geopy geocoder name. Within each provider's block, `geocode` and `reverse` hold keyword arguments for those methods, `limits` the rate limit and retry settings, and `cache` what a cache may keep of its answers (both below); everything else goes to the geocoder's constructor. Values may refer to environment variables as `${NAME}` or `${NAME:-default}`, so API keys can stay out of the file.

A key of your own with a `geocoder` field names a second instance of the same software, such as a self-hosted Nominatim or Pelias next to the public one. The key is then the provider's name in every result, so `providers`, `by_provider()` and `Cluster.providers` tell the two apart, while the provider defaults and precision mapping still follow the geopy class.

```yaml
# config.yml
Nominatim:
  user_agent: my-application
  geocode:
    country_codes: nz
    exactly_one: false
  limits:
    min_delay_seconds: 1.0
ArcGIS:
  geocode:
    exactly_one: true
GoogleV3:
  api_key: ${GOOGLE_API_KEY}
  limits:
    max_retries: 5
nominatim-local:
  geocoder: Nominatim
  domain: nominatim.example.internal
  limits:
    min_delay_seconds: 0
    concurrency: 4
```

```python
pool = GeocoderPool.fromfile("config.yml")  # YAML or JSON
pool = GeocoderPool({"Nominatim": {"user_agent": "my-application"}})

from geopy.geocoders import Nominatim, Photon
from errorgeopy import Geocoder

pool = GeocoderPool(geocoders=[Nominatim(user_agent="my-application"), Photon()])

local = Nominatim(domain="nominatim.example.internal", user_agent="my-application")
pool = GeocoderPool(
    geocoders=[
        Nominatim(user_agent="my-application"),
        Geocoder.from_instance(local, name="nominatim-local"),
    ]
)
```

Two free, keyless official geocoders are mapped in full (precision, confidence, components and cache policy) but are not in the default pool, since each covers one region: `BANFrance`, France's Base Adresse Nationale, and `DataBC`, the British Columbia Address Geocoder. Add them when your addresses are there. BANFrance's department and region come from its `context`, with its department code checked and rolled up to the ISO region; DataBC sends only the province code, so its region is `BC` and its region code `CA-BC`. Neither sends a country name or a box, and DataBC sends no postcode. geopy's DataBC has no reverse geocoding, so a pool with it answers reverse queries from its other providers.

```yaml
# config.yml for French addresses
Nominatim:
  user_agent: my-application
  geocode:
    country_codes: fr
Photon: {}
BANFrance:
  geocode:
    limit: 5
    exactly_one: false
```

A reference to an unset variable with no default raises `ConfigError` when the pool is built, not when the first query fails. Providers that still fail after their retries are skipped with a warning by default; pass `skip_errors=False` to raise instead. Please respect each provider's usage policy, in particular Nominatim's request for a descriptive user agent and at most one request per second.

### Rate limits and retries

Every provider's calls pass through geopy's `RateLimiter`. A `limits` block in the configuration sets `min_delay_seconds` between requests to that provider, and `max_retries` and `error_wait_seconds` for service errors (timeouts, quota, outages); the defaults are no delay, two retries, five seconds apart. Nominatim defaults to a one second delay, as its usage policy asks. The limit belongs to the provider, so it applies to single `geocode` calls in your own loop as well as to batches, and to `geocode` and `reverse` together.

In a batch each provider sends one request at a time by default. `concurrency` keeps more in flight, which helps when a provider's responses are slower than its rate limit: four at once against a service answering in 800 ms takes a quarter of the time. The rate limit still spaces the start of each request, so `concurrency` never raises the request rate above what `min_delay_seconds` allows. Leave Nominatim's public server at the defaults.

### Caching

`GeocoderPool(cache=...)` names a SQLite file (or an `errorgeopy.Cache`) in which providers' answers are kept, keyed by provider, configuration, method, arguments and query, so re-running a batch, or geocoding the same address again next week, sends no requests. "No match" is cached, and a cached "no match" is reported as one in `no_match`; failures are not cached. `Cache(path, max_age=...)` expires old entries, since providers' answers do change over time. `pool.close()`, or `with GeocoderPool(cache=...) as pool:`, closes a cache file the pool opened; a `Cache` you pass in is yours to close.

Providers differ in what they let you keep. A `cache` setting per provider says what the cache may store of its answers: `full` (the default), `point` (coordinates only, so a cached candidate has no address, precision, confidence, components or box) or `off`, optionally with a `max_age` in seconds. Under `point`, an answer is complete when it is fetched and bare when it comes back from the cache, so the same query can measure differently on a second run: precision filters, `contradiction()` and component agreement see that provider's answers as unknown. The defaults follow the providers' published terms: ArcGIS forbids storing results unless the request pays for storage, so it is `off`; Google allows coordinates for 30 days, so it is `point` with a `max_age`; Mapbox forbids caching results from the temporary endpoint geopy uses, so it is `off`; HERE allows results for 30 days, so it is `full` with a `max_age`; BANFrance and DataBC are open data (the Licence Ouverte 2.0 and the Open Government Licence – British Columbia), so they are `full`; Nominatim asks that results be cached. Check the terms of each provider you use before keeping a cache on disk, and override the default when your licence differs:

```yaml
ArcGIS:
  cache: full                 # with a licence to store results
GoogleV3:
  cache: {policy: point, max_age: 604800}
```

## Bulk geocoding

`geocode_many` and `reverse_many` take any iterable of queries and yield one result per query, in order, as each completes. Each provider works through the list in its own thread at its own rate limit, so Nominatim's one request per second never holds ArcGIS back, and a long list starts producing results at once. Identical queries are sent once. Every result knows its `query`, which also appears in its GeoJSON features, so a whole batch can be written out as one feature collection.

```python
from tqdm import tqdm  # optional: any iterable wrapper will do

pool = GeocoderPool.fromfile("config.yml", cache="geocodes.sqlite")
addresses = [line.strip() for line in open("addresses.txt")]

features = []
for result in tqdm(pool.geocode_many(addresses), total=len(addresses)):
    print(result.query, result.agreement(100), result.precisions)
    features += result.clusters().features()
```

### Comparing providers across a batch

One query says which providers disagree about one address; a batch says which providers to trust for your addresses. `batch_report()` summarises each provider across many results, in one pass, so `geocode_many()` can go straight in:

```python
from errorgeopy import batch_report

report = batch_report(pool.geocode_many(addresses))

photon = report.providers["Photon"]  # a ProviderReport
photon.asked, photon.answered, photon.no_match, photon.failed  # counts of queries
photon.answer_rate, photon.no_match_rate, photon.failure_rate  # ... over asked
photon.median_distance  # metres from its first choice to the medoid of the first choices
photon.p90_distance  # ... the 90th percentile: how far off it is when it is off
photon.odd_one_out, photon.odd_one_out_rate  # times it was odd_one_out(), and the share
photon.precisions  # {Precision.POINT: count, ..., Precision.UNKNOWN: count}: of its first choices
photon.confidence  # mean match confidence of its first choices, or None

report.median_distance("Photon", "ArcGIS")  # metres between their first choices
report.pairs  # a ProviderPair, with median and p90, for every pair that met
```

Each provider counts once per query: everything about answers is measured on each result's `first_choices()`. Distance from the medoid and the odd one out are counted only over queries with first choices from at least three providers (`compared`), since with two the medoid is simply whichever came first, and `odd_one_out()` needs three. Results are taken as given, so pass views to measure what they hold: `batch_report(r.at_least(Precision.STREET) for r in results)`. `distance=` is passed to `odd_one_out()`. Results built by hand without `asked` contribute their candidates but no response counts. The report is numbers only; plot it however you like.

A provider that is often the odd one out, or has a long 90th-percentile distance, is the one to look at first, but the report cannot say which provider is right: a provider can be alone and correct.

### From async code

errorgeopy is synchronous. In an async web framework (FastAPI, aiohttp, Starlette), run each call in a thread so the event loop keeps serving other requests while the providers answer. One pool can be shared: its cache and each provider's rate limit are safe across threads.

```python
from __future__ import annotations

import asyncio

pool = GeocoderPool.fromfile("config.yml", cache="geocodes.sqlite")


async def check(address: str) -> float | None:
    result = await asyncio.to_thread(pool.geocode, address)
    return result.first_choices().agreement(100)
```

## Command line

The same from the shell. `errorgeopy geocode` and `errorgeopy reverse` take queries on the command line, from a CSV file, or one per line from standard input (`--input -`), run them through the pool in order, and write text to read, GeoJSON (every candidate as a Feature with its query and cluster label), CSV (one row per candidate) or a summary (one CSV row per query: candidates, providers, the providers asked, how many answered and which found no match or failed, agreement, bounding radius, clusters, natural cut distance and medoid; for reverse geocoding, similarity, the nearest answer and the consensus instead).

`--precision` (exactly), `--at-least`, `--at-most` and `--confident` narrow the candidates as the Python views do, and `--first` then keeps each provider's best-ranked answer that is left: `--first --precision locality` is `first_choices(Precision.LOCALITY)`. `--distance` sets the agreement distance and `--epsilon` the DBSCAN neighbourhood, both in metres and 1000 by default.

`--flag` writes only the queries that need a person. Each condition is a metric, `<`, `>`, `<=` or `>=`, and a number, measured on what is written out (after `--first` and the other filters): `agreement` (at `--distance`), `contradiction`, `entropy` (`cluster_entropy()`), `radius` (`mbc_radius`, metres), `response` (`response_rate`), `providers` (how many have a candidate) and, for reverse geocoding, `similarity` (how alike the addresses are, 0 to 1; never met by forward results). Repeat it to flag queries meeting any of the conditions. Quote each condition, since the shell reads `<` and `>` as redirection. A measure that is undefined for a query, such as the agreement of a single answer, never meets a condition, on either side; flag those with `providers<2` or `response<0.5`. In Python, `Condition.parse("agreement<0.6")` reads the same conditions and `.met(result, distance)` tests one.

`--format report` prints a table of how each provider fared across the batch (from `batch_report()`, after the filters and `--flag`), and the median distance between each pair of providers' first choices; `--format report-csv` writes the providers' rows as CSV.

```sh
errorgeopy geocode "High Street, Lower Hutt"
errorgeopy geocode --config config.yml --cache geocodes.sqlite \
    --input addresses.csv --column address --format geojson > out.geojson
errorgeopy geocode --input addresses.csv --format summary --confident 0.9
errorgeopy reverse -- -41.2296,174.8829          # -- because of the minus sign
errorgeopy reverse --input points.csv --columns lat,lon --format csv
errorgeopy geocode --input addresses.csv --first --format summary \
    --flag 'contradiction>0.3' --flag 'agreement<0.6' --flag 'providers<2'
errorgeopy geocode --input addresses.csv --cache geocodes.sqlite --first --format report
errorgeopy geocode --help
```

Text output starts each query with a line such as `3 of 5 providers answered (no match: Photon; failed: OpenCage)`. Providers that fail are skipped with a warning on standard error, or stop the run with `--fail`. `python -m errorgeopy` runs the same command.

## Why?

Geocoding is very hard, although consumer-grade APIs make the process seem very easy. Intuitively, it does seem easy: address goes in, point comes out.

But what if two different geocoding services both claim a successful address-level match, but the output location is different? If it is a subtle difference, it probably doesn't matter, especially if both addresses are within the same parcel. If it is a significant difference, it is possible that the two services have identified an ambiguity in the input address, or that one of them is just wrong, or that one of them can only match down to the suburb, and not the street or numbered address. Using more services may help you identify such a situation and ignore such "minority opinions". **This is exactly what errorgeopy can do for you.**

For a vague query like "High Street, Lower Hutt" (there are several), a pool of providers returns a handful of answers a few kilometres apart, as in the figure at the top. If you know your input to be well specified, you might pick the largest cluster and disregard the stragglers. If the input really is vague, the radius of the bounding circle tells you how vague, in metres, the agreement score tells you what share of the providers stand together, and the hull tells you where.

### Reading material

- [Why does Google think Vermont is in Morristown?](http://www.sevendaysvt.com/vermont/wtf-why-does-google-think-vermont-is-in-morristown/Content?oid=3348157)

## Development

```sh
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pre-commit install     # ruff lint and format on each commit
pytest                 # offline tests, run in CI on every push
pytest -m network      # tests against live providers, run weekly in CI
ERRORGEOPY_WITHOUT_PYCOUNTRY=1 pytest  # as if the countries extra were not installed
ruff check . && ruff format --check . && mypy
python docs/make_figure.py       # regenerate the README figure
python docs/make_dendrogram.py   # ... and the clustering tree
python docs/demo.py              # interactive demo on http://127.0.0.1:8765/
```

Documentation is built with Sphinx from the docstrings:

```sh
cd docs && make html
```

The roadmap lives in [TODO.md](TODO.md).

### Releasing

Write the changes under a `vX.Y.Z, unreleased -- Summary` heading at the top of `CHANGES.txt`. Then, on an up-to-date, clean master:

```sh
python scripts/release.py patch --dry-run   # or major, minor, or an explicit 2.0.0
python scripts/release.py patch
```

The script sets `__version__`, replaces "unreleased" with today's date, commits and pushes master, and creates a draft GitHub release tagged with the version at that commit, with the `CHANGES.txt` entry as its notes. A draft creates no tag and triggers nothing. Check it, then publish it on GitHub or with `gh release edit vX.Y.Z --draft=false`.

Publishing starts the Release workflow. It checks that the tag matches `__version__`, builds the wheel and sdist, uploads them to PyPI by trusted publishing (no API token), and attaches them to the release. Read the Docs builds the tag, and `stable` then points at it.

Any issue, pull request, feature request, or general comment is more than welcome.

## Acknowledgements

This was the first Python project I really took care to make generally accessible to the public in a standard manner, and I am indebted to Jeff Knupp's [*Open Sourcing a Python Project the Right Way*](https://jeffknupp.com/blog/2013/08/16/open-sourcing-a-python-project-the-right-way/).
