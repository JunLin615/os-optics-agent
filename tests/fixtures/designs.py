"""Reference Projects for the tests: a 5x Galilean expander that meets the beam-expander brief, and variants.

Kept out of workspace/ and benchmarks/ so an agent solving the case never sees a solution.
"""
from __future__ import annotations

import copy

Q = [0.7071067811865476, 0.0, 0.7071067811865476, 0.0]  # local +z -> design +x
GALILEAN_L2_X = 98.0809276  # L2 position found by os-optics-kit optimize for a 5.00 mm output waist
N_BK7 = {"absorption_coefficient_per_mm": "0", "basis": "Sellmeier dispersion formula of N-BK7 (SCHOTT data sheet)",
         "dispersion": {"b": ["1.03961212", "0.231792344", "1.01046945"],
                        "c_um2": ["0.00600069867", "0.0200179144", "103.560653"], "kind": "SELLMEIER"},
         "display_name": "N-BK7", "material_id": "N-BK7",
         "valid_band_nm": {"max_nm": "2500", "min_nm": "300", "status": "SPECIFIED"}}


def pose(x: float) -> dict:
    return {"position_mm": [x, 0.0, 0.0], "quaternion_wxyz": list(Q)}


def lens_model(model_id: str, r1, r2, thickness: float, clear: float, edge: float) -> dict:
    surface = lambda sid, r, z: {"surface_id": sid, "radius_mm": r, "vertex_z_mm": str(z),  # noqa: E731
                                 "clear_radius_mm": str(clear), "traced": "TRANSMITTED", "status": "SPECIFIED"}
    return {"model_id": model_id, "model": {
        "approximations": ["CATALOG_MATERIAL_DISPERSION", "EDGE_AS_OPAQUE_RIM", "GHOST_REFLECTIONS_NOT_TRACED",
                           "IDEAL_SURFACE_FIGURE", "NOMINAL_PRESCRIPTION"],
        "edge_radius_mm": str(edge), "fidelity": "SURFACE_PRESCRIPTION", "media": ["N-BK7"],
        "model_kind": "SURFACE_SEQUENCE", "model_version": "2", "status": "SPECIFIED",
        "surfaces": [surface("S1", r1, 0), surface("S2", r2, thickness)],
        "valid_band_nm": {"min_nm": "1000", "max_nm": "1100", "status": "SPECIFIED"}}}


def lens(iid: str, model_id: str, x: float, description: str) -> dict:
    return {"instance_id": iid, "optical_role": "lens", "optical_model_id": model_id,
            "custom_part": {"custom_part_key": iid.lower(), "description": description},
            "nominal_pose": pose(x), "retained_dofs": [], "selected_parameters": []}


def galilean(l2_x: float = GALILEAN_L2_X, divergence_max: float = 1.0e-4) -> dict:
    return {
        "schema": "opensci.project", "project_schema_version": "2.0", "design_intent": "OPTICAL_SYSTEM",
        "environment": {"air_model": "EDLEN_1953_OPTICSTUDIO", "pressure_pa": "101325", "temperature_c": "20"},
        "materials": [], "model_materials": [copy.deepcopy(N_BK7)],
        "optical_models": [lens_model("pcv_f-20", "-10.13", None, 2.0, 4.0, 5.0),
                           lens_model("pcx_f100", None, "-50.66", 4.0, 11.0, 12.7)],
        "components": [
            {"instance_id": "SRC", "optical_role": "source",
             "custom_part": {"custom_part_key": "laser-1064", "description": "1064 nm TEM00 laser"},
             "nominal_pose": pose(0.0), "retained_dofs": [], "selected_parameters": [],
             "source_model": {"model_kind": "GAUSSIAN_BEAM", "wavelength_nm": 1064.0, "waist_radius_mm": 1.0,
                              "waist_position_mm": 0.0, "m2": 1.0, "power_w": 0.001,
                              "polarization": {"kind": "LINEAR", "angle_deg": 0.0}}},
            lens("L1", "pcv_f-20", 20.0, "plano-concave, f -20 mm"),
            lens("L2", "pcx_f100", l2_x, "plano-convex, f 100 mm")],
        "observations": [{"observation_id": "output", "absorbing": False, "medium": "air", "pose": pose(400.0),
                          "aperture": {"shape": "circle", "radius_mm": 25.0, "center_offset_mm": [0.0, 0.0],
                                       "obstruction_radius_mm": 0.0}}],
        "targets": [
            {"target_id": "output_waist", "metric": "waist_radius_x_mm", "observation_id": "output",
             "target_value": 5.0, "tolerance_rel": 0.02, "unit": "mm", "parameters": []},
            {"target_id": "collimation", "metric": "divergence_half_angle_x_rad", "observation_id": "output",
             "maximum": divergence_max, "unit": "rad", "parameters": []}]}


def keplerian() -> dict:
    """Two positive lenses with an internal focus: violates the Galilean requirement (and the length)."""
    project = galilean()
    project["optical_models"][0] = lens_model("pcx_f20", "10.13", None, 3.0, 4.0, 5.0)
    project["components"][1] = lens("L1", "pcx_f20", 20.0, "plano-convex, f 20 mm")
    project["components"][2]["nominal_pose"] = pose(20.0 + 118.0)
    return project


def wrong_source() -> dict:
    project = galilean()
    project["components"][0]["source_model"]["wavelength_nm"] = 1030.0
    return project


def modulator(file_name: str, sha256: str) -> dict:
    """A beam on a reflecting LCOS device of 32 x 20 pixels that shows the drive levels of a pattern file."""
    half_widths = ["8", "5"]
    return {
        "schema": "opensci.project", "project_schema_version": "2.0", "design_intent": "OPTICAL_SYSTEM",
        "environment": {"air_model": "EDLEN_1953_OPTICSTUDIO", "pressure_pa": "0", "temperature_c": "20"}, "materials": [],
        "optical_models": [{"model_id": "lcos", "model": {
            "model_kind": "MODULATOR", "model_version": "1", "mechanism": "LCOS_PHASE", "status": "DESIGN_BASIS",
            "pixel_count": [32, 20], "pitch_mm": ["0.5", "0.5"], "fill_factor": "0.95", "plane_z_mm": "0",
            "edge_half_widths_mm": half_widths, "modulated_polarization_angle_deg": "0",
            "phase_responses": [{"kind": "LINEAR", "levels": 256, "stroke_rad": "6.283185307179586",
                                 "wavelength_nm": "532", "data_kind": "ASSUMED", "source": "test"}]}}],
        "components": [
            {"instance_id": "LASER", "optical_role": "source",
             "custom_part": {"custom_part_key": "laser-532", "description": "532 nm TEM00 laser"},
             "nominal_pose": {"position_mm": [0.0, 0.0, 100.0], "quaternion_wxyz": [0.0, 1.0, 0.0, 0.0]},
             "retained_dofs": [], "selected_parameters": [],
             "source_model": {"model_kind": "GAUSSIAN_BEAM", "wavelength_nm": 532.0, "waist_radius_mm": 0.5,
                              "waist_position_mm": 100.0, "m2": 1.0, "power_w": 0.001,
                              "polarization": {"kind": "LINEAR", "angle_deg": 0.0}}},
            {"instance_id": "SLM", "optical_role": "other_optical", "optical_model_id": "lcos",
             "custom_part": {"custom_part_key": "lcos", "description": "LCOS phase modulator"},
             "modulator_pattern": {"kind": "FILE", "content": "LEVELS", "file_name": file_name, "sha256": sha256},
             "nominal_pose": {"position_mm": [0.0, 0.0, 0.0], "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0]},
             "retained_dofs": [], "selected_parameters": []}],
        "observations": [{"observation_id": "OUT", "absorbing": False, "medium": "air",
                          "pose": {"position_mm": [0.0, 0.0, 150.0], "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0]},
                          "aperture": {"shape": "circle", "radius_mm": 25.0, "center_offset_mm": [0.0, 0.0],
                                       "obstruction_radius_mm": 0.0}}],
        "targets": [{"target_id": "direction", "metric": "direction_cosine_u", "observation_id": "OUT",
                     "minimum": -0.001, "maximum": 0.001, "unit": "1", "parameters": []}]}
