import json
import warnings

import geopy.exc
import pytest
import yaml
from geopy.geocoders import ArcGIS, Nominatim
from geopy.geocoders.base import Geocoder as GeopyGeocoder
from geopy.location import Location as GeopyLocation

import errorgeopy
from errorgeopy import Address, Geocoder, GeocoderPool, Location, default_geocoders
from errorgeopy.geocoders import _action

from .conftest import make_location

# --------------------------------------------------------------------------- #
# Fakes
# --------------------------------------------------------------------------- #


class FakeGeocoder(GeopyGeocoder):
    """A geopy-shaped geocoder that returns canned results and records calls."""

    def __init__(self, results=None, error=None, **kwargs):
        super().__init__(**kwargs)
        self.results = results if results is not None else []
        self.error = error
        self.calls = []

    def geocode(self, query, *, exactly_one=True, **kwargs):
        self.calls.append(("geocode", query, kwargs))
        if self.error:
            raise self.error
        if exactly_one:
            return self.results[0] if self.results else None
        return list(self.results)

    def reverse(self, query, *, exactly_one=True, **kwargs):
        self.calls.append(("reverse", query, kwargs))
        if self.error:
            raise self.error
        if exactly_one:
            return self.results[0] if self.results else None
        return list(self.results)


class ForwardOnly(GeopyGeocoder):
    def geocode(self, query, **kwargs):
        return make_location("fwd", 0, 0)

    def reverse(self, query, **kwargs):
        raise NotImplementedError


# --------------------------------------------------------------------------- #
# Geocoder wrapper
# --------------------------------------------------------------------------- #


def test_geocoder_from_name_and_config():
    g = Geocoder(
        "Nominatim",
        {
            "user_agent": "test",
            "geocode": {"country_codes": "nz"},
            "reverse": {"language": "en"},
        },
    )
    assert g.name == "Nominatim"
    assert g.config == {"user_agent": "test"}
    assert g.geocode_kwargs == {"country_codes": "nz"}
    assert g.reverse_kwargs == {"language": "en"}
    assert "Nominatim" in repr(g)
    instance = g.geocoder
    assert isinstance(instance, Nominatim)
    assert g.geocoder is instance, "instance is built once"


def test_geocoder_does_not_mutate_config():
    cfg = {"user_agent": "test", "geocode": {"exactly_one": False}}
    Geocoder("Nominatim", cfg)
    assert cfg == {"user_agent": "test", "geocode": {"exactly_one": False}}


def test_geocoder_from_instance():
    fake = FakeGeocoder()
    g = Geocoder.from_instance(fake, {"geocode": {"exactly_one": False}})
    assert g.name == "FakeGeocoder"
    assert g.geocoder is fake
    assert g.geocode_kwargs == {"exactly_one": False}
    with pytest.raises(TypeError):
        Geocoder.from_instance("Nominatim")


def test_geocoder_unknown_service():
    with pytest.raises(geopy.exc.GeocoderNotFound):
        _ = Geocoder("NoSuchService").geocoder


# --------------------------------------------------------------------------- #
# _action
# --------------------------------------------------------------------------- #


def test_action_flattens_results():
    loc = make_location("a", 0, 0)
    assert _action(FakeGeocoder([loc]), "q", "geocode") == [loc]
    assert _action(FakeGeocoder([loc]), "q", "geocode", {"exactly_one": False}) == [loc]
    assert _action(FakeGeocoder([]), "q", "geocode") == []
    assert _action(ForwardOnly(), "q", "reverse") == []
    with pytest.raises(AttributeError):
        _action(FakeGeocoder(), "q", "nonsense")


def test_action_skips_service_errors_with_warning():
    g = FakeGeocoder(error=geopy.exc.GeocoderTimedOut("slow"))
    with pytest.warns(UserWarning, match="FakeGeocoder.geocode failed"):
        assert _action(g, "q", "geocode") == []
    with pytest.raises(geopy.exc.GeocoderTimedOut):
        _action(g, "q", "geocode", skip_errors=False)


def test_action_does_not_swallow_programming_errors():
    g = FakeGeocoder(error=ValueError("bug"))
    with pytest.raises(ValueError):
        _action(g, "q", "geocode")


# --------------------------------------------------------------------------- #
# GeocoderPool construction
# --------------------------------------------------------------------------- #


def test_pool_from_config_dict():
    cfg = {
        "Nominatim": {"user_agent": "test"},
        "ArcGIS": {"geocode": {"exactly_one": True}},
    }
    pool = GeocoderPool(cfg)
    assert pool.config == cfg
    assert [g.name for g in pool.geocoders] == ["Nominatim", "ArcGIS"]
    assert len(pool) == 2
    assert str(pool) == "Nominatim\nArcGIS"
    assert "Nominatim" in repr(pool)
    assert isinstance(pool.geocoders[1].geocoder, ArcGIS)
    assert cfg == {
        "Nominatim": {"user_agent": "test"},
        "ArcGIS": {"geocode": {"exactly_one": True}},
    }


def test_pool_from_config_file_yaml(configfile):
    pool = GeocoderPool.fromfile(configfile)
    with open(configfile) as f:
        assert pool.config == yaml.safe_load(f)
    assert all(isinstance(g.geocoder, GeopyGeocoder) for g in pool.geocoders)


def test_pool_from_config_file_with_caller(configfile):
    pool = GeocoderPool.fromfile(configfile, yaml.safe_load)
    assert [g.name for g in pool.geocoders] == ["ArcGIS", "Nominatim"]


def test_pool_from_config_file_json(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"ArcGIS": {"reverse": {"distance": 500}}}))
    pool = GeocoderPool.fromfile(path)
    assert pool.geocoders[0].reverse_kwargs == {"distance": 500}


def test_pool_from_instances():
    a, b = FakeGeocoder(), ArcGIS()
    pool = GeocoderPool(geocoders=[a, Geocoder.from_instance(b)])
    assert pool.config is None
    assert [g.geocoder for g in pool.geocoders] == [a, b]


def test_pool_default_geocoders_are_lazy_and_free():
    names = [type(g).__name__ for g in default_geocoders()]
    assert names == ["Nominatim", "ArcGIS", "Photon"]
    assert "GoogleV3" not in names, "needs an API key, so not a default"
    pool = GeocoderPool()
    assert [g.name for g in pool.geocoders] == names
    nominatim = pool.geocoders[0].geocoder
    assert nominatim.headers["User-Agent"] == f"errorgeopy/{errorgeopy.__version__}"


def test_pool_rejects_bad_arguments():
    with pytest.raises(TypeError):
        GeocoderPool(config=["Nominatim"])
    with pytest.raises(TypeError):
        GeocoderPool(geocoders="Nominatim")
    with pytest.raises(TypeError):
        GeocoderPool(geocoders=[object()])
    with pytest.raises(TypeError):
        GeocoderPool(config={}, geocoders=[])


def test_pool_dedupes_by_name_with_warning():
    with pytest.warns(UserWarning, match="Duplicate geocoder"):
        pool = GeocoderPool(geocoders=[FakeGeocoder(), FakeGeocoder()])
    assert len(pool) == 1


# --------------------------------------------------------------------------- #
# GeocoderPool queries (no network)
# --------------------------------------------------------------------------- #


def test_geocode_merges_results_from_all_providers(high_street):
    a = FakeGeocoder(high_street[:3])
    b = FakeGeocoder(high_street[3:])
    pool = GeocoderPool(
        geocoders=[
            Geocoder("A", {"geocode": {"exactly_one": False}}, instance=a),
            Geocoder("B", {"geocode": {"exactly_one": False}}, instance=b),
        ]
    )
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        result = pool.geocode("High Street, Lower Hutt")
    assert isinstance(result, Location)
    assert len(result) == 7
    assert result.locations == high_street
    assert a.calls == [("geocode", "High Street, Lower Hutt", {})]
    assert result.mbc_radius > 0


def test_geocode_exactly_one_default(high_street):
    pool = GeocoderPool(geocoders=[FakeGeocoder(high_street)])
    assert len(pool.geocode("q")) == 1


def test_geocode_per_call_kwargs_override_config(high_street):
    fake = FakeGeocoder(high_street)
    pool = GeocoderPool(
        geocoders=[
            Geocoder(
                "F", {"geocode": {"exactly_one": True, "language": "en"}}, instance=fake
            )
        ]
    )
    result = pool.geocode("q", exactly_one=False, language="mi")
    assert len(result) == 7
    assert fake.calls[-1][2] == {"language": "mi"}


def test_geocode_skips_failing_provider(high_street):
    good = FakeGeocoder(high_street[:1])
    bad = FakeGeocoder(error=geopy.exc.GeocoderUnavailable("down"))
    pool = GeocoderPool(
        geocoders=[Geocoder("good", instance=good), Geocoder("bad", instance=bad)]
    )
    with pytest.warns(UserWarning, match="FakeGeocoder.geocode failed"):
        result = pool.geocode("q")
    assert len(result) == 1


def test_geocode_raises_when_skip_errors_false(high_street):
    bad = FakeGeocoder(error=geopy.exc.GeocoderQuotaExceeded("quota"))
    pool = GeocoderPool(geocoders=[bad], skip_errors=False)
    with pytest.raises(geopy.exc.GeocoderQuotaExceeded):
        pool.geocode("q")


def test_geocode_no_results(high_street):
    pool = GeocoderPool(geocoders=[FakeGeocoder([]), ForwardOnly()])
    result = pool.reverse((-41.2, 174.9))
    assert isinstance(result, Address)
    assert len(result) == 0


def test_reverse_merges_results(petone):
    pool = GeocoderPool(
        geocoders=[
            Geocoder(
                "A",
                {"reverse": {"exactly_one": False}},
                instance=FakeGeocoder(petone[:2]),
            ),
            Geocoder("B", instance=FakeGeocoder(petone[2:])),
        ]
    )
    result = pool.reverse((-41.2296258, 174.8828724))
    assert isinstance(result, Address)
    assert len(result) == 3
    assert all(isinstance(a, GeopyLocation) for a in result)
    assert len(result.dedupe()) <= 3


# --------------------------------------------------------------------------- #
# Live services
# --------------------------------------------------------------------------- #


@pytest.mark.network
def test_live_geocode_default_pool():
    pool = GeocoderPool()
    result = pool.geocode("High Street, Lower Hutt, New Zealand")
    assert isinstance(result, Location)
    assert len(result) >= 2
    assert result.mbc_radius >= 0
    assert result.clusters is not None


@pytest.mark.network
def test_live_geocode_from_configfile(configfile):
    pool = GeocoderPool.fromfile(configfile)
    for query in (
        "66 Great North Road, Grey Lynn, Auckland, 1021, New Zealand",
        "Oriental Vay, Wellington, NZ",  # deliberate typo
        "ZJ6AZ2Ixgp1or4O",  # nonsense
    ):
        result = pool.geocode(query)
        assert isinstance(result, Location)
        assert result.multipoint is None or result.multipoint.is_valid


@pytest.mark.network
def test_live_reverse_from_configfile(configfile):
    pool = GeocoderPool.fromfile(configfile)
    result = pool.reverse((-41.2296258, 174.8828724))  # 10 Aurora Street, Petone
    assert isinstance(result, Address)
    assert len(result) >= 1
    assert isinstance(result.longest_common_substring(), str)
    assert len(result.dedupe()) <= len(result)
    best = result.extract("Aurora Street, Petone")
    assert best and best[0][1] > 50
