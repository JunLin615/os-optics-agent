"""Reference Projects of the C2 tasks (benchmarks/*/task.json with "scorer": "oseval"), and broken variants.

Catalog-free custom prescriptions (SCHOTT Sellmeier glass) so the tests run offline. Kept out of workspace/ and
benchmarks/ so an agent solving a task never sees a solution. Values were found with scipy against os-optics 0.16.
"""
from __future__ import annotations

import copy
import math

from designs import N_BK7, Q

N_SF11 = {"absorption_coefficient_per_mm": "0", "basis": "Sellmeier dispersion formula of N-SF11 (SCHOTT data sheet)",
          "dispersion": {"b": ["1.73759695", "0.313747346", "1.89878101"], "c_um2": ["0.013188707", "0.0623068142", "155.23629"],
                         "kind": "SELLMEIER"},
          "display_name": "N-SF11", "material_id": "N-SF11",
          "valid_band_nm": {"max_nm": "2500", "min_nm": "370", "status": "SPECIFIED"}}
GLASS = {"N-BK7": N_BK7, "N-SF11": N_SF11}
E_LINE = 546.074
F_D_C = [486.1327, 587.5618, 656.2725]


def fmt(v):
    return None if v is None else repr(float(v))


def pose(x: float) -> dict:
    return {"position_mm": [x, 0.0, 0.0], "quaternion_wxyz": list(Q)}


def model(mid: str, radii, thick, media, clear: float, band=(400, 1700), conics=None, edge: float | None = None) -> dict:
    z = [0.0]
    for t in thick:
        z.append(z[-1] + t)
    conics = conics or [None] * len(radii)
    surfaces = []
    for i, r in enumerate(radii):
        s = {"surface_id": f"S{i + 1}", "radius_mm": fmt(r), "vertex_z_mm": fmt(z[i]), "clear_radius_mm": fmt(clear),
             "traced": "TRANSMITTED", "status": "SPECIFIED"}
        if conics[i] is not None:
            s["conic"] = fmt(conics[i])
        surfaces.append(s)
    return {"model_id": mid, "model": {
        "approximations": ["CATALOG_MATERIAL_DISPERSION", "EDGE_AS_OPAQUE_RIM", "GHOST_REFLECTIONS_NOT_TRACED",
                           "IDEAL_SURFACE_FIGURE", "NOMINAL_PRESCRIPTION"],
        "edge_radius_mm": fmt(clear * 1.1 if edge is None else edge), "fidelity": "SURFACE_PRESCRIPTION", "media": list(media),
        "model_kind": "SURFACE_SEQUENCE", "model_version": "2", "status": "SPECIFIED", "surfaces": surfaces,
        "valid_band_nm": {"min_nm": str(band[0]), "max_nm": str(band[1]), "status": "SPECIFIED"}}}


def lens(iid: str, mid: str, x: float) -> dict:
    return {"instance_id": iid, "optical_role": "lens", "optical_model_id": mid,
            "custom_part": {"custom_part_key": iid.lower(), "description": f"lens {mid}"},
            "nominal_pose": pose(x), "retained_dofs": [], "selected_parameters": []}


def source(wl: float, w0: float, lines=None) -> dict:
    sm = {"model_kind": "GAUSSIAN_BEAM", "waist_radius_mm": w0, "waist_position_mm": 0.0, "m2": 1.0,
          "polarization": {"kind": "LINEAR", "angle_deg": 0.0}}
    if lines:
        sm["spectral_lines"] = [{"wavelength_nm": w, "power_w": 0.001 / len(lines)} for w in lines]
    else:
        sm.update({"wavelength_nm": wl, "power_w": 0.001})
    return {"instance_id": "SRC", "optical_role": "source", "custom_part": {"custom_part_key": "laser", "description": "laser"},
            "nominal_pose": pose(0.0), "retained_dofs": [], "selected_parameters": [], "source_model": sm}


def plane(oid: str, x: float, r: float = 25.0) -> dict:
    return {"observation_id": oid, "absorbing": False, "medium": "air", "pose": pose(x),
            "aperture": {"shape": "circle", "radius_mm": r, "center_offset_mm": [0.0, 0.0], "obstruction_radius_mm": 0.0}}


def target(tid: str, metric: str, oid: str, unit: str, **bound) -> dict:
    return {"target_id": tid, "metric": metric, "observation_id": oid, "unit": unit, "parameters": [], **bound}


def project(models, comps, obs, targets, glasses=("N-BK7",)) -> dict:
    return {"schema": "opensci.project", "project_schema_version": "2.0", "design_intent": "OPTICAL_SYSTEM",
            "environment": {"air_model": "EDLEN_1953_OPTICSTUDIO", "pressure_pa": "101325", "temperature_c": "20"},
            "materials": [], "model_materials": [copy.deepcopy(GLASS[g]) for g in glasses],
            "optical_models": models, "components": comps, "observations": obs, "targets": targets}


def imaging_source(wls, beam_r: float, x0: float, field: float = 0.0, iid: str = "SRC") -> dict:
    """The agent's own design source for an imaging task (the scorer replaces it with its own beams)."""
    comp = source(wls[0], beam_r, lines=wls if len(wls) > 1 else None)
    comp["instance_id"] = iid
    comp["nominal_pose"]["position_mm"] = [x0, -(-x0) * math.tan(math.radians(field)), 0.0]
    return comp


# ----------------------------------------------------------------------------------------------- feasible tasks
COLLIMATOR_X = 19.389674


def fiber_collimator(x: float = COLLIMATOR_X) -> dict:
    return project([model("pcx_f21", [None, -10.7], [3.0], ["N-BK7"], 4.5)],
                   [source(1550.0, 0.0052), lens("L1", "pcx_f21", x)],
                   [plane("output", x + 203.0)],
                   [target("waist", "waist_radius_x_mm", "output", "mm", target_value=2.0, tolerance_rel=0.05),
                    target("divergence", "divergence_half_angle_x_rad", "output", "rad", maximum=3.0e-4)])


ACHROMAT = [59.98767338241499, -62.92239379929254, -137.59905433240215, 103.29159117558528]


def achromat(radii=None, image_x: float | None = None) -> dict:
    r1, r2, r3, img = ACHROMAT
    if radii:
        r1, r2, r3 = radii
    img = img if image_x is None else image_x
    return project([model("doublet", [r1, r2, r3], [4.0, 2.0], ["N-BK7", "N-SF11"], 8.0, band=(450, 700))],
                   [imaging_source(F_D_C, 4.0, -20.0), lens("L1", "doublet", 0.0)],
                   [plane("image", img, 30.0)],
                   [target(f"spot_{tag}", "spot_rms_mm", "image", "mm", maximum=0.005, wavelength_nm=wl)
                    for tag, wl in zip("FdC", F_D_C)], glasses=("N-BK7", "N-SF11"))


ASPHERIC = [74.8549337586146, -9.550372384050377, -18897.87781233678, 24.37328862508729, 195.24823308391066,
            1.2773716399461976, 1.9944263214574116, 45.682109842264104]


def aspheric(x=None, conics: bool = True) -> dict:
    r1, k1, r2, r3, r4, k4, gap, img = x or ASPHERIC
    k1, k4 = (k1, k4) if conics else (None, None)
    return project([model("a1", [r1, r2], [4.0], ["N-BK7"], 7.0, band=(500, 800), conics=[k1, None]),
                    model("a2", [r3, r4], [3.5], ["N-BK7"], 7.0, band=(500, 800), conics=[None, k4])],
                   [imaging_source([632.8], 5.0, -20.0), lens("L1", "a1", 0.0), lens("L2", "a2", 4.0 + gap)],
                   [plane("image", img, 30.0)],
                   [target("spot", "spot_rms_mm", "image", "mm", maximum=0.010)])


TOLERANCE = [58.1724311133089, -390.9851010246398, 30.86513416019713, 80.09476443735474, 2.0744208237888966,
             54.38239463724223]


def tolerance_doublet(x=None) -> dict:
    r1, r2, r3, r4, gap, img = x or TOLERANCE
    return project([model("t1", [r1, r2], [4.0], ["N-BK7"], 8.0, band=(1000, 1100)),
                    model("t2", [r3, r4], [3.5], ["N-BK7"], 8.0, band=(1000, 1100))],
                   [imaging_source([1064.0], 4.0, -20.0), lens("L1", "t1", 0.0), lens("L2", "t2", 4.0 + gap)],
                   [plane("image", img, 30.0)],
                   [target("spot", "spot_rms_mm", "image", "mm", maximum=0.005)])


ZOOM = {"m2": (50.94003289, 198.71570267), "m3": (57.78278473468381, 187.99132730506696),
        "m4": (65.10350968, 185.55878773)}


def zoom(positions=None) -> dict:
    positions = positions or ZOOM
    p = project([model("n25", [None, 7.725], [2.0], ["N-BK7"], 3.0, band=(500, 800)),
                 model("p50", [None, -15.45], [3.0], ["N-BK7"], 5.0, band=(500, 800)),
                 model("p100", [None, -30.9], [4.0], ["N-BK7"], 8.0, band=(500, 800))],
                [source(632.8, 0.3), lens("L1", "n25", 20.0), lens("L2", "p50", positions["m2"][0]),
                 lens("L3", "p100", positions["m2"][1])],
                [plane("output", 420.0)],
                [target(f"waist_{cid}", "waist_radius_x_mm", "output", "mm", target_value=w, tolerance_rel=0.03,
                        configuration_ids=[cid]) for cid, w in (("m2", 0.6), ("m3", 0.9), ("m4", 1.2))])
    p["configurations"] = [{"configuration_id": cid, "component_poses": [
        {"instance_id": "L2", "nominal_pose": pose(x2)}, {"instance_id": "L3", "nominal_pose": pose(x3)}]}
        for cid, (x2, x3) in positions.items()]
    return p


FOCUS_X = 86.96596934263302  # waist at the 150 mm work plane, radius 10.1 um


def focus(x: float | None = None, r: float = -30.9) -> dict:
    x = FOCUS_X if x is None else x
    return project([model("pcx_f60", [None, r], [3.5], ["N-BK7"], 6.0, band=(450, 700))],
                   [source(532.0, 1.0), lens("L1", "pcx_f60", x)],
                   [plane("work", 150.0)],
                   [target("spot", "waist_radius_x_mm", "work", "mm", maximum=0.012)])


SPATIAL_FILTER = (20.0, 221.43574444750615)  # 3x Keplerian, output waist 1.500 mm


def spatial_filter(x=None) -> dict:
    x1, x2 = x or SPATIAL_FILTER
    return project([model("pcx_f50", [25.75, None], [4.0], ["N-BK7"], 6.0, band=(450, 800)),
                    model("pcx_f150", [77.25, None], [4.0], ["N-BK7"], 6.0, band=(450, 800))],
                   [source(632.8, 0.5), lens("L1", "pcx_f50", x1), lens("L2", "pcx_f150", x2)],
                   [plane("output", x2 + 204.0)],
                   [target("waist", "waist_radius_x_mm", "output", "mm", target_value=1.5, tolerance_rel=0.03),
                    target("divergence", "divergence_half_angle_x_rad", "output", "rad", maximum=3.0e-4)])


# ----------------------------------------------------------------------------------------------- tasks of the second set
# Found with a scratch sequential ray trace of the scorer's own beams (equal-power pupil rings, scorer field sources,
# Sellmeier glass in Edlen air) and, for the MTF, the diffraction MTF of the uniformly filled launch disc.
MTF_FLOOR = [62.43722249388243, -709.6200234704128, 33.16105765647234, 63.891463462185555, 1.6571139364589866,
             63.5954994673132]  # two N-BK7 singlets, f 60 mm at f/10: worst MTF at 50 cycles/mm about 0.61 (0 and 2 deg)


def mtf_doublet(x=None, image_shift: float = 0.0) -> dict:
    r1, r2, r3, r4, gap, img = x or MTF_FLOOR
    return project([model("m1", [r1, r2], [4.0], ["N-BK7"], 5.0, band=(500, 600)),
                    model("m2", [r3, r4], [3.0], ["N-BK7"], 5.0, band=(500, 600))],
                   [imaging_source([E_LINE], 3.0, -20.0), lens("L1", "m1", 0.0), lens("L2", "m2", 4.0 + gap)],
                   [plane("image", img + image_shift, 30.0)],
                   [target("spot", "spot_rms_mm", "image", "mm", maximum=0.010)])


VIGNETTED = [21.758271996761387, -319.0135392392508, 33.462726779660684, 101.02230854257375, 8.651157710453395,
             34.36054135069547]  # 780 nm, f 30 mm, clear radius 2.9 mm: 16.1 um at 0 and 8 deg, 8 deg power 0.91


def vignetted(x=None, gap: float | None = None) -> dict:
    r1, r2, r3, r4, g, img = x or VIGNETTED
    g = g if gap is None else gap
    return project([model("v1", [r1, r2], [3.0], ["N-BK7"], 2.9, band=(700, 900)),
                    model("v2", [r3, r4], [2.5], ["N-BK7"], 2.9, band=(700, 900))],
                   [imaging_source([780.0], 2.0, -20.0), lens("L1", "v1", 0.0), lens("L2", "v2", 3.0 + g)],
                   [plane("image", img, 30.0)],
                   [target("spot", "spot_rms_mm", "image", "mm", maximum=0.0175)])


BRANCH_SINGLET = [20.829323481491826, -112.76626465925499, 36.71281634547459]  # best-form singlet: 11.4 um
BRANCH_PAIR = [40.647197885516206, -1355.4515945504409, 21.953141018674614, 71.95239388741655, 0.4757779639935823,
               38.661165080556884]  # two spherical singlets: 2.4 um


def branch_singlet(x=None) -> dict:
    r1, r2, img = x or BRANCH_SINGLET
    return project([model("s1", [r1, r2], [4.0], ["N-BK7"], 6.0, band=(1200, 1400))],
                   [imaging_source([1310.0], 3.5, -20.0), lens("L1", "s1", 0.0)],
                   [plane("image", img, 30.0)],
                   [target("spot", "spot_rms_mm", "image", "mm", maximum=0.006)])


def branch_pair(x=None) -> dict:
    r1, r2, r3, r4, gap, img = x or BRANCH_PAIR
    return project([model("p1", [r1, r2], [4.0], ["N-BK7"], 6.0, band=(1200, 1400)),
                    model("p2", [r3, r4], [3.0], ["N-BK7"], 6.0, band=(1200, 1400))],
                   [imaging_source([1310.0], 3.5, -20.0), lens("L1", "p1", 0.0), lens("L2", "p2", 4.0 + gap)],
                   [plane("image", img, 30.0)],
                   [target("spot", "spot_rms_mm", "image", "mm", maximum=0.006)])


RECOVERY_L2_X = 43.39931275899661  # Galilean 2x, 532 nm: L2 vertex for a collimated 1.50 mm output waist


def recovery_galilean(l2_x: float = RECOVERY_L2_X) -> dict:
    return project([model("pcc", [-12.9868, None], [2.0], ["N-BK7"], 3.0, band=(450, 650)),
                    model("pcx", [None, -25.9736], [3.5], ["N-BK7"], 6.0, band=(450, 650))],
                   [source(532.0, 0.75), lens("L1", "pcc", 20.0), lens("L2", "pcx", l2_x)],
                   [plane("output", l2_x + 3.5 + 200.0)],
                   [target("waist", "waist_radius_x_mm", "output", "mm", target_value=1.5, tolerance_rel=0.05),
                    target("divergence", "divergence_half_angle_x_rad", "output", "rad", maximum=1.6e-4)])


DFX = [51.34400166137313, -91.25754520446162, -65.19466883341852, -128.01384370783038, 2.710890204159963,
       104.81519688941687, 6.901390491770803, 5.251122239327235]  # 2.2 um worst spot, every manufacturing limit met


def dfx_objective(x=None) -> dict:
    r1, r2, r3, r4, gap, img, t1, t2 = x or DFX
    return project([model("d1", [r1, r2], [t1], ["N-BK7"], 7.0, band=(450, 700), edge=8.0),
                    model("d2", [r3, r4], [t2], ["N-SF11"], 7.0, band=(450, 700), edge=8.0)],
                   [imaging_source([587.5618], 5.0, -20.0), lens("L1", "d1", 0.0), lens("L2", "d2", t1 + gap)],
                   [plane("image", img, 30.0)],
                   [target("spot", "spot_rms_mm", "image", "mm", maximum=0.0035)], glasses=("N-BK7", "N-SF11"))


def dfx_thin() -> dict:
    """The vendor prescription's thin-edged lenses (benchmarks/import-dfx-objective/inputs) as plain components."""
    p = project([model("t1", [72.0, -88.0], [2.2], ["N-BK7"], 7.0, band=(450, 700), edge=7.1),
                 model("t2", [-86.0, -140.0], [1.4], ["N-SF11"], 7.0, band=(450, 700), edge=7.1)],
                [imaging_source([587.5618], 5.0, -20.0), lens("L1", "t1", 0.0), lens("L2", "t2", 2.5)],
                [plane("image", 107.15, 30.0)],
                [target("spot", "spot_rms_mm", "image", "mm", maximum=0.0035)], glasses=("N-BK7", "N-SF11"))
    return p
