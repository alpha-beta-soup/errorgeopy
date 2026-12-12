from __future__ import annotations

import json
import threading
import time
import warnings
from collections.abc import Generator
from typing import Any

import geopy.exc
import pytest
import yaml
from geopy.geocoders import ArcGIS, Nominatim
from geopy.geocoders.base import Geocoder as GeopyGeocoder
from geopy.location import Location as GeopyLocation

import errorgeopy
from errorgeopy import (
    Cache,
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
from errorgeopy.geocoders import DEFAULT_LIMITS, PROVIDER_DEFAULTS

from .conftest import make_location, some

NO_RETRY = {"limits": {"max_retries": 0}}

# --------------------------------------------------------------------------- #
# Fakes
# --------------------------------------------------------------------------- #


class FakeGeocoder(GeopyGeocoder):  # type: ignore[misc]
    """A geopy-shaped geocoder that returns canned results and records calls."""

    def __init__(
        self,
        results: list[GeopyLocation] | None = None,
        error: Exception | None = None,
        fail_times: int | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.results: list[GeopyLocation] = results if results is not None else []
        self.error = error
        self.fail_times = fail_times  # None: always fail when error is set
        self.calls: list[tuple[str, Any, dict[str, Any]]] = []
        self.times: list[float] = []

    def _answer(self, method: str, query: Any, exactly_one: bool, kwargs: Any) -> Any:
        self.calls.append((method, query, kwargs))
        self.times.append(time.monotonic())
        if self.error and (self.fail_times is None or self.fail_times > 0):
            if self.fail_times is not None:
                self.fail_times -= 1
            raise self.error
        if exactly_one:
            return self.results[0] if self.results else None
        return list(self.results)

    def geocode(self, query: Any, *, exactly_one: bool = True, **kwargs: Any) -> Any:
        return self._answer("geocode", query, exactly_one, kwargs)

    def reverse(self, query: Any, *, exactly_one: bool = True, **kwargs: Any) -> Any:
        return self._answer("reverse", query, exactly_one, kwargs)


class NoReverse(GeopyGeocoder):  # type: ignore[misc]
    """Like geopy's DataBC, which has no ``reverse`` method at all."""

    def geocode(self, query: Any, **kwargs: Any) -> None:
        return None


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
    assert g.service == "Nominatim"
    assert g.config == {"user_agent": "test"}
    assert g.geocode_kwargs == {"addressdetails": True, "country_codes": "nz"}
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
    assert g.service == "FakeGeocoder"
    assert g.geocoder is fake
    assert g.geocode_kwargs == {"exactly_one": False}
    with pytest.raises(TypeError):
        Geocoder.from_instance("Nominatim")


def test_geocoder_unknown_service():
    g = Geocoder("NoSuchService")
    assert g.service == "NoSuchService"
    with pytest.raises(geopy.exc.GeocoderNotFound):
        _ = g.geocoder


# --------------------------------------------------------------------------- #
# Cache policies
# --------------------------------------------------------------------------- #


def test_cache_policy_defaults_follow_provider_terms():
    assert Geocoder("Nominatim").cache_policy == {"policy": "full", "max_age": None}
    assert Geocoder("ArcGIS").cache_policy == {"policy": "off", "max_age": None}
    assert Geocoder("GoogleV3", {"api_key": "k"}).cache_policy == {
        "policy": "point",
        "max_age": 30 * 86400,
    }
    assert Geocoder("osm", {"geocoder": "ArcGIS"}).cache_policy["policy"] == "off"
    assert Geocoder("MapBox", {"api_key": "k"}).cache_policy["policy"] == "off"
    assert Geocoder("HereV7", {"apikey": "k"}).cache_policy == {
        "policy": "full",
        "max_age": 30 * 86400,
    }
    for open_data in ("BANFrance", "DataBC"):
        assert Geocoder(open_data).cache_policy == {"policy": "full", "max_age": None}


def test_cache_policy_overrides():
    assert Geocoder("ArcGIS", {"cache": "full"}).cache_policy["policy"] == "full"
    g = Geocoder("GoogleV3", {"api_key": "k", "cache": {"max_age": 60}})
    assert g.cache_policy == {"policy": "point", "max_age": 60}
    g = Geocoder("Nominatim", {"cache": {"policy": "off"}})
    assert g.cache_policy["policy"] == "off"
    assert "cache" not in g.config, "never reaches the geopy constructor"


@pytest.mark.parametrize(
    "setting",
    [
        "sometimes",
        {"policy": "sometimes"},
        {"max_age": -1},
        {"max_age": True},
        {"ttl": 5},
        3,
    ],
)
def test_cache_policy_rejects_bad_settings(setting):
    with pytest.raises(ConfigError, match="cache"):
        Geocoder("Nominatim", {"cache": setting})


def test_cache_policy_off_always_asks_the_provider():
    fake = FakeGeocoder([make_location("a", 0, 0)])
    pool = GeocoderPool(
        geocoders=[Geocoder.from_instance(fake, {**NO_RETRY, "cache": "off"})],
        cache=Cache(),
    )
    pool.geocode("q")
    pool.geocode("q")
    assert len(fake.calls) == 2
    assert len(some(pool.cache)) == 0


def test_cache_policy_point_keeps_coordinates_only():
    fake = FakeGeocoder([make_location("a", -41.2, 174.9, {"place_rank": 30})])
    pool = GeocoderPool(
        geocoders=[Geocoder.from_instance(fake, {**NO_RETRY, "cache": "point"})],
        cache=Cache(),
    )
    first = pool.geocode("q")[0]
    assert first.address == "a"
    second = pool.geocode("q")[0]
    assert len(fake.calls) == 1, "served from the cache"
    assert second.point == first.point
    assert second.address == "" and second.raw == {}
    assert second.precision == Precision.UNKNOWN


def test_cache_policy_max_age_expires_entries(monkeypatch):
    fake = FakeGeocoder([make_location("a", 0, 0)])
    pool = GeocoderPool(
        geocoders=[
            Geocoder.from_instance(fake, {**NO_RETRY, "cache": {"max_age": 100}})
        ],
        cache=Cache(),
    )
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    pool.geocode("q")
    pool.geocode("q")
    assert len(fake.calls) == 1
    monkeypatch.setattr(time, "time", lambda: now + 101)
    pool.geocode("q")
    assert len(fake.calls) == 2, "expired by the provider's max_age"


def test_cache_policy_is_part_of_the_key():
    assert Cache.key("A", {}, "geocode", {}, "q", "full") != Cache.key(
        "A", {}, "geocode", {}, "q", "point"
    )
    assert Cache.key("A", {}, "geocode", {}, "q") == Cache.key(
        "A", {}, "geocode", {}, "q", "full"
    )


# --------------------------------------------------------------------------- #
# Named provider instances
# --------------------------------------------------------------------------- #


def test_named_provider_from_config():
    """A block with a ``geocoder`` field is named by its key; the service
    (and so the defaults and the class built) comes from the field."""
    g = Geocoder(
        "nominatim-local",
        {"geocoder": "Nominatim", "domain": "nominatim.internal", "user_agent": "t"},
    )
    assert g.name == "nominatim-local"
    assert g.service == "Nominatim"
    assert g.config == {"domain": "nominatim.internal", "user_agent": "t"}
    assert g.limits["min_delay_seconds"] == 1.0, "Nominatim default applies"
    assert repr(g) == "Geocoder('nominatim-local', service='Nominatim')"
    instance = g.geocoder
    assert isinstance(instance, Nominatim)
    assert instance.domain == "nominatim.internal"


def test_named_provider_accepts_geopy_service_name():
    g = Geocoder("osm", {"geocoder": "nominatim", "user_agent": "t"})
    assert g.service == "Nominatim"


@pytest.mark.parametrize(
    "config",
    [
        {"geocoder": "NoSuchService"},
        {"geocoder": 3},
    ],
)
def test_named_provider_rejects_bad_geocoder(config):
    with pytest.raises(ConfigError, match="geocoder"):
        Geocoder("x", config)


def test_named_provider_rejects_geocoder_with_instance():
    with pytest.raises(ConfigError, match="instance"):
        Geocoder("x", {"geocoder": "Nominatim"}, instance=FakeGeocoder())


def test_from_instance_with_name():
    FakeNominatim = type("Nominatim", (FakeGeocoder,), {})
    g = Geocoder.from_instance(FakeNominatim(), name="osm-local")
    assert (g.name, g.service) == ("osm-local", "Nominatim")
    assert g.limits["min_delay_seconds"] == 1.0


def test_pool_holds_two_instances_of_one_service():
    """Two providers of the same class under different names coexist, are
    told apart in provenance, and share the service's precision mapping."""
    FakeNominatim = type("Nominatim", (FakeGeocoder,), {})
    public = FakeNominatim([make_location("a", -41.2, 174.9, {"place_rank": 26})])
    local = FakeNominatim([make_location("b", -41.3, 174.8, {"place_rank": 30})])
    pool = GeocoderPool(
        geocoders=[
            Geocoder.from_instance(public, NO_RETRY),
            Geocoder.from_instance(local, NO_RETRY, name="nominatim-local"),
        ]
    )
    assert len(pool) == 2
    result = pool.geocode("q")
    assert result.providers == ["Nominatim", "nominatim-local"]
    assert [c.precision for c in result] == [Precision.STREET, Precision.POINT]
    assert result.by_provider("nominatim-local").addresses == ["b"]
    assert [c.properties["provider"] for c in result] == [
        "Nominatim",
        "nominatim-local",
    ]


def test_pool_named_providers_from_config():
    pool = GeocoderPool(
        {
            "Nominatim": {"user_agent": "t"},
            "nominatim-local": {"geocoder": "Nominatim", "domain": "x.internal"},
        }
    )
    assert [g.name for g in pool.geocoders] == ["Nominatim", "nominatim-local"]
    assert [g.service for g in pool.geocoders] == ["Nominatim", "Nominatim"]


def test_cache_separates_named_instances_of_one_service():
    """Two wrapped instances have identical (empty) configuration, so the
    cache must key on the provider name to keep their answers apart."""
    a = FakeGeocoder([make_location("a", 0, 0)])
    b = FakeGeocoder([make_location("b", 1, 1)])
    pool = GeocoderPool(
        geocoders=[
            Geocoder.from_instance(a, NO_RETRY, name="one"),
            Geocoder.from_instance(b, NO_RETRY, name="two"),
        ],
        cache=Cache(),
    )
    assert pool.geocode("q").addresses == ["a", "b"]
    assert pool.geocode("q").addresses == ["a", "b"], "from the cache"
    assert (len(a.calls), len(b.calls)) == (1, 1)


# --------------------------------------------------------------------------- #
# Limits: rate limiting and retries
# --------------------------------------------------------------------------- #


def test_limits_defaults_and_provider_defaults():
    assert Geocoder("ArcGIS").limits == DEFAULT_LIMITS
    fields = Geocoder("ArcGIS").geocode_kwargs["out_fields"]
    assert fields[:2] == ["Addr_type", "Type"] and "StName" in fields
    nominatim = Geocoder("Nominatim", {"user_agent": "t"})
    assert nominatim.limits == {**DEFAULT_LIMITS, "min_delay_seconds": 1.0}
    assert nominatim.config == {"user_agent": "t"}, "limits are not passed to geopy"
    # configuration overrides provider defaults, which override the defaults
    g = Geocoder("Nominatim", {"user_agent": "t", "limits": {"min_delay_seconds": 0}})
    assert g.limits == {**DEFAULT_LIMITS, "min_delay_seconds": 0}
    g = Geocoder.from_instance(FakeGeocoder(), {"limits": {"max_retries": 5}})
    assert g.limits == {**DEFAULT_LIMITS, "max_retries": 5}
    with pytest.raises(ConfigError, match="unknown limits"):
        Geocoder("ArcGIS", {"limits": {"requests_per_second": 1}})


def test_concurrency_limit():
    assert Geocoder("ArcGIS").concurrency == 1
    g = Geocoder.from_instance(FakeGeocoder(), {"limits": {"concurrency": 4}})
    assert g.concurrency == 4
    assert g.limits["concurrency"] == 4
    # not passed to geopy's RateLimiter, which would reject it
    assert g.limiter is not None
    for bad in (0, -1, 1.5, "2", True, None):
        with pytest.raises(ConfigError, match="concurrency"):
            Geocoder.from_instance(FakeGeocoder(), {"limits": {"concurrency": bad}})


def test_provider_defaults_follow_the_instance_class():
    """Defaults are selected by the geopy class, whatever the provider is
    called."""
    FakeNominatim = type("Nominatim", (FakeGeocoder,), {})
    g = Geocoder("osm", instance=FakeNominatim())
    assert g.service == "Nominatim"
    assert g.limits["min_delay_seconds"] == 1.0


def test_rate_limit_spaces_calls():
    fake = FakeGeocoder([make_location("a", 0, 0)])
    g = Geocoder.from_instance(fake, {"limits": {"min_delay_seconds": 0.05}})
    for _ in range(3):
        g.call("geocode", "q")
    gaps = [b - a for a, b in zip(fake.times, fake.times[1:], strict=False)]
    assert all(gap >= 0.045 for gap in gaps), gaps
    assert g.limiter is g.limiter, "one limiter per geocoder"


def test_rate_limit_is_shared_by_geocode_and_reverse():
    fake = FakeGeocoder([make_location("a", 0, 0)])
    g = Geocoder.from_instance(fake, {"limits": {"min_delay_seconds": 0.05}})
    g.call("geocode", "q")
    g.call("reverse", (0, 0))
    assert fake.times[1] - fake.times[0] >= 0.045


def test_retries_on_service_errors():
    fake = FakeGeocoder(
        [make_location("a", 0, 0)],
        error=geopy.exc.GeocoderTimedOut("slow"),
        fail_times=2,
    )
    g = Geocoder.from_instance(
        fake, {"limits": {"max_retries": 2, "error_wait_seconds": 0}}
    )
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert g.call("geocode", "q") == fake.results
    assert len(fake.calls) == 3, "two failures, then success"


def test_retries_exhausted_then_skipped_or_raised():
    fake = FakeGeocoder(error=geopy.exc.GeocoderTimedOut("slow"))
    g = Geocoder.from_instance(
        fake, {"limits": {"max_retries": 1, "error_wait_seconds": 0}}
    )
    with pytest.warns(UserWarning, match="FakeGeocoder.geocode failed"):
        assert g.call("geocode", "q") is None
    assert len(fake.calls) == 2
    with pytest.raises(geopy.exc.GeocoderTimedOut):
        g.call("geocode", "q", skip_errors=False)


def test_programming_errors_are_not_retried():
    fake = FakeGeocoder(error=ValueError("bug"))
    with pytest.raises(ValueError):
        Geocoder.from_instance(fake).call("geocode", "q")
    assert len(fake.calls) == 1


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
    assert g.geocode_kwargs == {"addressdetails": True, "language": "en"}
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
# Geocoder.call
# --------------------------------------------------------------------------- #


def call(
    geocoder: GeopyGeocoder, *args: Any, **kwargs: Any
) -> list[GeopyLocation] | None:
    return Geocoder.from_instance(geocoder, NO_RETRY).call(*args, **kwargs)


def test_call_flattens_results():
    loc = make_location("a", 0, 0)
    assert call(FakeGeocoder([loc]), "geocode", "q") == [loc]
    assert call(FakeGeocoder([loc]), "geocode", "q", {"exactly_one": False}) == [loc]
    assert call(FakeGeocoder([]), "geocode", "q") == []
    assert call(ForwardOnly(), "reverse", "q") == []
    assert call(NoReverse(), "reverse", "q") == [], "no reverse method at all"
    assert call(NoReverse(), "geocode", "q") == []
    with pytest.raises(AttributeError):
        call(FakeGeocoder(), "nonsense", "q")


def test_call_skips_service_errors_with_warning():
    g = FakeGeocoder(error=geopy.exc.GeocoderTimedOut("slow"))
    with pytest.warns(UserWarning, match="FakeGeocoder.geocode failed"):
        assert call(g, "geocode", "q") is None
    with pytest.raises(geopy.exc.GeocoderTimedOut):
        call(g, "geocode", "q", skip_errors=False)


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
    assert not {"BANFrance", "DataBC"} & set(names), "regional, so not defaults"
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
    assert fake.calls[-1][2] == PROVIDER_DEFAULTS["ArcGIS"]["geocode"]
    assert {"Addr_type", "StName", "Postal"} <= set(fake.calls[-1][2]["out_fields"])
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
        geocoders=[Geocoder("good", instance=good), Geocoder("bad", NO_RETRY, bad)]
    )
    with pytest.warns(UserWarning, match="FakeGeocoder.geocode failed"):
        result = pool.geocode("q")
    assert len(result) == 1


def test_geocode_raises_when_skip_errors_false(high_street):
    bad = FakeGeocoder(error=geopy.exc.GeocoderQuotaExceeded("quota"))
    pool = GeocoderPool(
        geocoders=[Geocoder.from_instance(bad, NO_RETRY)], skip_errors=False
    )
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
    assert result.query == (-41.2296258, 174.8828724)


def test_results_carry_their_query(high_street):
    pool = GeocoderPool(geocoders=[FakeGeocoder([high_street[0].location])])
    result = pool.geocode("High Street")
    assert result.query == "High Street"
    assert result.first_choices().query == "High Street"
    assert result.clusters()[0].members.query == "High Street"
    assert result.features()[0]["properties"]["query"] == "High Street"
    assert result.clusters().features()[0]["properties"]["query"] == "High Street"
    assert "query='High Street'" in repr(result)


def _silent_pool(high_street: list[Candidate], **pool_kwargs: Any) -> GeocoderPool:
    """Answers, no match, failure and a method not implemented, in that
    order."""
    return GeocoderPool(
        geocoders=[
            Geocoder("good", instance=FakeGeocoder([high_street[0].location])),
            Geocoder("empty", instance=FakeGeocoder([])),
            Geocoder(
                "bad",
                NO_RETRY,
                FakeGeocoder(error=geopy.exc.GeocoderUnavailable("down")),
            ),
            Geocoder("forward", instance=ForwardOnly()),
        ],
        **pool_kwargs,
    )


def test_results_record_how_each_provider_responded(high_street):
    pool = _silent_pool(high_street)
    with pytest.warns(UserWarning, match="failed and was skipped"):
        result = pool.geocode("q")
    assert result.providers == ["good", "forward"]
    assert result.asked == ["good", "empty", "bad", "forward"]
    assert result.answered == ["good", "forward"]
    assert result.no_match == ["empty"]
    assert result.failed == ["bad"]
    assert result.response_rate == 0.5
    assert result.by_provider("good").response_rate == 0.5, (
        "the query's, not the view's"
    )

    with pytest.warns(UserWarning, match="failed and was skipped"):
        reverse = pool.reverse((-41.2, 174.9))
    assert isinstance(reverse, ReverseGeocode)
    assert reverse.asked == ["good", "empty", "bad", "forward"]
    assert reverse.no_match == ["empty", "forward"], "reverse not implemented"
    assert reverse.failed == ["bad"]
    assert reverse.response_rate == 0.25


def test_many_record_how_each_provider_responded(high_street):
    pool = _silent_pool(high_street)
    with pytest.warns(UserWarning, match="failed and was skipped"):
        results = list(pool.geocode_many(["a", "b", "a"]))
    for result in results:
        assert result.asked == ["good", "empty", "bad", "forward"]
        assert result.no_match == ["empty"] and result.failed == ["bad"]
        assert result.first_choices().failed == ["bad"]
    with pytest.warns(UserWarning, match="failed and was skipped"):
        (reverse,) = pool.reverse_many([(-41.2, 174.9)])
    assert reverse.no_match == ["empty", "forward"] and reverse.failed == ["bad"]
    empty = GeocoderPool(geocoders=[])
    assert empty.geocode("q").asked == []
    assert empty.geocode("q").response_rate is None
    assert [r.asked for r in empty.geocode_many(["a"])] == [[]]


def test_cached_no_match_is_no_match_and_failures_stay_failures(high_street):
    pool = _silent_pool(high_street, cache=Cache())
    for _ in range(2):
        with pytest.warns(UserWarning, match="failed and was skipped"):
            result = pool.geocode("q")
        assert result.no_match == ["empty"]
        assert result.failed == ["bad"]
        assert result.answered == ["good", "forward"]
    empty = pool.geocoders[1].geocoder
    assert isinstance(empty, FakeGeocoder) and len(empty.calls) == 1, "from cache"


# --------------------------------------------------------------------------- #
# Cache
# --------------------------------------------------------------------------- #


def test_pool_cache_argument(tmp_path):
    assert GeocoderPool(geocoders=[FakeGeocoder()]).cache is None
    cache = Cache()
    assert GeocoderPool(geocoders=[FakeGeocoder()], cache=cache).cache is cache
    path = tmp_path / "geocodes.sqlite"
    pool = GeocoderPool(geocoders=[FakeGeocoder()], cache=path)
    assert some(pool.cache).path == str(path)
    assert path.exists()


def test_cache_avoids_repeat_requests(high_street):
    fake = FakeGeocoder([c.location for c in high_street])
    pool = GeocoderPool(geocoders=[fake], cache=Cache())
    first = pool.geocode("q", exactly_one=False)
    second = pool.geocode("q", exactly_one=False)
    assert len(fake.calls) == 1
    assert second == first
    assert second.candidates == first.candidates
    assert second[0].precision == first[0].precision
    assert second[0].raw == first[0].raw
    # different arguments are a different request
    pool.geocode("q", exactly_one=True)
    assert len(fake.calls) == 2
    pool.geocode("other")
    assert len(fake.calls) == 3
    pool.reverse("q")
    assert len(fake.calls) == 4
    assert len(some(pool.cache)) == 4


def test_cache_stores_no_match_but_not_failures():
    empty = FakeGeocoder([])
    pool = GeocoderPool(geocoders=[empty], cache=Cache())
    pool.geocode("q")
    pool.geocode("q")
    assert len(empty.calls) == 1, "no match is cached"
    bad = FakeGeocoder(error=geopy.exc.GeocoderUnavailable("down"))
    pool = GeocoderPool(
        geocoders=[Geocoder.from_instance(bad, NO_RETRY)], cache=Cache()
    )
    with pytest.warns(UserWarning):
        pool.geocode("q")
    with pytest.warns(UserWarning):
        pool.geocode("q")
    assert len(bad.calls) == 2, "a failure is not cached"


def test_cache_is_keyed_by_provider_and_config(high_street):
    loc = [high_street[0].location]
    cache = Cache()
    a = FakeGeocoder(loc)
    GeocoderPool(geocoders=[Geocoder("A", {"domain": "one"}, a)], cache=cache).geocode(
        "q"
    )
    b = FakeGeocoder(loc)
    GeocoderPool(geocoders=[Geocoder("A", {"domain": "two"}, b)], cache=cache).geocode(
        "q"
    )
    assert len(a.calls) == len(b.calls) == 1, "different configuration, different key"
    c = FakeGeocoder(loc)
    GeocoderPool(geocoders=[Geocoder("A", {"domain": "one"}, c)], cache=cache).geocode(
        "q"
    )
    assert c.calls == [], "same configuration, cache hit"


def test_cache_hits_skip_the_rate_limit(high_street):
    fake = FakeGeocoder([high_street[0].location])
    g = Geocoder.from_instance(fake, {"limits": {"min_delay_seconds": 0.2}})
    pool = GeocoderPool(geocoders=[g], cache=Cache())
    pool.geocode("q")
    start = time.monotonic()
    pool.geocode("q")
    assert time.monotonic() - start < 0.1


# --------------------------------------------------------------------------- #
# Bulk geocoding
# --------------------------------------------------------------------------- #


def test_geocode_many_in_order_with_queries(high_street):
    locations = [c.location for c in high_street]
    a = FakeGeocoder(locations[:1])
    b = FakeGeocoder(locations[1:2])
    pool = GeocoderPool(
        geocoders=[Geocoder("A", instance=a), Geocoder("B", instance=b)]
    )
    queries = [f"query {i}" for i in range(10)]
    lazy = pool.geocode_many(queries)
    assert not isinstance(lazy, list), "lazy"
    results = list(lazy)
    assert [r.query for r in results] == queries
    assert all(isinstance(r, Geocode) for r in results)
    assert all(r.providers == ["A", "B"] for r in results)
    assert [q for _, q, _ in a.calls] == queries, (
        "each provider sees every query, in order"
    )
    assert [q for _, q, _ in b.calls] == queries


def test_geocode_many_dedupes_queries(high_street):
    fake = FakeGeocoder([high_street[0].location])
    pool = GeocoderPool(geocoders=[fake])
    results = list(pool.geocode_many(["a", "b", "a", "a", "c", "b"]))
    assert [r.query for r in results] == ["a", "b", "a", "a", "c", "b"]
    assert [q for _, q, _ in fake.calls] == ["a", "b", "c"]
    assert results[0] is results[2] is results[3]


def test_geocode_many_edge_cases(high_street):
    fake = FakeGeocoder([high_street[0].location])
    assert list(GeocoderPool(geocoders=[fake]).geocode_many([])) == []
    empty_pool = GeocoderPool(geocoders=[])
    results = list(empty_pool.geocode_many(["a", "b"]))
    assert [(r.query, len(r)) for r in results] == [("a", 0), ("b", 0)]
    # a generator input, and per-call keyword arguments
    results = list(
        GeocoderPool(geocoders=[fake]).geocode_many((q for q in "xy"), language="mi")
    )
    assert len(results) == 2
    assert fake.calls[-1][2] == {"language": "mi"}


def test_reverse_many(petone):
    fake = FakeGeocoder([c.location for c in petone])
    pool = GeocoderPool(geocoders=[fake])
    points = [(-41.23, 174.88), (-41.22, 174.87)]
    results = list(pool.reverse_many(points, exactly_one=False))
    assert all(isinstance(r, ReverseGeocode) for r in results)
    assert [r.query for r in results] == points
    assert all(len(r) == 4 for r in results)
    assert [m for m, _, _ in fake.calls] == ["reverse", "reverse"]


def test_geocode_many_runs_providers_in_parallel(high_street):
    loc = [high_street[0].location]
    slow = {"limits": {"min_delay_seconds": 0.05}}
    pool = GeocoderPool(
        geocoders=[
            Geocoder("A", slow, FakeGeocoder(loc)),
            Geocoder("B", slow, FakeGeocoder(loc)),
            Geocoder("C", slow, FakeGeocoder(loc)),
        ]
    )
    start = time.monotonic()
    results = list(pool.geocode_many([f"q{i}" for i in range(6)]))
    elapsed = time.monotonic() - start
    assert len(results) == 6
    # six queries at 50 ms each is 300 ms per provider; in series it would be
    # 900 ms
    assert 0.2 < elapsed < 0.7, elapsed


class SlowGeocoder(FakeGeocoder):
    """A FakeGeocoder whose answers take ``delay`` seconds, recording the
    most requests ever in flight at once."""

    def __init__(self, results: list[GeopyLocation], delay: float) -> None:
        super().__init__(results)
        self.delay = delay
        self.in_flight = 0
        self.most_in_flight = 0
        self._lock = threading.Lock()

    def _answer(self, method: str, query: Any, exactly_one: bool, kwargs: Any) -> Any:
        with self._lock:
            self.in_flight += 1
            self.most_in_flight = max(self.most_in_flight, self.in_flight)
        try:
            time.sleep(self.delay)
            return super()._answer(method, query, exactly_one, kwargs)
        finally:
            with self._lock:
                self.in_flight -= 1


def test_geocode_many_concurrency(high_street):
    queries = [f"q{i}" for i in range(12)]
    loc = [high_street[0].location]
    serial = SlowGeocoder(loc, 0.03)
    parallel = SlowGeocoder(loc, 0.03)
    pool = GeocoderPool(
        geocoders=[
            Geocoder("serial", instance=serial),
            Geocoder("parallel", {"limits": {"concurrency": 4}}, parallel),
        ]
    )
    results = list(pool.geocode_many(queries))
    assert [r.query for r in results] == queries, "still in query order"
    assert all(r.providers == ["serial", "parallel"] for r in results)
    assert serial.most_in_flight == 1
    assert parallel.most_in_flight == 4
    assert sorted(q for _, q, _ in parallel.calls) == sorted(queries), "each once"


def test_geocode_many_concurrency_is_faster(high_street):
    queries = [f"q{i}" for i in range(12)]
    slow = SlowGeocoder([high_street[0].location], 0.05)
    pool = GeocoderPool(geocoders=[Geocoder("A", {"limits": {"concurrency": 4}}, slow)])
    start = time.monotonic()
    assert len(list(pool.geocode_many(queries))) == 12
    elapsed = time.monotonic() - start
    # 12 queries at 50 ms is 600 ms one at a time; four at once, 150 ms
    assert elapsed < 0.4, elapsed


def test_concurrency_keeps_the_rate_limit(high_street):
    slow = SlowGeocoder([high_street[0].location], 0.1)
    limits = {"limits": {"concurrency": 4, "min_delay_seconds": 0.04}}
    pool = GeocoderPool(geocoders=[Geocoder("A", limits, slow)])
    list(pool.geocode_many([f"q{i}" for i in range(8)]))
    starts = sorted(slow.times)
    gaps = [b - a for a, b in zip(starts, starts[1:], strict=False)]
    # Timed inside the geocoder, after the limiter, so a thread switch can
    # shorten one gap a little; without the limiter they would all be ~0.
    assert min(gaps) >= 0.02, gaps
    assert starts[-1] - starts[0] >= 0.9 * 7 * 0.04, gaps
    assert slow.most_in_flight > 1, "responses still overlap"


def test_concurrency_with_few_queries(high_street):
    fake = FakeGeocoder([high_street[0].location])
    pool = GeocoderPool(geocoders=[Geocoder("A", {"limits": {"concurrency": 8}}, fake)])
    before = threading.active_count()
    assert [r.query for r in pool.geocode_many(["a", "b", "a"])] == ["a", "b", "a"]
    assert sorted(q for _, q, _ in fake.calls) == ["a", "b"]
    time.sleep(0.05)
    assert threading.active_count() <= before


def test_geocode_many_uses_the_cache(high_street):
    fake = FakeGeocoder([high_street[0].location])
    pool = GeocoderPool(geocoders=[fake], cache=Cache())
    list(pool.geocode_many(["a", "b"]))
    list(pool.geocode_many(["b", "c", "a"]))
    assert [q for _, q, _ in fake.calls] == ["a", "b", "c"]


def test_geocode_many_propagates_errors_and_stops_workers(high_street):
    bad = FakeGeocoder(error=geopy.exc.GeocoderQuotaExceeded("quota"))
    good = FakeGeocoder([high_street[0].location])
    pool = GeocoderPool(
        geocoders=[Geocoder("bad", NO_RETRY, bad), Geocoder("good", instance=good)],
        skip_errors=False,
    )
    before = threading.active_count()
    with pytest.raises(geopy.exc.GeocoderQuotaExceeded):
        list(pool.geocode_many([f"q{i}" for i in range(50)]))
    time.sleep(0.05)
    assert threading.active_count() <= before + 1, "workers have stopped"
    # with skip_errors, a failing provider simply contributes nothing
    pool = GeocoderPool(
        geocoders=[Geocoder("bad", NO_RETRY, bad), Geocoder("good", instance=good)]
    )
    with pytest.warns(UserWarning):
        results = list(pool.geocode_many(["a", "b"]))
    assert [r.providers for r in results] == [["good"], ["good"]]


def test_geocode_many_can_be_abandoned(high_street):
    fake = FakeGeocoder([high_street[0].location])
    pool = GeocoderPool(
        geocoders=[Geocoder("A", {"limits": {"min_delay_seconds": 0.01}}, fake)]
    )
    results = pool.geocode_many([f"q{i}" for i in range(1000)])
    first = next(results)
    assert first.query == "q0"
    assert isinstance(results, Generator)
    results.close()
    time.sleep(0.05)
    calls = len(fake.calls)
    time.sleep(0.05)
    assert len(fake.calls) == calls, "no more requests after the generator is closed"


# --------------------------------------------------------------------------- #
# Live services
# --------------------------------------------------------------------------- #


@pytest.mark.network
def test_live_regional_open_data_geocoders():
    pool = GeocoderPool({"BANFrance": {}, "DataBC": {}})
    france = pool.geocode("Place de la Concorde, Paris")
    assert "BANFrance" in france.providers
    best = france.by_provider("BANFrance")[0]
    assert best.precision is Precision.STREET
    assert best.components["region_code"] in ("FR-IDF", None)
    bc = pool.geocode("1175 Douglas St, Victoria, BC")
    assert "DataBC" in bc.providers
    assert bc.by_provider("DataBC")[0].precision is Precision.POINT
    assert pool.reverse((48.8656, 2.3212)).providers == ["BANFrance"]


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
def test_live_geocode_many(configfile):
    pool = GeocoderPool.fromfile(configfile)
    queries = [
        "Lower Hutt, New Zealand",
        "Petone, New Zealand",
        "Lower Hutt, New Zealand",
    ]
    results = list(pool.geocode_many(queries))
    assert [r.query for r in results] == queries
    assert results[0] is results[2]
    assert all(len(r) >= 1 for r in results)


@pytest.mark.network
def test_live_reverse_from_configfile(configfile):
    pool = GeocoderPool.fromfile(configfile)
    result = pool.reverse((-41.2296258, 174.8828724))  # 2A Tory Street, Petone
    assert isinstance(result, ReverseGeocode)
    assert len(result) >= 1
    assert all(c.precision != Precision.UNKNOWN for c in result)
    assert isinstance(result.common_tokens(), list)
    assert len(result.dedupe()) <= len(result)
    best = result.extract("Tory Street, Petone")
    assert best and best[0][1] > 50


def test_a_provider_without_reverse_is_no_match(petone):
    """geopy's DataBC has no reverse method: in a pool, it is listed as no
    match, not failed, and the pool's other answers stand."""
    pool = GeocoderPool(
        geocoders=[
            Geocoder("Has", {}, FakeGeocoder([petone[0].location])),
            Geocoder("Lacks", {}, NoReverse()),
        ]
    )
    result = pool.reverse((-41.2296258, 174.8828724))
    assert result.asked == ["Has", "Lacks"]
    assert result.no_match == ["Lacks"] and result.failed == []
    assert result.response_rate == 0.5 and len(result) == 1


def test_pool_closes_only_the_cache_it_opened(tmp_path: Any) -> None:
    import sqlite3

    from errorgeopy import Cache

    with GeocoderPool(geocoders=[], cache=str(tmp_path / "own.sqlite")) as pool:
        assert pool.cache is not None
        own = pool.cache
    with pytest.raises(sqlite3.ProgrammingError):
        len(own)  # closed with the pool
    given = Cache(str(tmp_path / "given.sqlite"))
    with GeocoderPool(geocoders=[], cache=given):
        pass
    assert len(given) == 0, "a cache passed in stays open"
    given.close()
