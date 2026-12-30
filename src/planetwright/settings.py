"""Settings: every number the builder uses, in one JSON file that can be changed without touching the code."""
from __future__ import annotations

import copy
import json
import math
from importlib import resources
from pathlib import Path

from .sphere import FOUR_PI


def default_settings() -> dict:
    """The Earth-like settings that come with the package."""
    return json.loads(resources.files("planetwright").joinpath("data/earthlike.json").read_text(encoding="utf-8"))


def load_settings(source=None) -> dict:
    """The Earth-like settings with any changes laid over them.

    `source` is a dictionary or the path of a JSON file holding only what differs, for example
    {"planet": {"ocean_volume_m3": 1.0e18}}. A name the builder does not know is an error, so a typing slip is not ignored.
    """
    settings = default_settings()
    if source is not None:
        if isinstance(source, dict):
            changes = source
        else:
            path = Path(source)
            try:
                changes = json.loads(path.read_text(encoding="utf-8-sig"))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}: {exc.msg} at line {exc.lineno}, column {exc.colno}") from exc
            except UnicodeDecodeError as exc:
                raise ValueError(f"{path}: expected UTF-8 text") from exc
            if not isinstance(changes, dict):
                raise ValueError(f"{path}: expected a JSON object with settings")
        settings = _merged(settings, changes, "")
    _check_settings(settings)
    return settings


# Signed offsets and fitted coefficients have no preferred sign. Zero amplitudes
# turn the corresponding relief off. All other scales and counts must be positive.
_SIGNED = {"reference_depletion", "trench_below_m", "level_below_reference_m", "level_m",
           "slope", "crust_density_slope_kg_m3_per_km", "correction_kg_m3"}
_ZERO_OK = {"amplitude", "amplitude_rad", "ceiling_m", "threshold_m_per_yr", "scale", "rms_m",
            "heat_w_m3", "heat_lower_crust_w_m3", "least_gain_m", "thickness_sd_m", "phi0",
            # Zero leaves the plateaus, the trenches or the extra crust of the arcs out.
            "sea_floor.plateaus.count", "sea_floor.plateaus.height_m", "belts.trench.depth_m", "belts.arc.thickness_m"}
_COUNTS = {"large_count", "small_count", "count", "waves", "placement_tries", "draw_budget",
           "candidates", "lowest_degree", "highest_degree"}


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")


def _check_numbers(group, prefix=""):
    for key, value in group.items():
        name = prefix + key
        if isinstance(value, dict):
            _check_numbers(value, name + ".")
        elif isinstance(value, list):
            if key == "age_classes":
                if not value:
                    raise ValueError(f"{name} needs at least one class")
                for i, item in enumerate(value):
                    if not isinstance(item, dict) or not {"share", "mid_age_myr"} <= item.keys():
                        raise ValueError(f"{name}[{i}] needs share and mid_age_myr")
                    for field in ("share", "mid_age_myr"):
                        _number(item[field], f"{name}[{i}].{field}")
                    _check_numbers(item, f"{name}[{i}].")
                continue
            size = {"table_m": 3, "fit_range_m": 2, "coefficients": 8}.get(key)
            if size and len(value) != size:
                raise ValueError(f"{name} needs exactly {size} numbers")
            for i, item in enumerate(value):
                _number(item, f"{name}[{i}]")
            # Quantiles are signed heights. Regression coefficients are signed too.
            if key == "quantiles_m" and (len(value) < 2 or value != sorted(value)):
                raise ValueError(f"{name} needs at least two heights in increasing order (ties allowed)")
            if key in ("table_m", "fit_range_m") and not 0 < value[0] < value[1]:
                raise ValueError(f"{name} needs positive increasing bounds")
            if key == "table_m" and not 0 < value[2] <= value[1] - value[0]:
                raise ValueError(f"{name}[2] must be positive and fit within the table")
        elif not isinstance(value, str):
            _number(value, name)
            if key in _COUNTS and not float(value).is_integer():
                raise ValueError(f"{name} must be a whole number")
            if key in _SIGNED:
                continue
            if key in _ZERO_OK or name in _ZERO_OK:
                if value < 0:
                    raise ValueError(f"{name} must be nonnegative")
            elif value <= 0:
                raise ValueError(f"{name} must be positive")
            if key in ("share", "part", "phi0") and value > 1:
                raise ValueError(f"{name} cannot exceed 1")
    for low, high in (("lowest", "highest"), ("lowest_degree", "highest_degree")):
        if low in group and group[low] > group[high]:
            raise ValueError(f"{prefix}{high} must be at least {prefix}{low}")


def _check_settings(settings):
    """Reject combinations that no choice of seed can fix, before building the mesh."""
    _check_numbers(settings)
    plates = settings["plates"]
    # The small-plate sampler draws all but the last plate, then gives it the remaining area.
    for key, minimum in (("large_count", 1), ("small_count", 2)):
        count = plates[key]
        if not float(count).is_integer() or count < minimum:
            raise ValueError("plates.%s must be a whole number of at least %d" % (key, minimum))

    large, small, share = plates["large_count"], plates["small_count"], plates["large_share"]
    # The smallest large plate cannot exceed the mean large area. Even that mean must beat the mean small area.
    if not large/(large + small) < share < 1.0:
        raise ValueError("plates.large_share must be below 1 and give each large plate more area on average "
                         "than each small one (check plates.large_count and plates.small_count)")
    mean_small = (1.0 - share)*FOUR_PI/small
    if not 0.0 < plates["smallest_sr"] < mean_small:
        raise ValueError("plates.smallest_sr must be positive and below the mean small plate area "
                         "set by plates.large_share and plates.small_count")

    continents = settings["continents"]
    if not 0.0 < continents["share"] <= continents["carrier_fill_bound"] <= 1.0:
        raise ValueError("need 0 < continents.share <= continents.carrier_fill_bound <= 1")

    belts = settings["belts"]
    for name in ("collision", "andean"):
        if not 0.0 <= belts[name]["ceiling_m"] < belts["saturation_m"]/2.0:
            raise ValueError("belts.%s.ceiling_m must be nonnegative and below half of belts.saturation_m" % name)


def _merged(base, changes, where):
    out = copy.deepcopy(base)
    for key, value in changes.items():
        name = where + key
        if key not in base:
            raise ValueError("unknown setting: %s" % name)
        if isinstance(base[key], dict):
            if not isinstance(value, dict):
                raise ValueError("setting %s must be a group of settings" % name)
            out[key] = _merged(base[key], value, name + ".")
        elif isinstance(base[key], (int, float)):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("setting %s must be a number" % name)
            out[key] = value
        elif type(value) is not type(base[key]):
            raise ValueError("setting %s must be a %s" % (name, type(base[key]).__name__))
        else:
            out[key] = copy.deepcopy(value)
    return out
