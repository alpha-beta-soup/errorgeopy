from __future__ import annotations

import json
import warnings
from typing import Any

import geopy.exc
import pytest
import yaml
from geopy.geocoders import ArcGIS, Nominatim
from geopy.geocoders.base import Geocoder as GeopyGeocoder
from geopy.location import Location as GeopyLocation

import errorgeopy
from errorgeopy import (
    Candidate,
    ConfigError,
    Geocode,
    Geocoder,
    GeocoderPool,
    Precision,
    ReverseGeocode,
    default_geocoders,
    expand_env,
)
from errorgeopy.geocoders import PROVIDER_DEFAULTS, _action

from .conftest import make_location, some

# --------------------------------------------------------------------------- #
# Fakes
# --------------------------------------------------------------------------- #


class FakeGeocoder(GeopyGeocoder):  # type: ignore[misc]
    """A geopy-shaped geocoder that returns canned results and records calls."""

    def __init__(
        self,
        results: list[GeopyLocation] | None = None,
        error: Exception | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.results: list[GeopyLocation] = results if results is not None else []
        self.error = error
        self.calls: list[tuple[str, Any, dict[str, Any]]] = []

    def geocode(self, query: Any, *, exactly_one: bool = True, **kwargs: Any) -> Any:
        self.calls.append(("geocode", query, kwargs))
        if self.error:
            raise self.error
        if exactly_one:
            return self.results[0] if self.results else None
        return list(self.results)

    def reverse(self, query: Any, *, exactly_one: bool = True, **kwargs: Any) -> Any:
        self.calls.append(("reverse", query, kwargs))
        if self.error:
            raise self.error
        if exactly_one:
            return self.results[0] if self.results else None
        return list(self.results)


class ForwardOnly(GeopyGeocoder):  # type: ignore[misc]
    def geocode(self, query: Any, **kwargs: Any) -> GeopyLocation:
        return make_location("fwd", 0, 0)

    def reverse(self, query: Any, **kwargs: Any) -> None:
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
# Environment variables in configuration
# --------------------------------------------------------------------------- #


def test_expand_env(monkeypatch):
    monkeypatch.setenv("EG_KEY", "secret")
    monkeypatch.delenv("EG_MISSING", raising=False)
    assert expand_env("${EG_KEY}") == "secret"
    assert expand_env("key=${EG_KEY}!") == "key=secret!"
    assert expand_env("${EG_MISSING:-fallback}") == "fallback"
    assert expand_env("${EG_MISSING:-}") == ""
    assert expand_env("${EG_KEY:-ignored}") == "secret"
    assert expand_env({"a": ["${EG_KEY}", 1, None], "b": {"c": "${EG_KEY}"}}) == {
        "a": ["secret", 1, None],
        "b": {"c": "secret"},
    }
    assert expand_env(42) == 42
    assert expand_env("$EG_KEY and ${not valid}") == "$EG_KEY and ${not valid}"
    with pytest.raises(ConfigError, match="EG_MISSING"):
        expand_env("${EG_MISSING}")


def test_geocoder_config_expands_env(monkeypatch):
    monkeypatch.setenv("EG_UA", "agent-from-env")
    g = Geocoder(
        "Nominatim",
        {"user_agent": "${EG_UA}", "geocode": {"language": "${EG_LANG:-en}"}},
    )
    assert g.config == {"user_agent": "agent-from-env"}
    assert g.geocode_kwargs == {"language": "en"}
    assert g.geocoder.headers["User-Agent"] == "agent-from-env"


def test_pool_keeps_unexpanded_config_and_fails_early(monkeypatch, tmp_path):
    monkeypatch.setenv("EG_UA", "x")
    cfg = {"Nominatim": {"user_agent": "${EG_UA}"}}
    pool = GeocoderPool(cfg)
    assert pool.config == cfg, "secrets are not copied into the pool's config"
    assert pool.geocoders[0].config == {"user_agent": "x"}
    monkeypatch.delenv("EG_UA")
    with pytest.raises(ConfigError):
        GeocoderPool(cfg)
    path = tmp_path / "c.yml"
    path.write_text("Nominatim:\n  user_agent: ${EG_UA}\n")
    with pytest.raises(ConfigError):
        GeocoderPool.fromfile(path)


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
        GeocoderPool(config=["Nominatim"])  # type: ignore[arg-type]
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
    locations = [c.location for c in high_street]
    a = FakeGeocoder(locations[:3])
    b = FakeGeocoder(locations[3:])
    pool = GeocoderPool(
        geocoders=[
            Geocoder("A", {"geocode": {"exactly_one": False}}, instance=a),
            Geocoder("B", {"geocode": {"exactly_one": False}}, instance=b),
        ]
    )
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        result = pool.geocode("High Street, Lower Hutt")
    assert isinstance(result, Geocode)
    assert len(result) == 7
    assert result.locations == locations
    assert a.calls == [("geocode", "High Street, Lower Hutt", {})]
    assert some(result.mbc_radius) > 0


def test_geocode_results_carry_provenance(high_street):
    locations = [c.location for c in high_street]
    pool = GeocoderPool(
        geocoders=[
            Geocoder(
                "A", {"geocode": {"exactly_one": False}}, FakeGeocoder(locations[:3])
            ),
            Geocoder(
                "B", {"geocode": {"exactly_one": True}}, FakeGeocoder(locations[3:])
            ),
            Geocoder("C", instance=FakeGeocoder([])),
        ]
    )
    result = pool.geocode("q")
    assert all(isinstance(c, Candidate) for c in result)
    assert [c.provider for c in result] == ["A", "A", "A", "B"]
    assert [c.rank for c in result] == [0, 1, 2, 0]
    assert result.providers == ["A", "B"], "a provider with no answer is absent"
    assert result.by_provider("A").locations == locations[:3]
    assert len(result.first_choices()) == 2


def test_geocode_results_carry_precision():
    """Precision is read by the geopy class name of the instance, not the
    provider name the user chose."""
    street = make_location("High Street", -41.2, 174.9, {"place_rank": 26})
    house = make_location("10 High Street", -41.2, 174.9, {"place_rank": 30})
    FakeNominatim = type("Nominatim", (FakeGeocoder,), {})
    pool = GeocoderPool(
        geocoders=[
            Geocoder(
                "osm",
                {"geocode": {"exactly_one": False}},
                FakeNominatim([street, house]),
            ),
            Geocoder("other", instance=FakeGeocoder([house])),
        ]
    )
    result = pool.geocode("q")
    assert [(c.provider, c.precision) for c in result] == [
        ("osm", Precision.STREET),
        ("osm", Precision.POINT),
        ("other", Precision.UNKNOWN),
    ]
    assert result.at_least(Precision.POINT).providers == ["osm"]


def test_arcgis_is_asked_for_addr_type():
    FakeArcGIS = type("ArcGIS", (FakeGeocoder,), {})
    fake = FakeArcGIS([make_location("a", 0, 0)])
    GeocoderPool(geocoders=[fake]).geocode("q")
    assert fake.calls[-1][2] == PROVIDER_DEFAULTS["ArcGIS"]["geocode_kwargs"]
    assert fake.calls[-1][2] == {"out_fields": ["Addr_type", "Type"]}
    # configuration and per-call arguments win over the defaults
    pool = GeocoderPool(
        geocoders=[Geocoder("ArcGIS", {"geocode": {"out_fields": "*"}}, fake)]
    )
    pool.geocode("q")
    assert fake.calls[-1][2] == {"out_fields": "*"}
    pool.geocode("q", out_fields=["Score"])
    assert fake.calls[-1][2] == {"out_fields": ["Score"]}
    # and reverse geocoding gets no such default
    GeocoderPool(geocoders=[fake]).reverse((0, 0))
    assert fake.calls[-1][2] == {}


def test_geocode_exactly_one_default(high_street):
    pool = GeocoderPool(geocoders=[FakeGeocoder([c.location for c in high_street])])
    result = pool.geocode("q")
    assert len(result) == 1
    assert result[0].provider == "FakeGeocoder"


def test_geocode_per_call_kwargs_override_config(high_street):
    fake = FakeGeocoder([c.location for c in high_street])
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
    good = FakeGeocoder([high_street[0].location])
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
    assert isinstance(result, ReverseGeocode)
    assert len(result) == 0


def test_reverse_merges_results(petone):
    pool = GeocoderPool(
        geocoders=[
            Geocoder(
                "A",
                {"reverse": {"exactly_one": False}},
                instance=FakeGeocoder([c.location for c in petone[:2]]),
            ),
            Geocoder("B", instance=FakeGeocoder([c.location for c in petone[2:]])),
        ]
    )
    result = pool.reverse((-41.2296258, 174.8828724))
    assert isinstance(result, ReverseGeocode)
    assert len(result) == 3
    assert all(isinstance(a, Candidate) for a in result)
    assert [(c.provider, c.rank) for c in result] == [("A", 0), ("A", 1), ("B", 0)]
    assert len(result.dedupe()) <= 3


# --------------------------------------------------------------------------- #
# Live services
# --------------------------------------------------------------------------- #


@pytest.mark.network
def test_live_geocode_default_pool():
    pool = GeocoderPool()
    result = pool.geocode("High Street, Lower Hutt, New Zealand")
    assert isinstance(result, Geocode)
    assert len(result) >= 2
    assert some(result.mbc_radius) >= 0
    assert result.clusters is not None
    assert set(result.providers) <= {"Nominatim", "ArcGIS", "Photon"}
    assert len(result.providers) >= 2
    assert all(c.precision != Precision.UNKNOWN for c in result), (
        "every default provider's precision can be read"
    )
    assert len(result.at_least(Precision.STREET)) >= 1


@pytest.mark.network
def test_live_geocode_from_configfile(configfile):
    pool = GeocoderPool.fromfile(configfile)
    for query in (
        "66 Great North Road, Grey Lynn, Auckland, 1021, New Zealand",
        "Oriental Vay, Wellington, NZ",  # deliberate typo
        "ZJ6AZ2Ixgp1or4O",  # nonsense
    ):
        result = pool.geocode(query)
        assert isinstance(result, Geocode)
        assert result.multipoint is None or result.multipoint.is_valid


@pytest.mark.network
def test_live_reverse_from_configfile(configfile):
    pool = GeocoderPool.fromfile(configfile)
    result = pool.reverse((-41.2296258, 174.8828724))  # 10 Aurora Street, Petone
    assert isinstance(result, ReverseGeocode)
    assert len(result) >= 1
    assert all(c.precision != Precision.UNKNOWN for c in result)
    assert isinstance(result.longest_common_substring(), str)
    assert len(result.dedupe()) <= len(result)
    best = result.extract("Aurora Street, Petone")
    assert best and best[0][1] > 50
