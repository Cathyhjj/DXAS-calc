"""Optional geometrical checks for an already validated DXAS setup.

The ray trace uses a circular meridional section, a point source, and ideal
lattice planes. It never replaces the first-order sampling or XOP response.
See docs/PLANNING.md for conventions and limitations.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import math
from typing import NamedTuple

from .calculator import InvalidConfigurationError, calculate
from .models import CalculationIssue, CalculationResult, DXASConfig

_FIELDS = {
    "active_width_mm", "detector_pixels", "crystal_length_mm", "q_min_m", "q_max_m",
    "target_ev_per_pixel", "window_min_ev", "window_max_ev", "sample_distance_m",
    "pixel_direction",
}
_HALF_STEPS = 100


def _validate(options: dict, pitch_mm: float) -> dict:
    """Keep planning-only constraints separate from the optical configuration."""
    errors = []
    values = {}

    def error(field, message):
        errors.append(CalculationIssue("error", "invalid_planning_option", message, field))

    if not isinstance(options, dict):
        error("options", "Planning options must be an object.")
        raise InvalidConfigurationError(errors)

    for field, raw in options.items():
        if field not in _FIELDS:
            error(str(field), "Unknown planning option.")
            continue
        if raw is None:
            continue
        try:
            if isinstance(raw, bool):
                raise ValueError
            value = float(raw)
        except (ValueError, OverflowError, TypeError):
            value = math.nan
        if field == "pixel_direction":
            if value not in (-1, 1):
                error(field, "Pixel direction must be +1 or −1.")
                continue
        elif not math.isfinite(value) or value < 0 or (value == 0 and field != "q_min_m"):
            error(field, "Enter a finite, nonnegative travel limit." if field == "q_min_m"
                  else "Enter a finite value greater than zero.")
            continue
        elif field == "detector_pixels" and not value.is_integer():
            error(field, "Enter a whole number of active pixels.")
            continue
        values[field] = value

    if "detector_pixels" in values:
        if "active_width_mm" in values:
            error("detector_pixels", "Specify either an active width or a pixel count.")
        width = values["detector_pixels"] * pitch_mm
        if not math.isfinite(width) or width <= 0:
            error("detector_pixels", "The detector width is outside the numerical range.")
        values["active_width_mm"] = width

    if values.get("q_min_m", 0) > values.get("q_max_m", math.inf):
        error("q_max_m", "Maximum q must be at least the minimum q.")
    if ("window_min_ev" in values) != ("window_max_ev" in values):
        error("window_max_ev" if "window_min_ev" in values else "window_min_ev",
              "Enter both energy window limits.")
    elif "window_min_ev" in values and values["window_max_ev"] <= values["window_min_ev"]:
        error("window_max_ev", "Upper energy must exceed lower energy.")

    if errors:
        raise InvalidConfigurationError(errors)
    return values


def _finite(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError("Ray outside numerical range.")
    return value


class _Ray(NamedTuple):
    angle: float
    arc_mm: float
    energy_ev: float
    along_m: float
    across_m: float
    slope: float

    def hit_mm(self, distance_m: float) -> float:
        if distance_m <= self.along_m:
            raise ValueError("Plane intersects or lies behind the crystal.")
        return _finite(1000 * (self.across_m + (distance_m - self.along_m) * self.slope))


@dataclass(frozen=True)
class _Crystal:
    p: float
    curvature: float
    rotation: float
    planes: float
    energy_ev: float

    @classmethod
    def from_setup(cls, config, result):
        sign = 1 if config.geometry.strip().lower() == "bragg" else -1
        side = sign if config.condition.strip().lower() == "upper" else -sign
        return cls(config.source_distance_m, sign / config.bending_radius_m,
                   math.radians(result.crystal_rotation_deg),
                   side * math.radians(result.bragg_angle_deg), config.energy_kev * 1000)

    def trace(self, angle: float) -> _Ray:
        """Intersect the ray with the local circular arc through its centre.

        For surface rotation phi at the hit and g = rotation - angle,
        cos(g) - cos(g + phi) = curvature * p * sin(angle). Rationalizing
        the quadratic root for tan(phi/2) avoids losing the displacement
        in the nearly flat limit. Use only the branch through phi(0) = 0.
        """
        g = self.rotation - angle
        offset = self.p * math.sin(angle)
        h = self.curvature * offset
        discriminant = math.sin(g) ** 2 + h * (2 * math.cos(g) - h)
        if discriminant <= 0:
            raise ValueError("Incoming ray misses or grazes the crystal.")
        denominator = math.sin(g) + math.copysign(math.sqrt(discriminant),
                                                  math.sin(self.rotation))
        if abs(denominator) <= 1e-14:
            raise ValueError("No continuous local intersection.")
        half_chord = offset / denominator
        z = self.curvature * half_chord
        phi = 2 * math.atan(z)
        tangent = 2 * half_chord / (1 + z * z)
        normal = tangent * z
        arc = phi / self.curvature if abs(z) > 1e-8 else 2 * half_chord
        path = self.p * math.cos(angle) + tangent * math.cos(g) - normal * math.sin(g)
        if path <= 0 or abs(phi) >= math.pi / 2:
            raise ValueError("Crystal intersection outside the forward local arc.")

        glancing = self.planes + phi - angle
        exit_cut = 2 * self.planes - self.rotation
        if (math.sin(glancing) * math.sin(self.planes) <= 0
                or math.sin(exit_cut + phi - angle) * math.sin(exit_cut) <= 0
                or math.sin(g + phi) * math.sin(self.rotation) <= 0):
            raise ValueError("Ray leaves the selected diffraction branch.")
        energy = self.energy_ev * (math.sin(self.planes) / math.sin(glancing))
        direction = 2 * phi - angle
        if abs(direction) >= math.pi / 2:
            raise ValueError("Outgoing ray points away from detector.")
        # Rotate into the central outgoing frame. Its positive transverse
        # axis is the central outgoing ray rotated 90 degrees CCW.
        co, si = math.cos(exit_cut), math.sin(exit_cut)
        along = tangent * co + normal * si
        across = -tangent * si + normal * co
        return _Ray(angle, _finite(arc * 1000), _finite(energy), along, across,
                    math.tan(direction))


def _ordered(values: list[float]) -> bool:
    if values[0] == values[-1]:
        return False
    if values[0] > values[-1]:
        return all(a > b for a, b in zip(values, values[1:]))
    return all(a < b for a, b in zip(values, values[1:]))


def _clip(crystal, rays, q, options):
    """Refine both aperture boundaries on a monotone fan, retaining the centre."""
    half_length = options.get("crystal_length_mm", math.inf) / 2
    half_width = options.get("active_width_mm", math.inf) / 2

    def inside(ray):
        return abs(ray.arc_mm) <= half_length and (
            math.isinf(half_width) or abs(ray.hit_mm(q)) <= half_width
        )

    def end(ray):
        if inside(ray):
            return ray.angle
        low, high = 0.0, ray.angle
        for _ in range(48):
            mid = (low + high) / 2
            if inside(crystal.trace(mid)):
                low = mid
            else:
                high = mid
        return low

    lo, hi = end(rays[0]), end(rays[-1])
    if lo == rays[0].angle and hi == rays[-1].angle:
        return rays
    if lo == 0 or hi == 0:
        raise ValueError("Aperture boundary is too small to resolve.")
    return [crystal.trace((hi if i > 0 else -lo) * i / _HALF_STEPS)
            for i in range(-_HALF_STEPS, _HALF_STEPS + 1)]


def _plane(crystal, rays, q, options, pitch, *, mapping):
    hits = [ray.hit_mm(q) for ray in rays]
    width = _finite(2 * max(map(abs, hits)))
    length = _finite(2 * max(abs(ray.arc_mm) for ray in rays))
    valid_order = (_ordered(hits) and _ordered([r.energy_ev for r in rays])
                   and _ordered([r.arc_mm for r in rays]))
    info = {
        "trace_valid": True, "monotonic": valid_order,
        "required_width_mm": width, "required_length_mm": length,
        "detector_fits": width <= options["active_width_mm"] if "active_width_mm" in options else None,
        "crystal_fits": length <= options["crystal_length_mm"] if "crystal_length_mm" in options else None,
    }
    if not valid_order:
        # A folded footprint can leave disjoint energy intervals after clipping.
        return info
    captured = _clip(crystal, rays, q, options)
    x = [r.hit_mm(q) for r in captured]
    energies = [r.energy_ev for r in captured]
    if not _ordered(x) or not _ordered(energies):
        info["monotonic"] = False
        return info
    low, high = min(energies), max(energies)
    pixels = _finite(abs(x[-1] - x[0]) / pitch)
    info.update(captured_min_ev=low, captured_max_ev=high, captured_pixels=pixels)
    if "window_min_ev" in options:
        info["window_covered"] = low <= options["window_min_ev"] and high >= options["window_max_ev"]

    if mapping and pixels >= 1:
        sign = options.get("pixel_direction", 1)
        points = [{"position_mm": pos, "pixel": _finite(sign * pos / pitch), "energy_ev": e}
                  for pos, e in zip(x, energies)]
        info["mapping"] = sorted(points, key=lambda point: point["pixel"])
        info["nonlinearity_ev"] = max(
            abs((e - energies[0]) - (pos - x[0]) / (x[-1] - x[0]) * (energies[-1] - energies[0]))
            for pos, e in zip(x, energies)
        )
    return info


def _assess(config, result, options, crystal, rays, *, mapping):
    q = config.detector_distance_m
    f = result.geometric_focus_m
    pitch = config.pixel_size_um / 1000
    pixels = result.detector_beam_width_mm / pitch
    info = {
        "q_m": q, "beam_width_mm": result.detector_beam_width_mm,
        "before_focus": q < f if f > 0 else None,
        "pixels_across_beam": pixels if math.isfinite(pixels) else None,
        "near_focus": pixels < 1,
        "trace_valid": False, "monotonic": None, "mapping": [], "nonlinearity_ev": None,
        "required_width_mm": None, "required_length_mm": None,
        "detector_fits": None, "crystal_fits": None, "window_covered": None,
        "sample_before_detector": q > options["sample_distance_m"] if "sample_distance_m" in options else None,
        "sample_width_mm": None,
        "travel_fits": (options.get("q_min_m", 0) <= q <= options.get("q_max_m", math.inf)
                        if "q_min_m" in options or "q_max_m" in options else None),
        "captured_min_ev": None, "captured_max_ev": None, "captured_pixels": None,
    }
    if rays:
        try:
            info.update(_plane(crystal, rays, q, options, pitch,
                               mapping=mapping and not info["near_focus"]))
        except (ArithmeticError, ValueError):
            pass  # Retain only first-order geometry if the detector plane is invalid.
        if info["sample_before_detector"]:
            # The detector is downstream. Its aperture does not limit the
            # sample illumination, but the usable crystal length still does.
            try:
                aperture = {"crystal_length_mm": options.get("crystal_length_mm", math.inf)}
                illuminating = _clip(crystal, rays, q, aperture)
                hits = [r.hit_mm(options["sample_distance_m"]) for r in illuminating]
                info["sample_width_mm"] = _finite(max(hits) - min(hits))
            except (ArithmeticError, ValueError):
                pass  # Invalid sample plane, leave width unavailable.
    return info


def _solutions(config, result, target):
    """Solve the *nominal* sampling equation and verify each positive root."""
    f = result.geometric_focus_m
    if not math.isfinite(f) or f == 0 or not math.isfinite(target) or target <= 0:
        return
    magnification = abs((f - config.detector_distance_m) / f)
    if not math.isfinite(magnification) or magnification == 0:
        return
    width0 = result.detector_beam_width_mm / magnification
    if width0 <= 0 or not math.isfinite(width0) or result.bent_energy_span_ev == 0:
        return
    ratio = result.bent_energy_span_ev / target * (config.pixel_size_um / 1000) / width0
    if not math.isfinite(ratio) or ratio <= 0:
        return
    for q in sorted({f * (1 - ratio), f * (1 + ratio)}):
        if not math.isfinite(q) or q <= 0:
            continue
        candidate = replace(config, detector_distance_m=q)
        try:
            verified = calculate(candidate)
        except (InvalidConfigurationError, ArithmeticError):
            continue
        if math.isclose(verified.detector_sampling_ev_per_pixel, target, rel_tol=1e-9):
            yield candidate, verified


def _suggest_sampling(config, result, opts, crystal, rays, candidates):
    """Try up to four coarser intervals inside the entered travel and sensor limits."""
    if not rays or not candidates or not all(
        c["detector_fits"] is False or c["travel_fits"] is False for c in candidates
    ):
        return None

    # Sampling is inversely proportional to |q - f|. A coarser interval
    # requires a smaller distance to the focus on either branch.
    target = opts["target_ev_per_pixel"]
    f = result.geometric_focus_m
    distance = abs(candidates[0]["q_m"] - f)
    lower = max(0, opts.get("q_min_m", 0), opts.get("sample_distance_m", 0), f - distance)
    upper = min(opts.get("q_max_m", math.inf), f + distance)

    # Each hit depends linearly on q. Intersect the permitted interval
    # from every ray with the travel range before testing any new roots.
    for ray in rays:
        lower = max(lower, ray.along_m)
        if "crystal_length_mm" in opts and 2 * abs(ray.arc_mm) > opts["crystal_length_mm"]:
            return None
        if "active_width_mm" in opts:
            half = opts["active_width_mm"] / 2000
            if ray.slope:
                a = ray.along_m + (-half - ray.across_m) / ray.slope
                b = ray.along_m + (half - ray.across_m) / ray.slope
                lower = max(lower, min(a, b))
                upper = min(upper, max(a, b))
            elif abs(ray.across_m) > half:
                return None
        if lower > upper:
            return None

    # A small inward step usually retains most of the requested dispersion.
    # Also try an interior point in each interval to avoid grazing a boundary.
    trials = set()
    interior = min(max(f, lower), upper)
    for boundary in (lower, upper):
        if boundary == interior and upper != lower:
            continue
        for fraction in (.01, .5):
            gap = abs(boundary + fraction * (interior - boundary) - f)
            if 0 < gap < distance:
                trials.add(target * (distance / gap))
    for sampling in sorted(trials):
        if sampling <= target:
            continue
        for candidate, verified in _solutions(config, result, sampling):
            item = _assess(candidate, verified, opts, crystal, rays, mapping=False)
            if (item["trace_valid"] and item["monotonic"] and not item["near_focus"]
                    and item["captured_pixels"] >= 1
                    and item["travel_fits"] is not False and item["detector_fits"] is not False
                    and item["crystal_fits"] is not False and item["window_covered"] is not False
                    and ("sample_distance_m" not in opts or item["sample_width_mm"] is not None)):
                return sampling
    return None


def plan(config: DXASConfig, result: CalculationResult, options: dict) -> dict:
    """Plan a detector placement using the matching validated geometry result."""
    pitch = config.pixel_size_um / 1000
    opts = _validate(options, pitch)
    warnings = []
    rays = []
    crystal = _Crystal.from_setup(config, result)
    half_angle = config.divergence_mrad / 2000
    try:
        rays = [crystal.trace(half_angle * i / _HALF_STEPS)
                for i in range(-_HALF_STEPS, _HALF_STEPS + 1)]
    except (ArithmeticError, ValueError):
        warnings.append("The full incident fan cannot be traced on this crystal. Check divergence, cut and radius.")

    info = _assess(config, result, opts, crystal, rays, mapping=True)
    info.update(full_min_ev=None, full_max_ev=None, span_difference_percent=None,
                active_width_mm=opts.get("active_width_mm"), min_sampling_ev_per_pixel=None,
                warnings=warnings, candidates=[], suggested_sampling_ev_per_pixel=None)
    if rays:
        low = min(ray.energy_ev for ray in rays)
        high = max(ray.energy_ev for ray in rays)
        info.update(full_min_ev=low, full_max_ev=high)
        if high > low:
            difference = 100 * abs(result.bent_energy_span_ev / (high - low) - 1)
            if math.isfinite(difference):
                info["span_difference_percent"] = difference
                if difference > 1:
                    warnings.append("First-order and traced energy spans differ by more than 1%. Check the traced range.")
        if not info["trace_valid"]:
            warnings.append("The detector plane does not intercept the full forward fan. Check q.")
        elif not info["monotonic"]:
            warnings.append("The ray map folds or is degenerate. A unique pixel-to-energy map is unavailable.")
        if info["sample_before_detector"] and info["sample_width_mm"] is None:
            warnings.append("The sample plane does not intercept the full forward fan.")
    if info["sample_before_detector"] is False:
        warnings.append("The sample must be upstream of the detector.")
    if info["near_focus"]:
        warnings.append("The nominal beam spans less than one pixel. Move q away from a real focus or check the pixel pitch.")
    elif info["captured_pixels"] is not None and info["captured_pixels"] < 1:
        warnings.append("The captured beam spans less than one pixel. Check the apertures and pixel pitch.")

    if info["active_width_mm"] is not None:
        minimum = result.bent_energy_span_ev * (pitch / info["active_width_mm"])
        if math.isfinite(minimum):
            info["min_sampling_ev_per_pixel"] = minimum
    if "target_ev_per_pixel" in opts:
        target = opts["target_ev_per_pixel"]
        for candidate, verified in _solutions(config, result, target):
            info["candidates"].append(_assess(candidate, verified, opts, crystal, rays, mapping=False))
        info["suggested_sampling_ev_per_pixel"] = _suggest_sampling(
            config, result, opts, crystal, rays, info["candidates"]
        )
        if not info["candidates"]:
            warnings.append("No positive, nonsingular q gives this nominal sampling. Check the target and dispersion.")
    return info
