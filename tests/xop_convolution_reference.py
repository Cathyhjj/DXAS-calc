"""Independent Si(111) Bragg oracle for the opt-in XOP integration tests.

Uses a 40001-point solver scan, vector projection, direct linear convolution,
and independent half-height interpolation. It deliberately retains the existing
condition-to-XOP mapping; this checks numerical consistency, not that mapping.
"""

import math
from unittest import mock

import numpy as np
import dxascalc.reflectivity as reflectivity


def independent_fwhm(x, y):
    peak_index = int(np.argmax(y))
    half_height = y[peak_index] / 2.0
    below_left = np.flatnonzero(y[:peak_index] < half_height)
    below_right = np.flatnonzero(y[peak_index + 1:] < half_height)
    if not len(below_left) or not len(below_right):
        raise AssertionError("Independent oracle requires both half-height crossings")
    left = int(below_left[-1])
    right = peak_index + 1 + int(below_right[0])
    left_crossing = np.interp(half_height, y[left:left + 2], x[left:left + 2])
    right_crossing = np.interp(
        half_height, y[right - 1:right + 1][::-1], x[right - 1:right + 1][::-1]
    )
    return float(right_crossing - left_crossing)


def cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def direct_fine_grid_total(config, geometry_result):
    branch = 1.0 if config.condition == "upper" else -1.0
    # Bypass the production cache so this actually runs the denser XOP scan.
    with mock.patch.object(reflectivity, "_SCAN_POINTS", 40_001):
        fine = reflectivity._solve_with_xop(
            material="Si", h=1, k=1, l=1,
            energy_ev=config.energy_kev * 1000.0,
            geometry="bragg",
            asymmetry_angle_deg=config.asymmetry_angle_deg,
            condition=config.condition,
            thickness_um=config.crystal_thickness_um,
            radius_m=config.bending_radius_m,
            polarization="unpolarized",
            bragg_angle_deg=geometry_result.bragg_angle_deg,
        )

    theta = math.radians(geometry_result.bragg_angle_deg)
    surface_angle = math.radians(config.asymmetry_angle_deg) + branch * theta
    surface = (math.cos(surface_angle), math.sin(surface_angle))
    incoming = (1.0, 0.0)
    outgoing = (math.cos(2.0 * branch * theta), math.sin(2.0 * branch * theta))
    incident_width_mm = (
        2.0 * config.source_distance_m * math.tan(config.divergence_mrad / 2000.0) * 1000.0
    )
    surface_extent_mm = incident_width_mm / abs(cross(surface, incoming))
    exit_extent_mm = surface_extent_mm * abs(cross(surface, outgoing))
    detector_extent_mm = exit_extent_mm * abs(
        1.0 - config.detector_distance_m / geometry_result.geometric_focus_m
    )
    pixel_ev = (
        geometry_result.bent_energy_span_ev * config.pixel_size_um
        / (1000.0 * detector_extent_mm)
    )
    # A source point displaced across the beam reaches a fixed pixel through
    # another crystal point.  The signed cross product of surface and exit
    # directions is the focus numerator N, so this restates the bent-crystal
    # source term from vectors rather than from the package helper.
    focus_numerator = cross(surface, outgoing)
    source_ev = abs(
        config.energy_kev * 1000.0
        * (config.source_size_um * 1.0e-6 / config.source_distance_m)
        / math.tan(theta)
        * (1.0 - config.detector_distance_m / (config.bending_radius_m * focus_numerator))
        / (1.0 - config.detector_distance_m / geometry_result.geometric_focus_m)
    )

    x = np.asarray(fine.energy_offset_ev)
    y = np.asarray(fine.selected)
    dx = float((x[-1] - x[0]) / (len(x) - 1))

    sigma_ev = source_ev / math.sqrt(8.0 * math.log(2.0))
    gaussian_half = math.ceil(5.0 * sigma_ev / dx)
    offsets = np.arange(-gaussian_half, gaussian_half + 1) * dx
    gaussian = np.exp(-offsets * offsets / (2.0 * sigma_ev * sigma_ev))
    gaussian /= gaussian.sum()

    detector_half = math.ceil(pixel_ev / (2.0 * dx) + 1.0)
    centers = np.arange(-detector_half, detector_half + 1) * dx
    detector = np.maximum(
        0.0,
        np.minimum(centers + dx / 2.0, pixel_ev / 2.0)
        - np.maximum(centers - dx / 2.0, -pixel_ev / 2.0),
    )
    detector /= detector.sum()

    direct_response = np.convolve(np.convolve(y, gaussian, "full"), detector, "full")
    left_padding = (len(gaussian) + len(detector) - 2) // 2
    direct_x = x[0] + (np.arange(len(direct_response)) - left_padding) * dx
    return independent_fwhm(direct_x, direct_response), pixel_ev
