"""Three-phase unbalanced four-wire LV radial power flow and phase-balancing DER dispatch.

Provides pure, side-effect-free stdlib-only calculation functions for:
1. Exact three-phase four-wire (a, b, c + neutral n) radial Backward/Forward Sweep (BFS)
   AC power flow with full 3x3 phase impedance matrices (explicit, symmetric self/mutual,
   sequence-to-phase via Fortescue transformation, or 4x4 Carson/Kron reduction), ZIP
   loads, explicit neutral return current I_n = -(I_a + I_b + I_c), and exact KCL/KVL
   residual & power-conservation checks.
2. Exact Fortescue symmetrical components (V_0, V_1, V_2), IEC 61000-2-27 / EN 50160
   Voltage Unbalance Factor (VUF = |V_2| / |V_1| * 100%), zero-sequence unbalance,
   per-phase voltage compliance, and phase/neutral ampacity checks.
3. Active phase-balancing three-phase inverter / BESS dispatch (both zero-net-active-power
   phase-shifter mode and BESS-backed active+reactive dispatch with exact SoC conservation)
   across single snapshots or multi-timestep horizons up to 8,760h.

All inputs and outputs are plain Python dicts/lists/primitives (JSON-friendly). Caller
inputs are never mutated. Floating-point summations use ``math.fsum`` exclusively.
"""

from __future__ import annotations

import cmath
import math
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Module-level physical & regulatory fallback constants
# ---------------------------------------------------------------------------
_DEFAULT_BASE_KV_LL: float = 0.4  # 400 V line-to-line European LV
_DEFAULT_SLACK_BUS_ID: int = 0
_DEFAULT_SLACK_VOLTAGE_PU: float = 1.0
_DEFAULT_V_MIN_PU: float = 0.90  # EN 50160 lower bound (-10% of 230 V)
_DEFAULT_V_MAX_PU: float = 1.10  # EN 50160 upper bound (+10% of 230 V)
_DEFAULT_VUF_LIMIT_PCT: float = 2.0  # IEC 61000-2-27 / EN 50160 limit
_DEFAULT_TOLERANCE_PU: float = 1e-10
_DEFAULT_MAX_ITERATIONS: int = 100
_DEFAULT_DT_HOURS: float = 1.0
_DEFAULT_ETA_CHARGE: float = 0.95
_DEFAULT_ETA_DISCHARGE: float = 0.95
_DEFAULT_OPT_MAX_ITERATIONS: int = 25
_DEFAULT_OPT_TOLERANCE_KVA: float = 1e-7

_SQRT3: float = math.sqrt(3.0)
_TWO_PI_OVER_3: float = 2.0 * math.pi / 3.0
_ALPHA: complex = complex(-0.5, _SQRT3 / 2.0)  # exp(j * 120 deg)
_ALPHA2: complex = complex(-0.5, -_SQRT3 / 2.0)  # exp(-j * 120 deg)
_PHASES: tuple[str, str, str] = ("a", "b", "c")

ComplexLike = complex | float | int | Mapping[str, Any] | Sequence[float | int]
Complex3 = tuple[complex, complex, complex]
Complex3x3 = tuple[Complex3, Complex3, Complex3]


# ---------------------------------------------------------------------------
# Validation & exact arithmetic helpers (zero bare sum())
# ---------------------------------------------------------------------------
def _csum(values: Sequence[complex]) -> complex:
    """Exact complex summation using math.fsum on real and imaginary parts."""
    return complex(
        math.fsum(v.real for v in values),
        math.fsum(v.imag for v in values),
    )


def _require_mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping, got {type(value).__name__}")
    return value


def _require_sequence(value: Any, name: str) -> Sequence[Any]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence, got {type(value).__name__}")
    return value


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _require_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an int, got {type(value).__name__}")
    return value


def _require_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    fval = float(value)
    if not math.isfinite(fval):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return fval


def _require_positive_float(value: Any, name: str) -> float:
    fval = _require_finite_float(value, name)
    if fval <= 0.0:
        raise ValueError(f"{name} must be > 0, got {fval}")
    return fval


def _require_non_negative_float(value: Any, name: str) -> float:
    fval = _require_finite_float(value, name)
    if fval < 0.0:
        raise ValueError(f"{name} must be >= 0, got {fval}")
    return fval


def _parse_complex(value: Any, name: str) -> complex:
    """Parse complex number from complex, int/float, (r, x) pair, or {'r': r, 'x': x}."""
    if isinstance(value, bool):
        raise ValueError(f"{name} must be complex or real number, got bool")
    if isinstance(value, complex):
        if not (math.isfinite(value.real) and math.isfinite(value.imag)):
            raise ValueError(
                f"{name} must have finite real and imag parts, got {value!r}"
            )
        return value
    if isinstance(value, (int, float)):
        return complex(_require_finite_float(value, name), 0.0)
    if isinstance(value, Mapping):
        if "r" in value or "x" in value:
            r = _require_finite_float(value.get("r", 0.0), f"{name}.r")
            x = _require_finite_float(value.get("x", 0.0), f"{name}.x")
            return complex(r, x)
        if "real" in value or "imag" in value:
            r = _require_finite_float(value.get("real", 0.0), f"{name}.real")
            x = _require_finite_float(value.get("imag", 0.0), f"{name}.imag")
            return complex(r, x)
        raise ValueError(
            f"{name} mapping must contain ('r', 'x') or ('real', 'imag') keys"
        )
    if not isinstance(value, (str, bytes, bytearray)) and isinstance(value, Sequence):
        if len(value) != 2:
            raise ValueError(f"{name} pair must have length 2, got {len(value)}")
        r = _require_finite_float(value[0], f"{name}[0]")
        x = _require_finite_float(value[1], f"{name}[1]")
        return complex(r, x)
    raise ValueError(
        f"{name} must be a valid complex value, got {type(value).__name__}"
    )


def _mat3_vec3(mat: Complex3x3, vec: Complex3) -> Complex3:
    """Exact 3x3 complex matrix-vector product using math.fsum."""
    out: list[complex] = []
    for row in mat:
        prods = (row[0] * vec[0], row[1] * vec[1], row[2] * vec[2])
        out.append(_csum(prods))
    return (out[0], out[1], out[2])


def _angle_deg(z: complex) -> float:
    """Phase angle in degrees in (-180, 180], returning 0.0 for exact zero."""
    if z.real == 0.0 and z.imag == 0.0:
        return 0.0
    return math.degrees(cmath.phase(z))


def _balanced_slack_phasors(v_ln_mag: float) -> Complex3:
    """Return balanced positive-sequence line-to-neutral phasors (Va, Vb, Vc)."""
    return (
        complex(v_ln_mag, 0.0),
        v_ln_mag * _ALPHA2,
        v_ln_mag * _ALPHA,
    )


# ---------------------------------------------------------------------------
# Fortescue Symmetrical Components & Impedance Matrix Builders
# ---------------------------------------------------------------------------
def compute_symmetrical_components(
    v_a: ComplexLike,
    v_b: ComplexLike,
    v_c: ComplexLike,
    *,
    vuf_limit_pct: float = _DEFAULT_VUF_LIMIT_PCT,
) -> dict[str, Any]:
    """Compute exact Fortescue symmetrical components and IEC 61000-2-27 / EN 50160 VUF.

    Uses ``a = exp(j * 2*pi/3)``:
        V_0 = (V_a + V_b + V_c) / 3
        V_1 = (V_a + a * V_b + a^2 * V_c) / 3
        V_2 = (V_a + a^2 * V_b + a * V_c) / 3

    Args:
        v_a: Phase A complex phasor (V or pu).
        v_b: Phase B complex phasor (V or pu).
        v_c: Phase C complex phasor (V or pu).
        vuf_limit_pct: Compliance threshold for negative-sequence VUF in percent
            (default 2.0% per IEC 61000-2-27 / EN 50160).

    Returns:
        Dict with sequence real/imag/magnitude/angle, ``vuf_pct``, ``vuf0_pct``,
        and compliance flags.
    """
    va = _parse_complex(v_a, "v_a")
    vb = _parse_complex(v_b, "v_b")
    vc = _parse_complex(v_c, "v_c")
    limit = _require_non_negative_float(vuf_limit_pct, "vuf_limit_pct")

    v0 = _csum((va, vb, vc)) / 3.0
    v1 = _csum((va, _ALPHA * vb, _ALPHA2 * vc)) / 3.0
    v2 = _csum((va, _ALPHA2 * vb, _ALPHA * vc)) / 3.0

    v0_mag = abs(v0)
    v1_mag = abs(v1)
    v2_mag = abs(v2)

    scale = max(v0_mag, v1_mag, v2_mag)
    if scale == 0.0:
        vuf_pct = 0.0
        vuf0_pct = 0.0
    elif v1_mag <= 1e-12 * scale:
        raise ValueError(
            "Positive-sequence component V_1 is zero while V_0 or V_2 is non-zero"
        )
    else:
        vuf_pct = (v2_mag / v1_mag) * 100.0
        vuf0_pct = (v0_mag / v1_mag) * 100.0

    compliant = vuf_pct <= limit + 1e-12
    return {
        "v0_real": v0.real,
        "v0_imag": v0.imag,
        "v0_mag": v0_mag,
        "v0_angle_deg": _angle_deg(v0),
        "v1_real": v1.real,
        "v1_imag": v1.imag,
        "v1_mag": v1_mag,
        "v1_angle_deg": _angle_deg(v1),
        "v2_real": v2.real,
        "v2_imag": v2.imag,
        "v2_mag": v2_mag,
        "v2_angle_deg": _angle_deg(v2),
        "vuf_pct": vuf_pct,
        "vuf0_pct": vuf0_pct,
        "vuf_limit_pct": limit,
        "iec_61000_2_27_compliant": compliant,
        "en_50160_vuf_compliant": compliant,
    }


def reconstruct_phase_from_symmetrical(
    v_0: complex | float | int,
    v_1: complex | float | int,
    v_2: complex | float | int,
) -> Complex3:
    """Inverse Fortescue transform: reconstruct phase phasors (V_a, V_b, V_c) from (V_0, V_1, V_2)."""
    s0 = _parse_complex(v_0, "v_0")
    s1 = _parse_complex(v_1, "v_1")
    s2 = _parse_complex(v_2, "v_2")
    va = _csum((s0, s1, s2))
    vb = _csum((s0, _ALPHA2 * s1, _ALPHA * s2))
    vc = _csum((s0, _ALPHA * s1, _ALPHA2 * s2))
    return (va, vb, vc)


def sequence_to_phase_impedance(
    z1_ohm: complex | float | int,
    z0_ohm: complex | float | int,
    z2_ohm: complex | float | int | None = None,
) -> Complex3x3:
    """Convert sequence impedances (Z_1, Z_0[, Z_2]) to 3x3 phase impedance Z_abc.

    Computes exact ``Z_abc = A @ diag(Z_0, Z_1, Z_2) @ A^-1`` where ``A`` is the
    Fortescue transformation matrix. Defaults ``Z_2 = Z_1`` for static lines/cables.

    Args:
        z1_ohm: Positive-sequence impedance in Ohms.
        z0_ohm: Zero-sequence impedance in Ohms.
        z2_ohm: Optional negative-sequence impedance in Ohms (defaults to ``z1_ohm``).

    Returns:
        3x3 tuple of complex impedances in Ohms.
    """
    z1 = _parse_complex(z1_ohm, "z1_ohm")
    z0 = _parse_complex(z0_ohm, "z0_ohm")
    z2 = z1 if z2_ohm is None else _parse_complex(z2_ohm, "z2_ohm")

    if z1.real < 0.0 or z0.real < 0.0 or z2.real < 0.0:
        raise ValueError(
            "Sequence resistances (real parts of Z_0, Z_1, Z_2) must be >= 0"
        )

    a_mat: Complex3x3 = (
        (1.0 + 0.0j, 1.0 + 0.0j, 1.0 + 0.0j),
        (1.0 + 0.0j, _ALPHA2, _ALPHA),
        (1.0 + 0.0j, _ALPHA, _ALPHA2),
    )
    a_inv: Complex3x3 = (
        (1.0 / 3.0 + 0.0j, 1.0 / 3.0 + 0.0j, 1.0 / 3.0 + 0.0j),
        (1.0 / 3.0 + 0.0j, _ALPHA / 3.0, _ALPHA2 / 3.0),
        (1.0 / 3.0 + 0.0j, _ALPHA2 / 3.0, _ALPHA / 3.0),
    )
    diag = (z0, z1, z2)

    rows: list[Complex3] = []
    for i in range(3):
        cols: list[complex] = []
        for j in range(3):
            terms = (
                a_mat[i][0] * diag[0] * a_inv[0][j],
                a_mat[i][1] * diag[1] * a_inv[1][j],
                a_mat[i][2] * diag[2] * a_inv[2][j],
            )
            cols.append(_csum(terms))
        rows.append((cols[0], cols[1], cols[2]))
    return (rows[0], rows[1], rows[2])


def _det3_complex(
    m: Sequence[Sequence[complex]],
) -> complex:
    """Exact 3x3 complex determinant using math.fsum."""
    t0 = m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
    t1 = -m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
    t2 = m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])
    return _csum((t0, t1, t2))


def _validate_hermitian_active_loss_psd(
    z_mat: Sequence[Sequence[complex]], name: str
) -> None:
    """Validate that Hermitian active-loss matrix H = 0.5 * (Z + Z^H) is PSD.

    Checks all principal minors (1x1, 2x2, 3x3, and 4x4 when n == 4) so that
    ``Re(I^H Z I) = I^H H I >= 0`` for all complex current vectors ``I``.
    """
    n = len(z_mat)
    h: list[list[complex]] = [
        [0.5 * (z_mat[i][j] + z_mat[j][i].conjugate()) for j in range(n)]
        for i in range(n)
    ]
    scale = 1.0
    for i in range(n):
        for j in range(n):
            mag = abs(h[i][j])
            if mag > scale:
                scale = mag

    tol1 = 1e-12 * scale
    for i in range(n):
        if h[i][i].real < -tol1:
            raise ValueError(
                f"{name} active-loss matrix is not positive semidefinite: "
                f"diagonal Re(Z[{i}][{i}]) = {h[i][i].real} < 0"
            )

    tol2 = 1e-12 * (scale**2)
    for i in range(n):
        for j in range(i + 1, n):
            hij = h[i][j]
            minor2 = math.fsum(
                (
                    h[i][i].real * h[j][j].real,
                    -(hij.real * hij.real + hij.imag * hij.imag),
                )
            )
            if minor2 < -tol2:
                raise ValueError(
                    f"{name} active-loss matrix is not positive semidefinite: "
                    f"2x2 principal minor ({i}, {j}) = {minor2} < 0"
                )

    tol3 = 1e-12 * (scale**3)
    for i in range(n):
        for j in range(i + 1, n):
            for k in range(j + 1, n):
                idx = (i, j, k)
                sub3 = [[h[r][c] for c in idx] for r in idx]
                minor3 = _det3_complex(sub3).real
                if minor3 < -tol3:
                    raise ValueError(
                        f"{name} active-loss matrix is not positive semidefinite: "
                        f"3x3 principal minor {idx} = {minor3} < 0"
                    )

    if n == 4:
        tol4 = 1e-12 * (scale**4)
        terms4: list[float] = []
        for col in range(4):
            cols_rem = [c for c in range(4) if c != col]
            sub3 = [[h[r][c] for c in cols_rem] for r in (1, 2, 3)]
            cof = _det3_complex(sub3)
            sign = 1.0 if col % 2 == 0 else -1.0
            terms4.append((sign * h[0][col] * cof).real)
        det4 = math.fsum(terms4)
        if det4 < -tol4:
            raise ValueError(
                f"{name} active-loss matrix is not positive semidefinite: "
                f"4x4 determinant = {det4} < 0"
            )


def kron_reduce_4x4(z_4x4: Sequence[Sequence[Any]]) -> Complex3x3:
    """Kron-reduce a 4x4 primitive phase+neutral impedance matrix (a, b, c, n) to 3x3 Z_abc.

    Computes ``Z_abc[i][j] = Z[i][j] - Z[i][3] * Z[3][j] / Z[3][3]`` for ``i, j in 0..2``.

    Args:
        z_4x4: 4x4 matrix of complex impedances (Ohms), with index 3 as neutral.

    Returns:
        3x3 reduced phase impedance matrix in Ohms.
    """
    rows_raw = _require_sequence(z_4x4, "z_4x4")
    if len(rows_raw) != 4:
        raise ValueError(f"z_4x4 must have 4 rows, got {len(rows_raw)}")
    mat: list[list[complex]] = []
    for i, row_raw in enumerate(rows_raw):
        row_seq = _require_sequence(row_raw, f"z_4x4[{i}]")
        if len(row_seq) != 4:
            raise ValueError(f"z_4x4[{i}] must have 4 columns, got {len(row_seq)}")
        mat.append(
            [_parse_complex(val, f"z_4x4[{i}][{j}]") for j, val in enumerate(row_seq)]
        )

    z_nn = mat[3][3]
    if abs(z_nn) == 0.0:
        raise ValueError(
            "z_4x4[3][3] (neutral self-impedance) must be non-zero for Kron reduction"
        )
    if z_nn.real < 0.0:
        raise ValueError(
            f"z_4x4[3][3].real (neutral self-resistance) must be >= 0, got {z_nn.real}"
        )
    _validate_hermitian_active_loss_psd(mat, "z_4x4")

    reduced: list[Complex3] = []
    for i in range(3):
        row_vals: list[complex] = []
        for j in range(3):
            entry = mat[i][j] - (mat[i][3] * mat[3][j]) / z_nn
            row_vals.append(entry)
        reduced.append((row_vals[0], row_vals[1], row_vals[2]))
    result: Complex3x3 = (reduced[0], reduced[1], reduced[2])
    _validate_hermitian_active_loss_psd(result, "kron_reduced_z_abc")
    return result


def _parse_3x3_matrix(raw: Any, name: str, scale: float = 1.0) -> Complex3x3:
    rows_raw = _require_sequence(raw, name)
    if len(rows_raw) != 3:
        raise ValueError(f"{name} must have 3 rows, got {len(rows_raw)}")
    rows: list[Complex3] = []
    for i, row_raw in enumerate(rows_raw):
        row_seq = _require_sequence(row_raw, f"{name}[{i}]")
        if len(row_seq) != 3:
            raise ValueError(f"{name}[{i}] must have 3 columns, got {len(row_seq)}")
        parsed = [
            _parse_complex(val, f"{name}[{i}][{j}]") * scale
            for j, val in enumerate(row_seq)
        ]
        if parsed[i].real < 0.0:
            raise ValueError(
                f"{name}[{i}][{i}] diagonal resistance must be >= 0, got {parsed[i].real}"
            )
        rows.append((parsed[0], parsed[1], parsed[2]))
    result: Complex3x3 = (rows[0], rows[1], rows[2])
    _validate_hermitian_active_loss_psd(result, name)
    return result


def build_phase_impedance_matrix(branch: Mapping[str, Any]) -> Complex3x3:
    """Build exact 3x3 phase impedance matrix (Ohms) from a branch specification dict.

    Supports exactly one of:
    1. Explicit ``z_abc_ohm`` (3x3) or ``z_abc_ohm_per_km`` + ``length_km``.
    2. Symmetric cable spec: ``r_self_ohm_per_km``, ``x_self_ohm_per_km``,
       ``r_mutual_ohm_per_km``, ``x_mutual_ohm_per_km``, ``length_km``.
    3. Sequence impedance spec: ``r1_ohm_per_km``, ``x1_ohm_per_km``,
       ``r0_ohm_per_km``, ``x0_ohm_per_km`` (optional ``r2_ohm_per_km``,
       ``x2_ohm_per_km``), ``length_km``.
    4. Primitive 4x4 Carson matrix ``z_4x4_ohm`` or ``z_4x4_ohm_per_km`` + ``length_km``
       reduced via Kron reduction.
    """
    b = _require_mapping(branch, "branch")
    has_explicit = "z_abc_ohm" in b or "z_abc_ohm_per_km" in b
    has_sym = any(
        k in b
        for k in (
            "r_self_ohm_per_km",
            "x_self_ohm_per_km",
            "r_mutual_ohm_per_km",
            "x_mutual_ohm_per_km",
        )
    )
    has_seq = any(
        k in b
        for k in (
            "r1_ohm_per_km",
            "x1_ohm_per_km",
            "r0_ohm_per_km",
            "x0_ohm_per_km",
            "r2_ohm_per_km",
            "x2_ohm_per_km",
        )
    )
    has_kron = "z_4x4_ohm" in b or "z_4x4_ohm_per_km" in b

    mode_count = int(has_explicit) + int(has_sym) + int(has_seq) + int(has_kron)
    if mode_count != 1:
        raise ValueError(
            "Branch must specify exactly one impedance format: "
            "(z_abc_ohm / z_abc_ohm_per_km), symmetric self/mutual, sequence (r1/x1/r0/x0), "
            "or 4x4 Kron matrix (z_4x4_ohm / z_4x4_ohm_per_km)"
        )

    if has_explicit:
        if "z_abc_ohm" in b and "z_abc_ohm_per_km" in b:
            raise ValueError("Specify either z_abc_ohm or z_abc_ohm_per_km, not both")
        if "z_abc_ohm" in b:
            return _parse_3x3_matrix(b["z_abc_ohm"], "z_abc_ohm", scale=1.0)
        length_km = _require_positive_float(b.get("length_km"), "length_km")
        return _parse_3x3_matrix(
            b["z_abc_ohm_per_km"], "z_abc_ohm_per_km", scale=length_km
        )

    if has_sym:
        length_km = _require_positive_float(b.get("length_km"), "length_km")
        r_s = _require_non_negative_float(
            b.get("r_self_ohm_per_km"), "r_self_ohm_per_km"
        )
        x_s = _require_finite_float(b.get("x_self_ohm_per_km"), "x_self_ohm_per_km")
        r_m = _require_finite_float(
            b.get("r_mutual_ohm_per_km", 0.0), "r_mutual_ohm_per_km"
        )
        x_m = _require_finite_float(
            b.get("x_mutual_ohm_per_km", 0.0), "x_mutual_ohm_per_km"
        )
        if r_s - r_m < -1e-12 or r_s + 2.0 * r_m < -1e-12:
            raise ValueError(
                "Symmetric cable resistances must satisfy r_self >= r_mutual and "
                "r_self + 2*r_mutual >= 0 for passive positive-semidefinite losses"
            )
        z_s = complex(r_s, x_s) * length_km
        z_m = complex(r_m, x_m) * length_km
        return (
            (z_s, z_m, z_m),
            (z_m, z_s, z_m),
            (z_m, z_m, z_s),
        )

    if has_seq:
        length_km = _require_positive_float(b.get("length_km"), "length_km")
        r1 = _require_non_negative_float(b.get("r1_ohm_per_km"), "r1_ohm_per_km")
        x1 = _require_finite_float(b.get("x1_ohm_per_km"), "x1_ohm_per_km")
        r0 = _require_non_negative_float(b.get("r0_ohm_per_km"), "r0_ohm_per_km")
        x0 = _require_finite_float(b.get("x0_ohm_per_km"), "x0_ohm_per_km")
        z1 = complex(r1, x1) * length_km
        z0 = complex(r0, x0) * length_km
        z2: complex | None = None
        if "r2_ohm_per_km" in b or "x2_ohm_per_km" in b:
            r2 = _require_non_negative_float(
                b.get("r2_ohm_per_km", r1), "r2_ohm_per_km"
            )
            x2 = _require_finite_float(b.get("x2_ohm_per_km", x1), "x2_ohm_per_km")
            z2 = complex(r2, x2) * length_km
        return sequence_to_phase_impedance(z1, z0, z2)

    # has_kron
    if "z_4x4_ohm" in b and "z_4x4_ohm_per_km" in b:
        raise ValueError("Specify either z_4x4_ohm or z_4x4_ohm_per_km, not both")
    if "z_4x4_ohm" in b:
        return kron_reduce_4x4(b["z_4x4_ohm"])
    length_km = _require_positive_float(b.get("length_km"), "length_km")
    reduced_per_km = kron_reduce_4x4(b["z_4x4_ohm_per_km"])
    return (
        (
            reduced_per_km[0][0] * length_km,
            reduced_per_km[0][1] * length_km,
            reduced_per_km[0][2] * length_km,
        ),
        (
            reduced_per_km[1][0] * length_km,
            reduced_per_km[1][1] * length_km,
            reduced_per_km[1][2] * length_km,
        ),
        (
            reduced_per_km[2][0] * length_km,
            reduced_per_km[2][1] * length_km,
            reduced_per_km[2][2] * length_km,
        ),
    )


# ---------------------------------------------------------------------------
# Internal Compiled Network & Solver Data Structures
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _BusSpec:
    bus_id: int
    p_kw: tuple[float, float, float]
    q_kvar: tuple[float, float, float]
    zip_p: tuple[float, float, float]  # (z, i, p) for active power
    zip_q: tuple[float, float, float]  # (z, i, p) for reactive power
    y_shunt_s: Complex3  # constant shunt admittance per phase (Siemens)


@dataclass(frozen=True)
class _BranchSpec:
    branch_id: str
    from_idx: int  # user-declared from_bus index
    to_idx: int  # user-declared to_bus index
    parent_idx: int  # BFS-oriented parent bus index (closer to slack)
    child_idx: int  # BFS-oriented child bus index
    sign: float  # +1.0 if from_idx == parent_idx else -1.0
    z_abc: Complex3x3
    phase_ampacity_a: float | None
    neutral_ampacity_a: float | None
    r_weight: float  # positive resistance weight for phase-balancing optimization


@dataclass(frozen=True)
class _CompiledNetwork:
    base_kv_ll: float
    v_nom_ln_v: float
    slack_bus_id: int
    slack_idx: int
    slack_voltage_pu: float
    v_min_pu: float
    v_max_pu: float
    vuf_limit_pct: float
    tolerance_pu: float
    max_iterations: int
    buses: tuple[_BusSpec, ...]
    bus_id_to_idx: dict[int, int]
    branches: tuple[_BranchSpec, ...]
    bfs_order: tuple[int, ...]  # root (slack_idx) first
    parent_branch_of_bus: tuple[int | None, ...]  # branch idx connecting bus to parent
    children_branches_of_bus: tuple[tuple[int, ...], ...]
    upstream_branches_of_bus: tuple[tuple[int, ...], ...]  # path from slack to bus


@dataclass(frozen=True)
class _BFSResult:
    converged: bool
    iterations: int
    max_mismatch_pu: float
    voltages: tuple[Complex3, ...]  # per bus idx, in Volts L-N
    branch_currents: tuple[Complex3, ...]  # per branch idx, parent -> child in Amps
    load_currents: tuple[Complex3, ...]  # per bus idx, drawn from bus in Amps
    eff_powers_va: tuple[Complex3, ...]  # per bus idx, effective complex load in VA
    max_kcl_err_a: float
    max_kvl_err_v: float
    max_kvl_err_pu: float


@dataclass(frozen=True)
class _InverterSpec:
    inverter_id: str
    bus_id: int
    bus_idx: int
    mode: str  # "phase_shifter" | "bess"
    s_max_phase_kva: float
    s_max_total_kva: float
    zero_net_active_power: bool
    balance_reactive: bool
    zero_net_reactive_power: bool
    p_net_target_kw: float
    p_net_min_kw: float
    p_net_max_kw: float
    energy_capacity_kwh: float | None
    soc_init_kwh: float | None
    soc_min_kwh: float | None
    soc_max_kwh: float | None
    eta_charge: float
    eta_discharge: float
    dt_hours: float


def _parse_zip(
    bus: Mapping[str, Any],
    z_key: str,
    i_key: str,
    p_key: str,
    default: tuple[float, float, float],
    bus_label: str,
) -> tuple[float, float, float]:
    has_any = z_key in bus or i_key in bus or p_key in bus
    if not has_any:
        return default
    z_f = _require_non_negative_float(bus.get(z_key, 0.0), f"{bus_label}.{z_key}")
    i_f = _require_non_negative_float(bus.get(i_key, 0.0), f"{bus_label}.{i_key}")
    p_f = _require_non_negative_float(bus.get(p_key, 0.0), f"{bus_label}.{p_key}")
    total = math.fsum((z_f, i_f, p_f))
    if abs(total - 1.0) > 1e-6:
        raise ValueError(
            f"{bus_label} ZIP fractions ({z_key}, {i_key}, {p_key}) must sum to 1.0, got {total}"
        )
    return (z_f, i_f, p_f)


def _branch_resistance_weight(z_abc: Complex3x3) -> float:
    """Compute positive effective resistance weight (R_0 + R_1) for a branch."""
    r_diag = math.fsum((z_abc[0][0].real, z_abc[1][1].real, z_abc[2][2].real)) / 3.0
    r_off = (
        math.fsum(
            (
                z_abc[0][1].real,
                z_abc[0][2].real,
                z_abc[1][0].real,
                z_abc[1][2].real,
                z_abc[2][0].real,
                z_abc[2][1].real,
            )
        )
        / 6.0
    )
    r1 = max(0.0, r_diag - r_off)
    r0 = max(0.0, r_diag + 2.0 * r_off)
    weight = r0 + r1
    return weight if weight > 1e-12 else 1.0


def _compile_network(network: Mapping[str, Any]) -> _CompiledNetwork:
    """Validate and compile radial 3-phase network dict into indexed immutable structure."""
    net = _require_mapping(network, "network")

    base_kv_ll = _require_positive_float(
        net.get("base_kv_ll", _DEFAULT_BASE_KV_LL), "base_kv_ll"
    )
    v_nom_ln_v = (base_kv_ll * 1000.0) / _SQRT3
    slack_bus_id = _require_int(
        net.get("slack_bus_id", _DEFAULT_SLACK_BUS_ID), "slack_bus_id"
    )
    slack_voltage_pu = _require_positive_float(
        net.get("slack_voltage_pu", _DEFAULT_SLACK_VOLTAGE_PU), "slack_voltage_pu"
    )
    v_min_pu = _require_positive_float(
        net.get("v_min_pu", _DEFAULT_V_MIN_PU), "v_min_pu"
    )
    v_max_pu = _require_positive_float(
        net.get("v_max_pu", _DEFAULT_V_MAX_PU), "v_max_pu"
    )
    if v_min_pu >= v_max_pu:
        raise ValueError(f"v_min_pu ({v_min_pu}) must be < v_max_pu ({v_max_pu})")
    vuf_limit_pct = _require_non_negative_float(
        net.get("vuf_limit_pct", _DEFAULT_VUF_LIMIT_PCT), "vuf_limit_pct"
    )
    tolerance_pu = _require_positive_float(
        net.get("tolerance_pu", _DEFAULT_TOLERANCE_PU), "tolerance_pu"
    )
    max_iterations = _require_int(
        net.get("max_iterations", _DEFAULT_MAX_ITERATIONS), "max_iterations"
    )
    if max_iterations < 1:
        raise ValueError(f"max_iterations must be >= 1, got {max_iterations}")

    default_phase_ampacity: float | None = None
    if net.get("default_phase_ampacity_a") is not None:
        default_phase_ampacity = _require_positive_float(
            net["default_phase_ampacity_a"], "default_phase_ampacity_a"
        )
    default_neutral_ampacity: float | None = None
    if net.get("default_neutral_ampacity_a") is not None:
        default_neutral_ampacity = _require_positive_float(
            net["default_neutral_ampacity_a"], "default_neutral_ampacity_a"
        )

    buses_raw = _require_sequence(net.get("buses"), "buses")
    if len(buses_raw) == 0:
        raise ValueError("buses must be non-empty")

    bus_specs: list[_BusSpec] = []
    bus_id_to_idx: dict[int, int] = {}
    for idx, b_raw in enumerate(buses_raw):
        b = _require_mapping(b_raw, f"buses[{idx}]")
        if "bus_id" not in b:
            raise ValueError(f"buses[{idx}] missing required 'bus_id'")
        bus_id = _require_int(b["bus_id"], f"buses[{idx}].bus_id")
        if bus_id in bus_id_to_idx:
            raise ValueError(f"Duplicate bus_id {bus_id}")
        label = f"bus[{bus_id}]"
        p_a = _require_finite_float(b.get("p_a_kw", 0.0), f"{label}.p_a_kw")
        p_b = _require_finite_float(b.get("p_b_kw", 0.0), f"{label}.p_b_kw")
        p_c = _require_finite_float(b.get("p_c_kw", 0.0), f"{label}.p_c_kw")
        q_a = _require_finite_float(b.get("q_a_kvar", 0.0), f"{label}.q_a_kvar")
        q_b = _require_finite_float(b.get("q_b_kvar", 0.0), f"{label}.q_b_kvar")
        q_c = _require_finite_float(b.get("q_c_kvar", 0.0), f"{label}.q_c_kvar")

        zip_p = _parse_zip(b, "zip_z", "zip_i", "zip_p", (0.0, 0.0, 1.0), label)
        zip_q = _parse_zip(b, "zip_q_z", "zip_q_i", "zip_q_p", zip_p, label)

        g_a = _require_non_negative_float(
            b.get("g_shunt_a_s", 0.0), f"{label}.g_shunt_a_s"
        )
        b_a = _require_finite_float(b.get("b_shunt_a_s", 0.0), f"{label}.b_shunt_a_s")
        g_b = _require_non_negative_float(
            b.get("g_shunt_b_s", 0.0), f"{label}.g_shunt_b_s"
        )
        b_b = _require_finite_float(b.get("b_shunt_b_s", 0.0), f"{label}.b_shunt_b_s")
        g_c = _require_non_negative_float(
            b.get("g_shunt_c_s", 0.0), f"{label}.g_shunt_c_s"
        )
        b_c = _require_finite_float(b.get("b_shunt_c_s", 0.0), f"{label}.b_shunt_c_s")

        bus_id_to_idx[bus_id] = idx
        bus_specs.append(
            _BusSpec(
                bus_id=bus_id,
                p_kw=(p_a, p_b, p_c),
                q_kvar=(q_a, q_b, q_c),
                zip_p=zip_p,
                zip_q=zip_q,
                y_shunt_s=(complex(g_a, b_a), complex(g_b, b_b), complex(g_c, b_c)),
            )
        )

    if slack_bus_id not in bus_id_to_idx:
        raise ValueError(f"slack_bus_id {slack_bus_id} not found in buses")
    slack_idx = bus_id_to_idx[slack_bus_id]

    branches_raw = _require_sequence(net.get("branches", []), "branches")
    n_buses = len(bus_specs)

    # First pass: parse branches and build adjacency list for radial tree validation
    parsed_raw: list[
        tuple[str, int, int, Complex3x3, float | None, float | None, float]
    ] = []
    seen_pairs: set[tuple[int, int]] = set()
    seen_branch_ids: set[str] = set()
    adj: list[list[tuple[int, int]]] = [[] for _ in range(n_buses)]

    for br_idx, br_raw in enumerate(branches_raw):
        br = _require_mapping(br_raw, f"branches[{br_idx}]")
        if "from_bus" not in br or "to_bus" not in br:
            raise ValueError(f"branches[{br_idx}] must specify 'from_bus' and 'to_bus'")
        from_id = _require_int(br["from_bus"], f"branches[{br_idx}].from_bus")
        to_id = _require_int(br["to_bus"], f"branches[{br_idx}].to_bus")
        if from_id not in bus_id_to_idx:
            raise ValueError(
                f"branches[{br_idx}].from_bus {from_id} not found in buses"
            )
        if to_id not in bus_id_to_idx:
            raise ValueError(f"branches[{br_idx}].to_bus {to_id} not found in buses")
        if from_id == to_id:
            raise ValueError(f"branches[{br_idx}] is a self-loop on bus {from_id}")

        from_idx = bus_id_to_idx[from_id]
        to_idx = bus_id_to_idx[to_id]
        edge_key = (min(from_idx, to_idx), max(from_idx, to_idx))
        if edge_key in seen_pairs:
            raise ValueError(
                f"Duplicate/parallel branch between buses {from_id} and {to_id} (cycle detected)"
            )
        seen_pairs.add(edge_key)

        raw_id = br.get("branch_id")
        if raw_id is None:
            branch_id = f"{from_id}-{to_id}"
        else:
            branch_id = str(raw_id)
            if not branch_id:
                raise ValueError(f"branches[{br_idx}].branch_id must be non-empty")
        if branch_id in seen_branch_ids:
            raise ValueError(f"Duplicate branch_id {branch_id!r}")
        seen_branch_ids.add(branch_id)

        z_abc = build_phase_impedance_matrix(br)
        p_amp: float | None = default_phase_ampacity
        if br.get("phase_ampacity_a") is not None:
            p_amp = _require_positive_float(
                br["phase_ampacity_a"], f"branches[{br_idx}].phase_ampacity_a"
            )
        n_amp: float | None = default_neutral_ampacity
        if br.get("neutral_ampacity_a") is not None:
            n_amp = _require_positive_float(
                br["neutral_ampacity_a"], f"branches[{br_idx}].neutral_ampacity_a"
            )
        elif p_amp is not None and default_neutral_ampacity is None:
            n_amp = p_amp

        r_weight = _branch_resistance_weight(z_abc)
        parsed_raw.append((branch_id, from_idx, to_idx, z_abc, p_amp, n_amp, r_weight))
        adj[from_idx].append((to_idx, br_idx))
        adj[to_idx].append((from_idx, br_idx))

    # BFS from slack to validate radial tree (connected & acyclic) and orient branches
    visited = [False] * n_buses
    visited[slack_idx] = True
    parent_bus: list[int | None] = [None] * n_buses
    parent_branch_of_bus: list[int | None] = [None] * n_buses
    children_branches_list: list[list[int]] = [[] for _ in range(n_buses)]
    bfs_order: list[int] = [slack_idx]
    queue: deque[int] = deque([slack_idx])

    while queue:
        u = queue.popleft()
        for v, br_idx in adj[u]:
            if not visited[v]:
                visited[v] = True
                parent_bus[v] = u
                parent_branch_of_bus[v] = br_idx
                children_branches_list[u].append(br_idx)
                bfs_order.append(v)
                queue.append(v)
            elif parent_bus[u] != v:
                raise ValueError(
                    "Cycle detected in network graph; radial BFS requires a tree topology"
                )

    if len(bfs_order) != n_buses:
        unreachable = [bus_specs[i].bus_id for i in range(n_buses) if not visited[i]]
        raise ValueError(
            f"Disconnected network: buses {unreachable} are unreachable from slack bus {slack_bus_id}"
        )
    if len(parsed_raw) != n_buses - 1:
        raise ValueError(
            f"Network must be a radial tree with {n_buses - 1} branches, got {len(parsed_raw)}"
        )

    branch_specs: list[_BranchSpec] = []
    for br_idx, (
        branch_id,
        from_idx,
        to_idx,
        z_abc,
        p_amp,
        n_amp,
        r_weight,
    ) in enumerate(parsed_raw):
        if parent_bus[to_idx] == from_idx:
            p_idx, c_idx, sign = from_idx, to_idx, 1.0
        else:
            p_idx, c_idx, sign = to_idx, from_idx, -1.0
        branch_specs.append(
            _BranchSpec(
                branch_id=branch_id,
                from_idx=from_idx,
                to_idx=to_idx,
                parent_idx=p_idx,
                child_idx=c_idx,
                sign=sign,
                z_abc=z_abc,
                phase_ampacity_a=p_amp,
                neutral_ampacity_a=n_amp,
                r_weight=r_weight,
            )
        )

    # Precompute upstream path branches from slack to every bus
    upstream_paths: list[tuple[int, ...]] = [() for _ in range(n_buses)]
    for u in bfs_order:
        if u == slack_idx:
            upstream_paths[u] = ()
        else:
            p_u = parent_bus[u]
            p_br = parent_branch_of_bus[u]
            assert p_u is not None and p_br is not None
            upstream_paths[u] = (*upstream_paths[p_u], p_br)

    return _CompiledNetwork(
        base_kv_ll=base_kv_ll,
        v_nom_ln_v=v_nom_ln_v,
        slack_bus_id=slack_bus_id,
        slack_idx=slack_idx,
        slack_voltage_pu=slack_voltage_pu,
        v_min_pu=v_min_pu,
        v_max_pu=v_max_pu,
        vuf_limit_pct=vuf_limit_pct,
        tolerance_pu=tolerance_pu,
        max_iterations=max_iterations,
        buses=tuple(bus_specs),
        bus_id_to_idx=bus_id_to_idx,
        branches=tuple(branch_specs),
        bfs_order=tuple(bfs_order),
        parent_branch_of_bus=tuple(parent_branch_of_bus),
        children_branches_of_bus=tuple(tuple(c) for c in children_branches_list),
        upstream_branches_of_bus=tuple(upstream_paths),
    )


# ---------------------------------------------------------------------------
# Radial Three-Phase 4-Wire Backward/Forward Sweep (BFS) Core Solver
# ---------------------------------------------------------------------------
def _compute_nodal_currents_and_powers(
    net: _CompiledNetwork,
    voltages: Sequence[Complex3],
    p_kw_override: Sequence[tuple[float, float, float]] | None,
    q_kvar_override: Sequence[tuple[float, float, float]] | None,
    const_p_inj_kw: Sequence[tuple[float, float, float]] | None = None,
    const_q_inj_kvar: Sequence[tuple[float, float, float]] | None = None,
) -> tuple[list[Complex3], list[Complex3], bool]:
    """Compute nodal load+shunt-inverter currents (A) and effective complex powers (VA).

    ZIP voltage-dependence applies only to native bus loads; constant-power
    injections (``const_p_inj_kw``, ``const_q_inj_kvar`` — e.g. PV generation and
    controllable inverters) are subtracted directly from net nodal demand.
    """
    v_nom = net.v_nom_ln_v
    min_v_abs = 1e-6 * v_nom
    load_currents: list[Complex3] = []
    eff_powers_va: list[Complex3] = []

    for idx, bus in enumerate(net.buses):
        v_abc = voltages[idx]
        p_nom = bus.p_kw if p_kw_override is None else p_kw_override[idx]
        q_nom = bus.q_kvar if q_kvar_override is None else q_kvar_override[idx]
        p_inj = (0.0, 0.0, 0.0) if const_p_inj_kw is None else const_p_inj_kw[idx]
        q_inj = (0.0, 0.0, 0.0) if const_q_inj_kvar is None else const_q_inj_kvar[idx]
        zp, ip, pp = bus.zip_p
        zq, iq, pq = bus.zip_q
        y_sh = bus.y_shunt_s

        i_list: list[complex] = []
        s_list: list[complex] = []
        for ph in range(3):
            v_ph = v_abc[ph]
            v_mag = abs(v_ph)
            if not math.isfinite(v_mag) or v_mag < min_v_abs or v_mag > 10.0 * v_nom:
                return ([], [], False)
            v_pu = v_mag / v_nom
            p_load_va = (
                p_nom[ph] * 1000.0 * math.fsum((zp * v_pu * v_pu, ip * v_pu, pp))
            )
            q_load_va = (
                q_nom[ph] * 1000.0 * math.fsum((zq * v_pu * v_pu, iq * v_pu, pq))
            )
            p_eff_va = math.fsum((p_load_va, -p_inj[ph] * 1000.0))
            q_eff_va = math.fsum((q_load_va, -q_inj[ph] * 1000.0))
            s_load_va = complex(p_eff_va, q_eff_va)
            i_load = (s_load_va / v_ph).conjugate()
            y_ph = y_sh[ph]
            if y_ph != 0.0j:
                i_shunt = y_ph * v_ph
                s_shunt = v_ph * i_shunt.conjugate()
                i_total = complex(
                    math.fsum((i_load.real, i_shunt.real)),
                    math.fsum((i_load.imag, i_shunt.imag)),
                )
                s_total = complex(
                    math.fsum((s_load_va.real, s_shunt.real)),
                    math.fsum((s_load_va.imag, s_shunt.imag)),
                )
            else:
                i_total = i_load
                s_total = s_load_va
            i_list.append(i_total)
            s_list.append(s_total)
        load_currents.append((i_list[0], i_list[1], i_list[2]))
        eff_powers_va.append((s_list[0], s_list[1], s_list[2]))

    return (load_currents, eff_powers_va, True)


def _backward_sweep(
    net: _CompiledNetwork,
    load_currents: Sequence[Complex3],
) -> list[Complex3]:
    """Sum branch phase currents from leaves to root (parent -> child orientation)."""
    n_branches = len(net.branches)
    branch_currents: list[Complex3] = [(0.0j, 0.0j, 0.0j)] * n_branches

    for u in reversed(net.bfs_order):
        p_br = net.parent_branch_of_bus[u]
        if p_br is None:
            continue
        child_brs = net.children_branches_of_bus[u]
        i_u = load_currents[u]
        if not child_brs:
            branch_currents[p_br] = i_u
        else:
            i_a = _csum([i_u[0], *(branch_currents[cb][0] for cb in child_brs)])
            i_b = _csum([i_u[1], *(branch_currents[cb][1] for cb in child_brs)])
            i_c = _csum([i_u[2], *(branch_currents[cb][2] for cb in child_brs)])
            branch_currents[p_br] = (i_a, i_b, i_c)
    return branch_currents


def _solve_bfs_core(
    net: _CompiledNetwork,
    p_kw_override: Sequence[tuple[float, float, float]] | None = None,
    q_kvar_override: Sequence[tuple[float, float, float]] | None = None,
    init_voltages: Sequence[Complex3] | None = None,
    const_p_inj_kw: Sequence[tuple[float, float, float]] | None = None,
    const_q_inj_kvar: Sequence[tuple[float, float, float]] | None = None,
) -> _BFSResult:
    """Run exact three-phase 4-wire radial BFS power flow on a compiled network."""
    n_buses = len(net.buses)
    v_nom = net.v_nom_ln_v
    v_slack = _balanced_slack_phasors(net.slack_voltage_pu * v_nom)

    if init_voltages is not None and len(init_voltages) == n_buses:
        voltages: list[Complex3] = list(init_voltages)
        voltages[net.slack_idx] = v_slack
    else:
        voltages = [v_slack] * n_buses

    converged = False
    iterations = 0
    max_mismatch_pu = math.inf
    load_currents: list[Complex3] = [(0.0j, 0.0j, 0.0j)] * n_buses
    eff_powers_va: list[Complex3] = [(0.0j, 0.0j, 0.0j)] * n_buses
    branch_currents: list[Complex3] = [(0.0j, 0.0j, 0.0j)] * len(net.branches)

    for it in range(1, net.max_iterations + 1):
        iterations = it
        lc, ep, ok = _compute_nodal_currents_and_powers(
            net,
            voltages,
            p_kw_override,
            q_kvar_override,
            const_p_inj_kw=const_p_inj_kw,
            const_q_inj_kvar=const_q_inj_kvar,
        )
        if not ok:
            converged = False
            max_mismatch_pu = math.inf
            break
        load_currents = lc
        eff_powers_va = ep
        branch_currents = _backward_sweep(net, load_currents)

        # Forward sweep: root to leaves
        new_voltages: list[Complex3] = list(voltages)
        new_voltages[net.slack_idx] = v_slack
        max_diff = 0.0
        for u in net.bfs_order:
            p_br = net.parent_branch_of_bus[u]
            if p_br is None:
                continue
            br = net.branches[p_br]
            v_parent = new_voltages[br.parent_idx]
            dv = _mat3_vec3(br.z_abc, branch_currents[p_br])
            v_new = (
                v_parent[0] - dv[0],
                v_parent[1] - dv[1],
                v_parent[2] - dv[2],
            )
            v_old = voltages[u]
            for ph in range(3):
                diff = abs(v_new[ph] - v_old[ph])
                if not math.isfinite(diff):
                    max_diff = math.inf
                elif diff > max_diff:
                    max_diff = diff
            new_voltages[u] = v_new

        voltages = new_voltages
        max_mismatch_pu = max_diff / v_nom if math.isfinite(max_diff) else math.inf
        if not math.isfinite(max_mismatch_pu):
            converged = False
            break
        if max_mismatch_pu < net.tolerance_pu:
            converged = True
            break

    # Final exact recomputation of nodal & branch currents at converged voltages
    # so KCL & power conservation hold to machine precision.
    if converged:
        lc_f, ep_f, ok_f = _compute_nodal_currents_and_powers(
            net,
            voltages,
            p_kw_override,
            q_kvar_override,
            const_p_inj_kw=const_p_inj_kw,
            const_q_inj_kvar=const_q_inj_kvar,
        )
        if ok_f:
            load_currents = lc_f
            eff_powers_va = ep_f
            branch_currents = _backward_sweep(net, load_currents)
        else:
            converged = False

    # Compute exact KCL & KVL residuals
    max_kcl_err_a = 0.0
    max_kvl_err_v = 0.0
    if converged:
        for u in range(n_buses):
            if u == net.slack_idx:
                continue
            p_br = net.parent_branch_of_bus[u]
            assert p_br is not None
            i_in = branch_currents[p_br]
            child_brs = net.children_branches_of_bus[u]
            i_ld = load_currents[u]
            for ph in range(3):
                i_out = _csum([branch_currents[cb][ph] for cb in child_brs])
                err = abs(i_in[ph] - i_out - i_ld[ph])
                if err > max_kcl_err_a:
                    max_kcl_err_a = err

        for br_idx, br in enumerate(net.branches):
            v_p = voltages[br.parent_idx]
            v_c = voltages[br.child_idx]
            dv_expected = _mat3_vec3(br.z_abc, branch_currents[br_idx])
            for ph in range(3):
                err_v = abs((v_p[ph] - v_c[ph]) - dv_expected[ph])
                if err_v > max_kvl_err_v:
                    max_kvl_err_v = err_v
    else:
        max_kcl_err_a = math.inf
        max_kvl_err_v = math.inf

    max_kvl_err_pu = max_kvl_err_v / v_nom if math.isfinite(max_kvl_err_v) else math.inf

    return _BFSResult(
        converged=converged,
        iterations=iterations,
        max_mismatch_pu=max_mismatch_pu,
        voltages=tuple(voltages),
        branch_currents=tuple(branch_currents),
        load_currents=tuple(load_currents),
        eff_powers_va=tuple(eff_powers_va),
        max_kcl_err_a=max_kcl_err_a,
        max_kvl_err_v=max_kvl_err_v,
        max_kvl_err_pu=max_kvl_err_pu,
    )


def _compute_pf_metrics_compact(
    net: _CompiledNetwork,
    res: _BFSResult,
) -> dict[str, Any]:
    """Compute exact summary metrics without allocating per-bus/branch nested dicts."""
    v_nom = net.v_nom_ln_v
    # Slack injection: load at slack + sum of currents leaving slack
    v_slack = res.voltages[net.slack_idx]
    slack_children = net.children_branches_of_bus[net.slack_idx]
    i_slack_list: list[complex] = []
    s_slack_list: list[complex] = []
    for ph in range(3):
        i_ph = _csum(
            [
                res.load_currents[net.slack_idx][ph],
                *(res.branch_currents[cb][ph] for cb in slack_children),
            ]
        )
        i_slack_list.append(i_ph)
        s_slack_list.append((v_slack[ph] * i_ph.conjugate()) / 1000.0)

    slack_p_kw = math.fsum(s.real for s in s_slack_list)
    slack_q_kvar = math.fsum(s.imag for s in s_slack_list)

    total_load_p_kw = (
        math.fsum(ep[ph].real for ep in res.eff_powers_va for ph in range(3)) / 1000.0
    )
    total_load_q_kvar = (
        math.fsum(ep[ph].imag for ep in res.eff_powers_va for ph in range(3)) / 1000.0
    )

    branch_loss_p_list: list[float] = []
    branch_loss_q_list: list[float] = []
    max_neutral_a = 0.0
    max_neutral_br_id: str | None = None
    max_phase_a = 0.0
    phase_overload_ids: list[str] = []
    neutral_overload_ids: list[str] = []

    for br_idx, br in enumerate(net.branches):
        v_p = res.voltages[br.parent_idx]
        v_c = res.voltages[br.child_idx]
        i_br = res.branch_currents[br_idx]
        s_loss_phases = [
            ((v_p[ph] - v_c[ph]) * i_br[ph].conjugate()) / 1000.0 for ph in range(3)
        ]
        branch_loss_p_list.append(math.fsum(s.real for s in s_loss_phases))
        branch_loss_q_list.append(math.fsum(s.imag for s in s_loss_phases))

        i_mags = (abs(i_br[0]), abs(i_br[1]), abs(i_br[2]))
        br_max_i = max(i_mags)
        if br_max_i > max_phase_a:
            max_phase_a = br_max_i

        i_n = -_csum(i_br)
        i_n_mag = abs(i_n)
        if i_n_mag >= max_neutral_a:
            if i_n_mag > max_neutral_a or max_neutral_br_id is None:
                max_neutral_a = i_n_mag
                max_neutral_br_id = br.branch_id

        if br.phase_ampacity_a is not None and br_max_i > br.phase_ampacity_a + 1e-12:
            phase_overload_ids.append(br.branch_id)
        if (
            br.neutral_ampacity_a is not None
            and i_n_mag > br.neutral_ampacity_a + 1e-12
        ):
            neutral_overload_ids.append(br.branch_id)

    total_loss_p_kw = math.fsum(branch_loss_p_list)
    total_loss_q_kvar = math.fsum(branch_loss_q_list)

    max_vuf_pct = 0.0
    max_vuf_bus_id = net.slack_bus_id
    max_vuf0_pct = 0.0
    min_v_pu = math.inf
    max_v_pu = 0.0
    v_violation_ids: list[int] = []
    vuf_violation_ids: list[int] = []

    for idx, bus in enumerate(net.buses):
        v_abc = res.voltages[idx]
        v_pus = (abs(v_abc[0]) / v_nom, abs(v_abc[1]) / v_nom, abs(v_abc[2]) / v_nom)
        bus_min_v = min(v_pus)
        bus_max_v = max(v_pus)
        if bus_min_v < min_v_pu:
            min_v_pu = bus_min_v
        if bus_max_v > max_v_pu:
            max_v_pu = bus_max_v
        if bus_min_v < net.v_min_pu - 1e-12 or bus_max_v > net.v_max_pu + 1e-12:
            v_violation_ids.append(bus.bus_id)

        v0 = _csum(v_abc) / 3.0
        v1 = _csum((v_abc[0], _ALPHA * v_abc[1], _ALPHA2 * v_abc[2])) / 3.0
        v2 = _csum((v_abc[0], _ALPHA2 * v_abc[1], _ALPHA * v_abc[2])) / 3.0
        v1_mag = abs(v1)
        vuf = (abs(v2) / v1_mag) * 100.0 if v1_mag > 0.0 else 0.0
        vuf0 = (abs(v0) / v1_mag) * 100.0 if v1_mag > 0.0 else 0.0
        if vuf > max_vuf_pct:
            max_vuf_pct = vuf
            max_vuf_bus_id = bus.bus_id
        if vuf0 > max_vuf0_pct:
            max_vuf0_pct = vuf0
        if vuf > net.vuf_limit_pct + 1e-12:
            vuf_violation_ids.append(bus.bus_id)

    i_slack_mags = (abs(i_slack_list[0]), abs(i_slack_list[1]), abs(i_slack_list[2]))
    mean_i_slack = math.fsum(i_slack_mags) / 3.0
    if mean_i_slack > 1e-12:
        imbalance_index = (
            (max(i_slack_mags) - min(i_slack_mags)) / mean_i_slack
        ) * 100.0
    else:
        imbalance_index = 0.0

    p_bal_err = abs(math.fsum((slack_p_kw, -total_load_p_kw, -total_loss_p_kw)))
    q_bal_err = abs(math.fsum((slack_q_kvar, -total_load_q_kvar, -total_loss_q_kvar)))

    denom_p = abs(slack_p_kw)
    loss_pct = (total_loss_p_kw / denom_p) * 100.0 if denom_p > 1e-12 else 0.0

    voltage_compliant = len(v_violation_ids) == 0
    vuf_compliant = len(vuf_violation_ids) == 0
    thermal_compliant = len(phase_overload_ids) == 0 and len(neutral_overload_ids) == 0

    return {
        "slack_p_kw": slack_p_kw,
        "slack_q_kvar": slack_q_kvar,
        "slack_p_phase_kw": {
            "a": s_slack_list[0].real,
            "b": s_slack_list[1].real,
            "c": s_slack_list[2].real,
        },
        "slack_q_phase_kvar": {
            "a": s_slack_list[0].imag,
            "b": s_slack_list[1].imag,
            "c": s_slack_list[2].imag,
        },
        "total_load_p_kw": total_load_p_kw,
        "total_load_q_kvar": total_load_q_kvar,
        "total_loss_p_kw": total_loss_p_kw,
        "total_loss_q_kvar": total_loss_q_kvar,
        "loss_pct": loss_pct,
        "power_balance_error_kw": p_bal_err,
        "power_balance_error_kvar": q_bal_err,
        "max_vuf_pct": max_vuf_pct,
        "max_vuf_bus_id": max_vuf_bus_id,
        "max_vuf0_pct": max_vuf0_pct,
        "min_voltage_pu": min_v_pu,
        "max_voltage_pu": max_v_pu,
        "max_neutral_current_a": max_neutral_a,
        "max_neutral_current_branch_id": max_neutral_br_id,
        "max_phase_current_a": max_phase_a,
        "feeder_phase_load_imbalance_index": imbalance_index,
        "voltage_violation_bus_ids": v_violation_ids,
        "vuf_violation_bus_ids": vuf_violation_ids,
        "phase_overload_branch_ids": phase_overload_ids,
        "neutral_overload_branch_ids": neutral_overload_ids,
        "voltage_compliant": voltage_compliant,
        "vuf_compliant": vuf_compliant,
        "thermal_compliant": thermal_compliant,
        "en_50160_compliant": voltage_compliant and vuf_compliant and thermal_compliant,
    }


def _format_pf_result(net: _CompiledNetwork, res: _BFSResult) -> dict[str, Any]:
    """Build full JSON-friendly power flow result dictionary from compiled solver output."""
    v_nom = net.v_nom_ln_v
    if not res.converged:
        return {
            "converged": False,
            "iterations": res.iterations,
            "max_mismatch_pu": (
                res.max_mismatch_pu if math.isfinite(res.max_mismatch_pu) else None
            ),
            "base_kv_ll": net.base_kv_ll,
            "v_nom_ln_v": v_nom,
            "slack_bus_id": net.slack_bus_id,
            "slack_voltage_pu": net.slack_voltage_pu,
            "residuals": {
                "max_kcl_err_a": (
                    res.max_kcl_err_a if math.isfinite(res.max_kcl_err_a) else None
                ),
                "max_kvl_err_v": (
                    res.max_kvl_err_v if math.isfinite(res.max_kvl_err_v) else None
                ),
                "max_kvl_err_pu": (
                    res.max_kvl_err_pu if math.isfinite(res.max_kvl_err_pu) else None
                ),
                "power_balance_error_kw": None,
                "power_balance_error_kvar": None,
            },
            "summary": {
                "en_50160_compliant": False,
            },
            "buses": {},
            "branches": [],
        }

    compact = _compute_pf_metrics_compact(net, res)
    p_bal_err = compact.pop("power_balance_error_kw")
    q_bal_err = compact.pop("power_balance_error_kvar")

    buses_out: dict[int, dict[str, Any]] = {}
    for idx, bus in enumerate(net.buses):
        v_abc = res.voltages[idx]
        ep = res.eff_powers_va[idx]
        sym = compute_symmetrical_components(
            v_abc[0], v_abc[1], v_abc[2], vuf_limit_pct=net.vuf_limit_pct
        )
        v_pus = (abs(v_abc[0]) / v_nom, abs(v_abc[1]) / v_nom, abs(v_abc[2]) / v_nom)
        v_ok = min(v_pus) >= net.v_min_pu - 1e-12 and max(v_pus) <= net.v_max_pu + 1e-12
        vuf_ok = bool(sym["en_50160_vuf_compliant"])
        bus_entry: dict[str, Any] = {
            "bus_id": bus.bus_id,
            "symmetrical": sym,
            "vuf_pct": sym["vuf_pct"],
            "vuf0_pct": sym["vuf0_pct"],
            "voltage_compliant": v_ok,
            "vuf_compliant": vuf_ok,
            "en_50160_compliant": v_ok and vuf_ok,
        }
        for ph_i, ph_name in enumerate(_PHASES):
            v_ph = v_abc[ph_i]
            v_mag = abs(v_ph)
            bus_entry[f"v_{ph_name}_real_v"] = v_ph.real
            bus_entry[f"v_{ph_name}_imag_v"] = v_ph.imag
            bus_entry[f"v_{ph_name}_mag_v"] = v_mag
            bus_entry[f"v_{ph_name}_angle_deg"] = _angle_deg(v_ph)
            bus_entry[f"v_{ph_name}_pu"] = v_mag / v_nom
            bus_entry[f"p_eff_{ph_name}_kw"] = ep[ph_i].real / 1000.0
            bus_entry[f"q_eff_{ph_name}_kvar"] = ep[ph_i].imag / 1000.0
        buses_out[bus.bus_id] = bus_entry

    branches_out: list[dict[str, Any]] = []
    for br_idx, br in enumerate(net.branches):
        v_p = res.voltages[br.parent_idx]
        v_c = res.voltages[br.child_idx]
        i_p2c = res.branch_currents[br_idx]
        # Report currents in user-declared from_bus -> to_bus direction
        i_decl: Complex3 = (
            i_p2c[0] * br.sign,
            i_p2c[1] * br.sign,
            i_p2c[2] * br.sign,
        )
        i_n = -_csum(i_decl)
        i_n_mag = abs(i_n)
        s_loss_phases = [
            ((v_p[ph] - v_c[ph]) * i_p2c[ph].conjugate()) / 1000.0 for ph in range(3)
        ]
        p_loss_kw = math.fsum(s.real for s in s_loss_phases)
        q_loss_kvar = math.fsum(s.imag for s in s_loss_phases)
        max_ph_i = max(abs(i_decl[0]), abs(i_decl[1]), abs(i_decl[2]))

        p_load_pct = (
            (max_ph_i / br.phase_ampacity_a) * 100.0
            if br.phase_ampacity_a is not None
            else None
        )
        n_load_pct = (
            (i_n_mag / br.neutral_ampacity_a) * 100.0
            if br.neutral_ampacity_a is not None
            else None
        )
        p_over = (
            br.phase_ampacity_a is not None and max_ph_i > br.phase_ampacity_a + 1e-12
        )
        n_over = (
            br.neutral_ampacity_a is not None
            and i_n_mag > br.neutral_ampacity_a + 1e-12
        )

        br_entry: dict[str, Any] = {
            "branch_id": br.branch_id,
            "from_bus": net.buses[br.from_idx].bus_id,
            "to_bus": net.buses[br.to_idx].bus_id,
            "i_n_real_a": i_n.real,
            "i_n_imag_a": i_n.imag,
            "i_n_mag_a": i_n_mag,
            "i_n_angle_deg": _angle_deg(i_n),
            "p_loss_kw": p_loss_kw,
            "q_loss_kvar": q_loss_kvar,
            "p_loss_phase_kw": {
                "a": s_loss_phases[0].real,
                "b": s_loss_phases[1].real,
                "c": s_loss_phases[2].real,
            },
            "max_phase_current_a": max_ph_i,
            "phase_ampacity_a": br.phase_ampacity_a,
            "neutral_ampacity_a": br.neutral_ampacity_a,
            "phase_loading_pct": p_load_pct,
            "neutral_loading_pct": n_load_pct,
            "phase_overloaded": p_over,
            "neutral_overloaded": n_over,
        }
        for ph_i, ph_name in enumerate(_PHASES):
            iph = i_decl[ph_i]
            br_entry[f"i_{ph_name}_real_a"] = iph.real
            br_entry[f"i_{ph_name}_imag_a"] = iph.imag
            br_entry[f"i_{ph_name}_mag_a"] = abs(iph)
            br_entry[f"i_{ph_name}_angle_deg"] = _angle_deg(iph)
        branches_out.append(br_entry)

    return {
        "converged": True,
        "iterations": res.iterations,
        "max_mismatch_pu": res.max_mismatch_pu,
        "base_kv_ll": net.base_kv_ll,
        "v_nom_ln_v": v_nom,
        "slack_bus_id": net.slack_bus_id,
        "slack_voltage_pu": net.slack_voltage_pu,
        "residuals": {
            "max_kcl_err_a": res.max_kcl_err_a,
            "max_kvl_err_v": res.max_kvl_err_v,
            "max_kvl_err_pu": res.max_kvl_err_pu,
            "power_balance_error_kw": p_bal_err,
            "power_balance_error_kvar": q_bal_err,
        },
        "summary": compact,
        "buses": buses_out,
        "branches": branches_out,
    }


def solve_three_phase_power_flow(network: Mapping[str, Any]) -> dict[str, Any]:
    """Solve exact three-phase four-wire radial AC power flow via Backward/Forward Sweep.

    Args:
        network: Dict specifying ``buses``, ``branches``, and optional base/limit
            parameters (``base_kv_ll``, ``slack_bus_id``, ``slack_voltage_pu``,
            ``v_min_pu``, ``v_max_pu``, ``vuf_limit_pct``, ``tolerance_pu``,
            ``max_iterations``).

    Returns:
        JSON-friendly dict with convergence status, KCL/KVL & power-balance residuals,
        feeder summary, per-bus voltages & symmetrical components, and per-branch
        phase/neutral currents & active/reactive losses.
    """
    compiled = _compile_network(network)
    res = _solve_bfs_core(compiled)
    return _format_pf_result(compiled, res)


# ---------------------------------------------------------------------------
# Active Phase-Balancing 3-Phase Inverter / BESS Dispatch
# ---------------------------------------------------------------------------
def _compile_inverters(
    net: _CompiledNetwork,
    inverters_raw: Sequence[Mapping[str, Any]],
    default_dt_hours: float = _DEFAULT_DT_HOURS,
) -> tuple[_InverterSpec, ...]:
    seq = _require_sequence(inverters_raw, "inverters")
    specs: list[_InverterSpec] = []
    seen_ids: set[str] = set()

    for idx, inv_raw in enumerate(seq):
        inv = _require_mapping(inv_raw, f"inverters[{idx}]")
        if "bus_id" not in inv:
            raise ValueError(f"inverters[{idx}] missing required 'bus_id'")
        bus_id = _require_int(inv["bus_id"], f"inverters[{idx}].bus_id")
        if bus_id not in net.bus_id_to_idx:
            raise ValueError(f"inverters[{idx}].bus_id {bus_id} not found in network")
        bus_idx = net.bus_id_to_idx[bus_id]
        if bus_idx == net.slack_idx:
            raise ValueError(
                f"inverters[{idx}] cannot be placed on slack bus {net.slack_bus_id}"
            )

        raw_id = inv.get("inverter_id")
        inv_id = f"inv_{idx}_bus_{bus_id}" if raw_id is None else str(raw_id)
        if not inv_id:
            raise ValueError(f"inverters[{idx}].inverter_id must be non-empty")
        if inv_id in seen_ids:
            raise ValueError(f"Duplicate inverter_id {inv_id!r}")
        seen_ids.add(inv_id)

        s_max_phase = _require_positive_float(
            inv.get("s_max_phase_kva"), f"inverters[{idx}].s_max_phase_kva"
        )
        s_max_total = _require_positive_float(
            inv.get("s_max_total_kva", 3.0 * s_max_phase),
            f"inverters[{idx}].s_max_total_kva",
        )
        if s_max_total > 3.0 * s_max_phase + 1e-12:
            s_max_total = 3.0 * s_max_phase

        mode = str(inv.get("mode", "phase_shifter"))
        if mode not in ("phase_shifter", "bess"):
            raise ValueError(
                f"inverters[{idx}].mode must be 'phase_shifter' or 'bess', got {mode!r}"
            )

        default_zero_net = mode == "phase_shifter"
        if "zero_net_active_power" in inv:
            zero_net_p = _require_bool(
                inv["zero_net_active_power"], f"inverters[{idx}].zero_net_active_power"
            )
        else:
            zero_net_p = default_zero_net

        balance_q = _require_bool(
            inv.get("balance_reactive", True), f"inverters[{idx}].balance_reactive"
        )
        zero_net_q = _require_bool(
            inv.get("zero_net_reactive_power", True),
            f"inverters[{idx}].zero_net_reactive_power",
        )

        p_net_target = _require_finite_float(
            inv.get("p_net_target_kw", 0.0), f"inverters[{idx}].p_net_target_kw"
        )
        if zero_net_p and abs(p_net_target) > 1e-12:
            raise ValueError(
                f"inverters[{idx}] has zero_net_active_power=True but non-zero p_net_target_kw={p_net_target}"
            )

        p_net_min = (
            -s_max_total
            if inv.get("p_net_min_kw") is None
            else _require_finite_float(
                inv["p_net_min_kw"], f"inverters[{idx}].p_net_min_kw"
            )
        )
        p_net_max = (
            s_max_total
            if inv.get("p_net_max_kw") is None
            else _require_finite_float(
                inv["p_net_max_kw"], f"inverters[{idx}].p_net_max_kw"
            )
        )
        if p_net_min > p_net_max:
            raise ValueError(
                f"inverters[{idx}].p_net_min_kw ({p_net_min}) must be <= p_net_max_kw ({p_net_max})"
            )

        dt_hours = _require_positive_float(
            inv.get("dt_hours", default_dt_hours), f"inverters[{idx}].dt_hours"
        )
        eta_c = _require_positive_float(
            inv.get("eta_charge", _DEFAULT_ETA_CHARGE), f"inverters[{idx}].eta_charge"
        )
        eta_d = _require_positive_float(
            inv.get("eta_discharge", _DEFAULT_ETA_DISCHARGE),
            f"inverters[{idx}].eta_discharge",
        )
        if eta_c > 1.0 or eta_d > 1.0:
            raise ValueError(
                f"inverters[{idx}] efficiencies must be in (0, 1], got eta_charge={eta_c}, eta_discharge={eta_d}"
            )

        e_cap: float | None = None
        soc_init: float | None = None
        soc_min: float | None = None
        soc_max: float | None = None
        if inv.get("energy_capacity_kwh") is not None:
            e_cap = _require_positive_float(
                inv["energy_capacity_kwh"], f"inverters[{idx}].energy_capacity_kwh"
            )
            soc_min = (
                0.1 * e_cap
                if inv.get("soc_min_kwh") is None
                else _require_non_negative_float(
                    inv["soc_min_kwh"], f"inverters[{idx}].soc_min_kwh"
                )
            )
            soc_max = (
                0.9 * e_cap
                if inv.get("soc_max_kwh") is None
                else _require_non_negative_float(
                    inv["soc_max_kwh"], f"inverters[{idx}].soc_max_kwh"
                )
            )
            if soc_min > soc_max or soc_max > e_cap + 1e-12:
                raise ValueError(
                    f"inverters[{idx}] SoC bounds must satisfy 0 <= soc_min <= soc_max <= energy_capacity_kwh"
                )
            soc_init = (
                0.5 * (soc_min + soc_max)
                if inv.get("soc_init_kwh") is None
                else _require_non_negative_float(
                    inv["soc_init_kwh"], f"inverters[{idx}].soc_init_kwh"
                )
            )
            if soc_init < soc_min - 1e-12 or soc_init > soc_max + 1e-12:
                raise ValueError(
                    f"inverters[{idx}].soc_init_kwh ({soc_init}) must lie in [{soc_min}, {soc_max}]"
                )

        specs.append(
            _InverterSpec(
                inverter_id=inv_id,
                bus_id=bus_id,
                bus_idx=bus_idx,
                mode=mode,
                s_max_phase_kva=s_max_phase,
                s_max_total_kva=s_max_total,
                zero_net_active_power=zero_net_p,
                balance_reactive=balance_q,
                zero_net_reactive_power=zero_net_q,
                p_net_target_kw=p_net_target,
                p_net_min_kw=p_net_min,
                p_net_max_kw=p_net_max,
                energy_capacity_kwh=e_cap,
                soc_init_kwh=soc_init,
                soc_min_kwh=soc_min,
                soc_max_kwh=soc_max,
                eta_charge=eta_c,
                eta_discharge=eta_d,
                dt_hours=dt_hours,
            )
        )

    return tuple(specs)


def _clamp_bess_net_power(
    inv: _InverterSpec,
    p_net_desired: float,
    soc_current_kwh: float | None,
    dt_hours: float,
) -> float:
    """Clamp BESS net AC injection power (kW) to power & SoC bounds."""
    if inv.zero_net_active_power:
        return 0.0
    p_lo = max(inv.p_net_min_kw, -inv.s_max_total_kva, -3.0 * inv.s_max_phase_kva)
    p_hi = min(inv.p_net_max_kw, inv.s_max_total_kva, 3.0 * inv.s_max_phase_kva)
    if (
        inv.energy_capacity_kwh is not None
        and soc_current_kwh is not None
        and inv.soc_min_kwh is not None
        and inv.soc_max_kwh is not None
    ):
        max_dis = max(
            0.0, (soc_current_kwh - inv.soc_min_kwh) * inv.eta_discharge / dt_hours
        )
        max_chg = max(
            0.0, (inv.soc_max_kwh - soc_current_kwh) / (inv.eta_charge * dt_hours)
        )
        p_hi = min(p_hi, max_dis)
        p_lo = max(p_lo, -max_chg)
    if p_lo > p_hi:
        return 0.0
    if p_net_desired < p_lo:
        return p_lo
    if p_net_desired > p_hi:
        return p_hi
    return p_net_desired


def _update_bess_soc(
    inv: _InverterSpec,
    p_net_kw: float,
    soc_before_kwh: float | None,
    dt_hours: float,
) -> tuple[float | None, float]:
    """Advance BESS SoC and compute conversion loss (kWh) for net AC injection p_net_kw."""
    if inv.energy_capacity_kwh is None or soc_before_kwh is None:
        return (None, 0.0)
    if p_net_kw > 0.0:
        # Discharging from battery to AC grid
        e_ac = p_net_kw * dt_hours
        e_batt = e_ac / inv.eta_discharge
        soc_after = soc_before_kwh - e_batt
        loss_kwh = e_batt - e_ac
    elif p_net_kw < 0.0:
        # Charging battery from AC grid
        e_ac = -p_net_kw * dt_hours
        e_batt = e_ac * inv.eta_charge
        soc_after = soc_before_kwh + e_batt
        loss_kwh = e_ac - e_batt
    else:
        soc_after = soc_before_kwh
        loss_kwh = 0.0
    # Clamp only tiny numerical drift outside [soc_min, soc_max]
    if inv.soc_min_kwh is not None and soc_after < inv.soc_min_kwh:
        if inv.soc_min_kwh - soc_after < 1e-9:
            soc_after = inv.soc_min_kwh
    if inv.soc_max_kwh is not None and soc_after > inv.soc_max_kwh:
        if soc_after - inv.soc_max_kwh < 1e-9:
            soc_after = inv.soc_max_kwh
    return (soc_after, loss_kwh)


def _project_inverter_dispatch(
    inv: _InverterSpec,
    p_bal_target: tuple[float, float, float],
    q_bal_target: tuple[float, float, float],
    p_net_clamped: float,
) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Project desired per-phase inverter dispatch onto rating & zero-sum/BESS limits.

    ``p_bal_target`` is zero-sum (sum == 0); ``p_net_clamped / 3`` is added equally
    to each phase so total active injection equals ``p_net_clamped`` identically.
    """
    # Enforce exact zero-sum on balancing components
    p_mean = math.fsum(p_bal_target) / 3.0
    dp = (p_bal_target[0] - p_mean, p_bal_target[1] - p_mean, p_bal_target[2] - p_mean)

    if inv.balance_reactive:
        if inv.zero_net_reactive_power:
            q_mean = math.fsum(q_bal_target) / 3.0
            dq = (
                q_bal_target[0] - q_mean,
                q_bal_target[1] - q_mean,
                q_bal_target[2] - q_mean,
            )
        else:
            dq = q_bal_target
    else:
        dq = (0.0, 0.0, 0.0)

    p_base = p_net_clamped / 3.0
    s_ph_lim = inv.s_max_phase_kva
    s_tot_lim = inv.s_max_total_kva

    def _is_feasible(beta: float) -> bool:
        s_list: list[float] = []
        for ph in range(3):
            p_ph = p_base + beta * dp[ph]
            q_ph = beta * dq[ph]
            s_ph = math.hypot(p_ph, q_ph)
            if s_ph > s_ph_lim + 1e-12:
                return False
            s_list.append(s_ph)
        return math.fsum(s_list) <= s_tot_lim + 1e-12

    if _is_feasible(1.0):
        beta = 1.0
    else:
        lo = 0.0
        hi = 1.0
        for _ in range(52):
            mid = 0.5 * (lo + hi)
            if _is_feasible(mid):
                lo = mid
            else:
                hi = mid
        beta = lo

    p_out = (
        p_base + beta * dp[0],
        p_base + beta * dp[1],
        p_base + beta * dp[2],
    )
    q_out = (
        beta * dq[0],
        beta * dq[1],
        beta * dq[2],
    )
    return (p_out, q_out)


def _aggregate_inverter_injections(
    n_buses: int,
    inverters: Sequence[_InverterSpec],
    disp_p: Sequence[tuple[float, float, float]],
    disp_q: Sequence[tuple[float, float, float]],
    base_const_p_inj_kw: Sequence[tuple[float, float, float]] | None = None,
) -> tuple[list[tuple[float, float, float]], list[tuple[float, float, float]]]:
    """Aggregate per-bus constant-power injections (base PV + controllable inverters) in kW, kvar."""
    p_acc: list[list[list[float]]] = [[[] for _ in range(3)] for _ in range(n_buses)]
    q_acc: list[list[list[float]]] = [[[] for _ in range(3)] for _ in range(n_buses)]
    if base_const_p_inj_kw is not None:
        for i in range(n_buses):
            for ph in range(3):
                val = base_const_p_inj_kw[i][ph]
                if val != 0.0:
                    p_acc[i][ph].append(val)
    for m, inv in enumerate(inverters):
        b = inv.bus_idx
        for ph in range(3):
            p_acc[b][ph].append(disp_p[m][ph])
            q_acc[b][ph].append(disp_q[m][ph])
    p_out = [
        (math.fsum(p_acc[i][0]), math.fsum(p_acc[i][1]), math.fsum(p_acc[i][2]))
        for i in range(n_buses)
    ]
    q_out = [
        (math.fsum(q_acc[i][0]), math.fsum(q_acc[i][1]), math.fsum(q_acc[i][2]))
        for i in range(n_buses)
    ]
    return (p_out, q_out)


def _merit_from_state(net: _CompiledNetwork, res: _BFSResult) -> float:
    """Compute scalar balancing objective (feeder losses + VUF^2 + neutral current^2)."""
    loss_terms: list[float] = []
    max_in2 = 0.0
    for br_idx, br in enumerate(net.branches):
        v_p = res.voltages[br.parent_idx]
        v_c = res.voltages[br.child_idx]
        i_br = res.branch_currents[br_idx]
        for ph in range(3):
            loss_terms.append(
                ((v_p[ph] - v_c[ph]) * i_br[ph].conjugate()).real / 1000.0
            )
        i_n = -_csum(i_br)
        in2 = i_n.real * i_n.real + i_n.imag * i_n.imag
        if in2 > max_in2:
            max_in2 = in2

    max_vuf2 = 0.0
    for idx in range(len(net.buses)):
        v_abc = res.voltages[idx]
        v1 = _csum((v_abc[0], _ALPHA * v_abc[1], _ALPHA2 * v_abc[2])) / 3.0
        v2 = _csum((v_abc[0], _ALPHA2 * v_abc[1], _ALPHA * v_abc[2])) / 3.0
        v1_mag = abs(v1)
        if v1_mag > 0.0:
            vuf = (abs(v2) / v1_mag) * 100.0
            vuf2 = vuf * vuf
            if vuf2 > max_vuf2:
                max_vuf2 = vuf2

    loss_p_kw = max(0.0, math.fsum(loss_terms))
    # Weighted sum in comparable physical units (kW + VUF%^2 + normalized I_n^2)
    return math.fsum((loss_p_kw, 0.5 * max_vuf2, 1e-4 * max_in2))


def _optimize_dispatch_core(
    net: _CompiledNetwork,
    base_p_kw: Sequence[tuple[float, float, float]],
    base_q_kvar: Sequence[tuple[float, float, float]],
    inverters: Sequence[_InverterSpec],
    soc_current: Sequence[float | None],
    p_net_targets: Sequence[float],
    dt_hours_per_inv: Sequence[float],
    baseline_res: _BFSResult,
    max_opt_iterations: int = _DEFAULT_OPT_MAX_ITERATIONS,
    opt_tolerance_kva: float = _DEFAULT_OPT_TOLERANCE_KVA,
    base_const_p_inj_kw: Sequence[tuple[float, float, float]] | None = None,
) -> tuple[
    _BFSResult,
    list[tuple[float, float, float]],
    list[tuple[float, float, float]],
    list[float],
    int,
]:
    """Iterative nonlinear BFS phase-balancing dispatch optimizer for compiled network."""
    n_inv = len(inverters)
    n_buses = len(net.buses)
    if n_inv == 0 or not baseline_res.converged:
        return (
            baseline_res,
            [(0.0, 0.0, 0.0)] * n_inv,
            [(0.0, 0.0, 0.0)] * n_inv,
            [0.0] * n_inv,
            0,
        )

    p_net_clamped = [
        _clamp_bess_net_power(
            inverters[m], p_net_targets[m], soc_current[m], dt_hours_per_inv[m]
        )
        for m in range(n_inv)
    ]

    # Count how many inverters share each branch for Gershgorin/Jacobi step normalization
    branch_inv_count: list[int] = [0] * len(net.branches)
    for inv in inverters:
        for br_idx in net.upstream_branches_of_bus[inv.bus_idx]:
            branch_inv_count[br_idx] += 1

    # Initialize balancing component to 0 (preserving clamped BESS net power)
    p_bal: list[tuple[float, float, float]] = [(0.0, 0.0, 0.0)] * n_inv
    q_bal: list[tuple[float, float, float]] = [(0.0, 0.0, 0.0)] * n_inv
    disp_p: list[tuple[float, float, float]] = []
    disp_q: list[tuple[float, float, float]] = []
    for m in range(n_inv):
        dp_m, dq_m = _project_inverter_dispatch(
            inverters[m], p_bal[m], q_bal[m], p_net_clamped[m]
        )
        disp_p.append(dp_m)
        disp_q.append(dq_m)

    # Solve initial state (equal to baseline if all p_net_clamped == 0)
    has_nonzero_net = any(abs(x) > 1e-12 for x in p_net_clamped)
    if has_nonzero_net:
        p_inj, q_inj = _aggregate_inverter_injections(
            n_buses,
            inverters,
            disp_p,
            disp_q,
            base_const_p_inj_kw=base_const_p_inj_kw,
        )
        cur_res = _solve_bfs_core(
            net,
            base_p_kw,
            base_q_kvar,
            init_voltages=baseline_res.voltages,
            const_p_inj_kw=p_inj,
            const_q_inj_kvar=q_inj,
        )
        if not cur_res.converged:
            # Fallback to zero net power if BESS target caused voltage collapse
            p_net_clamped = [0.0] * n_inv
            disp_p = [(0.0, 0.0, 0.0)] * n_inv
            disp_q = [(0.0, 0.0, 0.0)] * n_inv
            cur_res = baseline_res
    else:
        cur_res = baseline_res

    cur_merit = _merit_from_state(net, cur_res)
    opt_iters = 0

    for it in range(1, max_opt_iterations + 1):
        opt_iters = it
        # Exact negative gradient of resistance-weighted upstream imbalance,
        # normalized by Gershgorin Lipschitz bound sum(w_e * branch_inv_count[e]).
        step_p: list[tuple[float, float, float]] = []
        step_q: list[tuple[float, float, float]] = []

        for m, inv in enumerate(inverters):
            up_brs = net.upstream_branches_of_bus[inv.bus_idx]
            denom_terms: list[float] = []
            dp_num: list[list[float]] = [[], [], []]
            dq_num: list[list[float]] = [[], [], []]

            for br_idx in up_brs:
                br = net.branches[br_idx]
                v_c = cur_res.voltages[br.child_idx]
                i_br = cur_res.branch_currents[br_idx]
                s_br = [(v_c[ph] * i_br[ph].conjugate()) / 1000.0 for ph in range(3)]
                p_avg = math.fsum(s.real for s in s_br) / 3.0
                q_avg = math.fsum(s.imag for s in s_br) / 3.0
                w = br.r_weight
                denom_terms.append(w * float(branch_inv_count[br_idx]))
                for ph in range(3):
                    dp_num[ph].append(w * (s_br[ph].real - p_avg))
                    dq_num[ph].append(w * (s_br[ph].imag - q_avg))

            denom = math.fsum(denom_terms)
            if denom > 0.0:
                sp = (
                    math.fsum(dp_num[0]) / denom,
                    math.fsum(dp_num[1]) / denom,
                    math.fsum(dp_num[2]) / denom,
                )
                sq = (
                    math.fsum(dq_num[0]) / denom,
                    math.fsum(dq_num[1]) / denom,
                    math.fsum(dq_num[2]) / denom,
                )
            else:
                sp = (0.0, 0.0, 0.0)
                sq = (0.0, 0.0, 0.0)
            step_p.append(sp)
            step_q.append(sq)

        # Backtracking line search on nonlinear BFS
        gamma = 1.0
        accepted = False
        max_delta_kva = 0.0

        for _ in range(7):
            cand_p_bal: list[tuple[float, float, float]] = []
            cand_q_bal: list[tuple[float, float, float]] = []
            cand_disp_p: list[tuple[float, float, float]] = []
            cand_disp_q: list[tuple[float, float, float]] = []
            step_change = 0.0

            for m in range(n_inv):
                pb_new = (
                    p_bal[m][0] + gamma * step_p[m][0],
                    p_bal[m][1] + gamma * step_p[m][1],
                    p_bal[m][2] + gamma * step_p[m][2],
                )
                qb_new = (
                    q_bal[m][0] + gamma * step_q[m][0],
                    q_bal[m][1] + gamma * step_q[m][1],
                    q_bal[m][2] + gamma * step_q[m][2],
                )
                dp_m, dq_m = _project_inverter_dispatch(
                    inverters[m], pb_new, qb_new, p_net_clamped[m]
                )
                # Keep p_bal / q_bal synchronized with projected feasible point
                # to prevent integrator windup at inverter saturation limits.
                p_base_m = p_net_clamped[m] / 3.0
                pb_proj = (
                    dp_m[0] - p_base_m,
                    dp_m[1] - p_base_m,
                    dp_m[2] - p_base_m,
                )
                cand_p_bal.append(pb_proj)
                cand_q_bal.append(dq_m)
                cand_disp_p.append(dp_m)
                cand_disp_q.append(dq_m)

                for ph in range(3):
                    d_mag = math.hypot(
                        dp_m[ph] - disp_p[m][ph], dq_m[ph] - disp_q[m][ph]
                    )
                    if d_mag > step_change:
                        step_change = d_mag

            if step_change < opt_tolerance_kva:
                max_delta_kva = step_change
                accepted = True
                break

            p_inj, q_inj = _aggregate_inverter_injections(
                n_buses,
                inverters,
                cand_disp_p,
                cand_disp_q,
                base_const_p_inj_kw=base_const_p_inj_kw,
            )
            cand_res = _solve_bfs_core(
                net,
                base_p_kw,
                base_q_kvar,
                init_voltages=cur_res.voltages,
                const_p_inj_kw=p_inj,
                const_q_inj_kvar=q_inj,
            )
            if cand_res.converged:
                cand_merit = _merit_from_state(net, cand_res)
                if cand_merit <= cur_merit + 1e-12:
                    p_bal = cand_p_bal
                    q_bal = cand_q_bal
                    disp_p = cand_disp_p
                    disp_q = cand_disp_q
                    cur_res = cand_res
                    cur_merit = cand_merit
                    max_delta_kva = step_change
                    accepted = True
                    break
            gamma *= 0.5

        if not accepted or max_delta_kva < opt_tolerance_kva:
            break

    return (cur_res, disp_p, disp_q, p_net_clamped, opt_iters)


def _format_dispatches(
    inverters: Sequence[_InverterSpec],
    disp_p: Sequence[tuple[float, float, float]],
    disp_q: Sequence[tuple[float, float, float]],
    soc_before_list: Sequence[float | None],
    soc_after_list: Sequence[float | None],
    bess_loss_list: Sequence[float],
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m, inv in enumerate(inverters):
        p_abc = disp_p[m]
        q_abc = disp_q[m]
        s_a = math.hypot(p_abc[0], q_abc[0])
        s_b = math.hypot(p_abc[1], q_abc[1])
        s_c = math.hypot(p_abc[2], q_abc[2])
        s_tot = math.fsum((s_a, s_b, s_c))
        p_net = math.fsum(p_abc)
        q_net = math.fsum(q_abc)
        util_pct = (
            max(
                max(s_a, s_b, s_c) / inv.s_max_phase_kva,
                s_tot / inv.s_max_total_kva,
            )
            * 100.0
        )
        out.append(
            {
                "inverter_id": inv.inverter_id,
                "bus_id": inv.bus_id,
                "mode": inv.mode,
                "p_a_kw": p_abc[0],
                "p_b_kw": p_abc[1],
                "p_c_kw": p_abc[2],
                "q_a_kvar": q_abc[0],
                "q_b_kvar": q_abc[1],
                "q_c_kvar": q_abc[2],
                "p_net_kw": p_net,
                "q_net_kvar": q_net,
                "s_a_kva": s_a,
                "s_b_kva": s_b,
                "s_c_kva": s_c,
                "s_total_kva": s_tot,
                "s_max_phase_kva": inv.s_max_phase_kva,
                "s_max_total_kva": inv.s_max_total_kva,
                "utilization_pct": util_pct,
                "soc_before_kwh": soc_before_list[m],
                "soc_after_kwh": soc_after_list[m],
                "bess_loss_kwh": bess_loss_list[m],
            }
        )
    return out


def optimize_phase_balancing_dispatch(
    network: Mapping[str, Any],
    inverters: Sequence[Mapping[str, Any]] | None = None,
    options: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute active phase-balancing 3-phase inverter / BESS dispatch and re-solve BFS PF.

    Args:
        network: Three-phase radial network dictionary (same schema as
            ``solve_three_phase_power_flow``). May also contain ``"inverters"`` if
            ``inverters`` argument is omitted.
        inverters: Sequence of controllable 3-phase inverter / BESS dicts with
            ``bus_id``, ``s_max_phase_kva``, optional ``s_max_total_kva``,
            ``zero_net_active_power``, ``mode``, and BESS SoC parameters.
        options: Optional dict with ``max_opt_iterations``, ``opt_tolerance_kva``,
            ``dt_hours``.

    Returns:
        Dict containing ``baseline`` PF result, ``balanced`` PF result, per-inverter
        ``dispatches``, exact ``comparison`` deltas, and ``optimizer_iterations``.
    """
    net_map = _require_mapping(network, "network")
    opt_map = {} if options is None else _require_mapping(options, "options")
    max_opt_iters = _require_int(
        opt_map.get("max_opt_iterations", _DEFAULT_OPT_MAX_ITERATIONS),
        "options.max_opt_iterations",
    )
    if max_opt_iters < 1:
        raise ValueError(
            f"options.max_opt_iterations must be >= 1, got {max_opt_iters}"
        )
    opt_tol = _require_positive_float(
        opt_map.get("opt_tolerance_kva", _DEFAULT_OPT_TOLERANCE_KVA),
        "options.opt_tolerance_kva",
    )
    dt_hours = _require_positive_float(
        opt_map.get("dt_hours", _DEFAULT_DT_HOURS), "options.dt_hours"
    )

    compiled = _compile_network(net_map)
    inv_input = net_map.get("inverters", []) if inverters is None else inverters
    inv_specs = _compile_inverters(compiled, inv_input, default_dt_hours=dt_hours)

    base_p = [b.p_kw for b in compiled.buses]
    base_q = [b.q_kvar for b in compiled.buses]
    baseline_bfs = _solve_bfs_core(compiled)
    baseline_dict = _format_pf_result(compiled, baseline_bfs)

    soc_before = [inv.soc_init_kwh for inv in inv_specs]
    p_net_targets = [inv.p_net_target_kw for inv in inv_specs]
    inv_dt_hours = [inv.dt_hours for inv in inv_specs]

    balanced_bfs, disp_p, disp_q, p_net_used, opt_iters = _optimize_dispatch_core(
        compiled,
        base_p,
        base_q,
        inv_specs,
        soc_before,
        p_net_targets,
        inv_dt_hours,
        baseline_bfs,
        max_opt_iterations=max_opt_iters,
        opt_tolerance_kva=opt_tol,
    )
    balanced_dict = _format_pf_result(compiled, balanced_bfs)

    soc_after_list: list[float | None] = []
    bess_loss_list: list[float] = []
    for m, inv in enumerate(inv_specs):
        s_after, b_loss = _update_bess_soc(
            inv, p_net_used[m], soc_before[m], inv.dt_hours
        )
        soc_after_list.append(s_after)
        bess_loss_list.append(b_loss)

    dispatches_out = _format_dispatches(
        inv_specs, disp_p, disp_q, soc_before, soc_after_list, bess_loss_list
    )

    comparison: dict[str, Any]
    if baseline_dict["converged"] and balanced_dict["converged"]:
        bs = baseline_dict["summary"]
        os_ = balanced_dict["summary"]
        b_vuf = float(bs["max_vuf_pct"])
        o_vuf = float(os_["max_vuf_pct"])
        vuf_red = b_vuf - o_vuf
        vuf_rel = (vuf_red / b_vuf) * 100.0 if b_vuf > 1e-12 else 0.0

        b_in = float(bs["max_neutral_current_a"])
        o_in = float(os_["max_neutral_current_a"])
        in_red = b_in - o_in

        b_loss = float(bs["total_loss_p_kw"])
        o_loss = float(os_["total_loss_p_kw"])
        loss_red = b_loss - o_loss
        loss_rel = (loss_red / b_loss) * 100.0 if b_loss > 1e-12 else 0.0

        b_vv = len(bs["voltage_violation_bus_ids"])
        o_vv = len(os_["voltage_violation_bus_ids"])
        b_vufv = len(bs["vuf_violation_bus_ids"])
        o_vufv = len(os_["vuf_violation_bus_ids"])
        b_ok = bool(bs["en_50160_compliant"])
        o_ok = bool(os_["en_50160_compliant"])

        comparison = {
            "baseline_max_vuf_pct": b_vuf,
            "balanced_max_vuf_pct": o_vuf,
            "max_vuf_reduction_pct": vuf_red,
            "max_vuf_relative_reduction_pct": vuf_rel,
            "baseline_max_neutral_current_a": b_in,
            "balanced_max_neutral_current_a": o_in,
            "max_neutral_current_reduction_a": in_red,
            "baseline_loss_p_kw": b_loss,
            "balanced_loss_p_kw": o_loss,
            "feeder_loss_reduction_kw": loss_red,
            "feeder_loss_relative_reduction_pct": loss_rel,
            "baseline_voltage_violation_count": b_vv,
            "balanced_voltage_violation_count": o_vv,
            "voltage_violation_buses_eliminated": b_vv - o_vv,
            "baseline_vuf_violation_count": b_vufv,
            "balanced_vuf_violation_count": o_vufv,
            "vuf_violation_buses_eliminated": b_vufv - o_vufv,
            "baseline_en_50160_compliant": b_ok,
            "balanced_en_50160_compliant": o_ok,
            "en_50160_compliance_rescued": (not b_ok) and o_ok,
        }
    else:
        comparison = {
            "baseline_en_50160_compliant": False,
            "balanced_en_50160_compliant": False,
            "en_50160_compliance_rescued": False,
        }

    return {
        "baseline": baseline_dict,
        "balanced": balanced_dict,
        "dispatches": dispatches_out,
        "comparison": comparison,
        "optimizer_iterations": opt_iters,
    }


# ---------------------------------------------------------------------------
# Unified Snapshot & Multi-Timestep (up to 8,760h) Entry Point
# ---------------------------------------------------------------------------
def _parse_profile_series(
    raw: Any, name: str, expected_len: int | None
) -> tuple[list[float], int]:
    seq = _require_sequence(raw, name)
    n = len(seq)
    if n == 0:
        raise ValueError(f"{name} must be non-empty")
    if expected_len is not None and n != expected_len:
        raise ValueError(
            f"{name} length ({n}) does not match expected horizon length ({expected_len})"
        )
    vals = [_require_finite_float(v, f"{name}[{i}]") for i, v in enumerate(seq)]
    return (vals, n)


def _parse_bus_id_key(key: Any) -> int:
    if isinstance(key, bool):
        raise ValueError("profiles bus_id key cannot be bool")
    if isinstance(key, int):
        return key
    if isinstance(key, str):
        try:
            return int(key)
        except ValueError as exc:
            raise ValueError(f"Invalid bus_id key {key!r} in profiles") from exc
    raise ValueError(f"Invalid bus_id key type {type(key).__name__} in profiles")


def _finite_values(series: Sequence[float | None]) -> list[float]:
    return [v for v in series if v is not None and math.isfinite(v)]


def _finite_sum(series: Sequence[float | None]) -> float | None:
    vals = _finite_values(series)
    return math.fsum(vals) if vals else None


def _finite_max(series: Sequence[float | None]) -> float | None:
    vals = _finite_values(series)
    return max(vals) if vals else None


def _finite_min(series: Sequence[float | None]) -> float | None:
    vals = _finite_values(series)
    return min(vals) if vals else None


def calculate_three_phase_unbalanced_pf(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Run three-phase unbalanced LV power flow & optional active phase-balancing dispatch.

    Supports both:
    - **Snapshot mode** (no ``profiles`` key): solves single-point 3-phase BFS power flow
      and optional active phase-balancing dispatch.
    - **Time-series mode** (with ``profiles`` key, up to 8,760h+): solves per-timestep
      3-phase BFS power flow and optional phase-balancing / BESS dispatch with exact
      multi-step SoC and grid energy conservation.

    Args:
        payload: Dict containing network keys (``buses``, ``branches``, etc., or nested
            under ``"network"``), optional ``"inverters"``, optional ``"profiles"``,
            ``"dt_hours"``, ``"options"``, and ``"include_step_details"``.

    Returns:
        Dict with snapshot or time-series results, compliance summaries, and exact
        energy/power conservation residuals.
    """
    data = _require_mapping(payload, "payload")
    net_raw = data["network"] if "network" in data else data
    net_map = _require_mapping(net_raw, "network")
    inverters_raw = data.get("inverters", net_map.get("inverters"))
    options_raw = data.get("options")

    if "profiles" not in data or data["profiles"] is None:
        if (
            inverters_raw is not None
            and len(_require_sequence(inverters_raw, "inverters")) > 0
        ):
            res = optimize_phase_balancing_dispatch(
                net_map, inverters=inverters_raw, options=options_raw
            )
            return {"mode": "snapshot", **res}
        pf = solve_three_phase_power_flow(net_map)
        return {
            "mode": "snapshot",
            "power_flow": pf,
            "baseline": pf,
        }

    # Time-series mode
    dt_hours = _require_positive_float(
        data.get("dt_hours", _DEFAULT_DT_HOURS), "dt_hours"
    )
    include_step_details = _require_bool(
        data.get("include_step_details", False), "include_step_details"
    )
    opt_map = {} if options_raw is None else _require_mapping(options_raw, "options")
    max_opt_iters = _require_int(
        opt_map.get("max_opt_iterations", _DEFAULT_OPT_MAX_ITERATIONS),
        "options.max_opt_iterations",
    )
    if max_opt_iters < 1:
        raise ValueError(
            f"options.max_opt_iterations must be >= 1, got {max_opt_iters}"
        )
    opt_tol = _require_positive_float(
        opt_map.get("opt_tolerance_kva", _DEFAULT_OPT_TOLERANCE_KVA),
        "options.opt_tolerance_kva",
    )

    compiled = _compile_network(net_map)
    profiles_raw = _require_mapping(data["profiles"], "profiles")
    if len(profiles_raw) == 0:
        raise ValueError("profiles must be non-empty in time-series mode")

    n_steps: int | None = None
    # Per bus idx, per phase: optional time-series arrays for p, q, pv
    bus_p_series: list[list[list[float] | None]] = [
        [None, None, None] for _ in range(len(compiled.buses))
    ]
    bus_q_series: list[list[list[float] | None]] = [
        [None, None, None] for _ in range(len(compiled.buses))
    ]
    bus_pv_series: list[list[list[float] | None]] = [
        [None, None, None] for _ in range(len(compiled.buses))
    ]

    for raw_bus_key, prof_raw in profiles_raw.items():
        b_id = _parse_bus_id_key(raw_bus_key)
        if b_id not in compiled.bus_id_to_idx:
            raise ValueError(f"profiles references unknown bus_id {b_id}")
        b_idx = compiled.bus_id_to_idx[b_id]
        prof = _require_mapping(prof_raw, f"profiles[{b_id}]")
        for ph_i, ph_name in enumerate(_PHASES):
            pk = f"p_{ph_name}_kw"
            qk = f"q_{ph_name}_kvar"
            pvk = f"pv_{ph_name}_kw"
            if pk in prof and prof[pk] is not None:
                vals, n_steps = _parse_profile_series(
                    prof[pk], f"profiles[{b_id}].{pk}", n_steps
                )
                bus_p_series[b_idx][ph_i] = vals
            if qk in prof and prof[qk] is not None:
                vals, n_steps = _parse_profile_series(
                    prof[qk], f"profiles[{b_id}].{qk}", n_steps
                )
                bus_q_series[b_idx][ph_i] = vals
            if pvk in prof and prof[pvk] is not None:
                vals, n_steps = _parse_profile_series(
                    prof[pvk], f"profiles[{b_id}].{pvk}", n_steps
                )
                bus_pv_series[b_idx][ph_i] = vals

    if n_steps is None:
        raise ValueError("profiles contained no non-empty time-series arrays")

    # Parse inverters & optional per-step p_net_target_kw profiles
    inv_specs: tuple[_InverterSpec, ...] = ()
    inv_p_net_profiles: list[list[float]] = []
    if inverters_raw is not None:
        inv_seq = _require_sequence(inverters_raw, "inverters")
        cleaned_invs: list[dict[str, Any]] = []
        raw_targets: list[Any] = []
        for idx, inv_item in enumerate(inv_seq):
            inv_m = _require_mapping(inv_item, f"inverters[{idx}]")
            copy_m = dict(inv_m)
            t_val = copy_m.get("p_net_target_kw", 0.0)
            if not isinstance(t_val, (str, bytes, bytearray)) and isinstance(
                t_val, Sequence
            ):
                copy_m["p_net_target_kw"] = 0.0
                raw_targets.append(t_val)
            else:
                raw_targets.append(t_val)
            cleaned_invs.append(copy_m)

        inv_specs = _compile_inverters(
            compiled, cleaned_invs, default_dt_hours=dt_hours
        )
        for idx, t_val in enumerate(raw_targets):
            if not isinstance(t_val, (str, bytes, bytearray)) and isinstance(
                t_val, Sequence
            ):
                series, _ = _parse_profile_series(
                    t_val, f"inverters[{idx}].p_net_target_kw", n_steps
                )
                if inv_specs[idx].zero_net_active_power and any(
                    abs(v) > 1e-12 for v in series
                ):
                    raise ValueError(
                        f"inverters[{idx}] has zero_net_active_power=True with non-zero p_net_target_kw profile"
                    )
                inv_p_net_profiles.append(series)
            else:
                scalar = _require_finite_float(
                    t_val, f"inverters[{idx}].p_net_target_kw"
                )
                inv_p_net_profiles.append([scalar] * n_steps)

    has_inverters = len(inv_specs) > 0
    has_pv_profiles = any(
        series is not None for bus_s in bus_pv_series for series in bus_s
    )
    n_buses = len(compiled.buses)

    # Accumulators
    b_slack_p: list[float | None] = []
    b_load_p: list[float | None] = []
    b_loss_p: list[float | None] = []
    b_max_vuf: list[float | None] = []
    b_max_in: list[float | None] = []
    b_min_v: list[float | None] = []
    b_max_v: list[float | None] = []
    b_compliant: list[bool] = []
    b_converged_steps = 0
    b_vuf_viol_steps = 0
    b_v_viol_steps = 0
    b_n_over_steps = 0
    b_p_over_steps = 0
    b_ok_steps = 0

    o_slack_p: list[float | None] = []
    o_load_p: list[float | None] = []
    o_loss_p: list[float | None] = []
    o_max_vuf: list[float | None] = []
    o_max_in: list[float | None] = []
    o_min_v: list[float | None] = []
    o_max_v: list[float | None] = []
    o_compliant: list[bool] = []
    o_converged_steps = 0
    o_vuf_viol_steps = 0
    o_v_viol_steps = 0
    o_n_over_steps = 0
    o_p_over_steps = 0
    o_ok_steps = 0

    all_converged = True
    max_kcl_err_a: float | None = None
    max_kvl_err_pu: float | None = None
    max_p_bal_err_kw: float | None = None

    soc_cur: list[float | None] = [inv.soc_init_kwh for inv in inv_specs]
    soc_series: list[list[float]] = [[] for _ in inv_specs]
    bess_chg_ac_terms: list[list[float]] = [[] for _ in inv_specs]
    bess_dis_ac_terms: list[list[float]] = [[] for _ in inv_specs]
    bess_loss_terms: list[list[float]] = [[] for _ in inv_specs]
    o_base_load_p_eff: list[float | None] = []
    step_details: list[dict[str, Any]] = []

    prev_base_v: Sequence[Complex3] | None = None

    for t in range(n_steps):
        step_p: list[tuple[float, float, float]] = []
        step_q: list[tuple[float, float, float]] = []
        step_pv: list[tuple[float, float, float]] | None = (
            [] if has_pv_profiles else None
        )
        for i in range(n_buses):
            bus = compiled.buses[i]
            p_vals: list[float] = []
            q_vals: list[float] = []
            pv_vals: list[float] = []
            for ph in range(3):
                ps = bus_p_series[i][ph]
                p_ld = bus.p_kw[ph] if ps is None else ps[t]
                p_vals.append(p_ld)
                if step_pv is not None:
                    pvs = bus_pv_series[i][ph]
                    pv_vals.append(0.0 if pvs is None else pvs[t])

                qs = bus_q_series[i][ph]
                q_vals.append(bus.q_kvar[ph] if qs is None else qs[t])
            step_p.append((p_vals[0], p_vals[1], p_vals[2]))
            step_q.append((q_vals[0], q_vals[1], q_vals[2]))
            if step_pv is not None:
                step_pv.append((pv_vals[0], pv_vals[1], pv_vals[2]))

        base_res = _solve_bfs_core(
            compiled,
            step_p,
            step_q,
            init_voltages=prev_base_v,
            const_p_inj_kw=step_pv,
        )
        if not base_res.converged:
            all_converged = False
            prev_base_v = None
            b_slack_p.append(None)
            b_load_p.append(None)
            b_loss_p.append(None)
            b_max_vuf.append(None)
            b_max_in.append(None)
            b_min_v.append(None)
            b_max_v.append(None)
            b_compliant.append(False)
            if has_inverters:
                o_slack_p.append(None)
                o_load_p.append(None)
                o_loss_p.append(None)
                o_max_vuf.append(None)
                o_max_in.append(None)
                o_min_v.append(None)
                o_max_v.append(None)
                o_compliant.append(False)
                o_base_load_p_eff.append(None)
                soc_before_t = list(soc_cur)
                for m in range(len(inv_specs)):
                    soc_val = soc_cur[m]
                    if soc_val is not None:
                        soc_series[m].append(soc_val)
                if include_step_details:
                    step_details.append(
                        {
                            "step": t,
                            "baseline": _format_pf_result(compiled, base_res),
                            "balanced": _format_pf_result(compiled, base_res),
                            "dispatches": _format_dispatches(
                                inv_specs,
                                [(0.0, 0.0, 0.0)] * len(inv_specs),
                                [(0.0, 0.0, 0.0)] * len(inv_specs),
                                soc_before_t,
                                soc_before_t,
                                [0.0] * len(inv_specs),
                            ),
                        }
                    )
            elif include_step_details:
                step_details.append(
                    {
                        "step": t,
                        "baseline": _format_pf_result(compiled, base_res),
                    }
                )
            continue

        b_converged_steps += 1
        prev_base_v = base_res.voltages
        if max_kcl_err_a is None or base_res.max_kcl_err_a > max_kcl_err_a:
            max_kcl_err_a = base_res.max_kcl_err_a
        if max_kvl_err_pu is None or base_res.max_kvl_err_pu > max_kvl_err_pu:
            max_kvl_err_pu = base_res.max_kvl_err_pu

        bm = _compute_pf_metrics_compact(compiled, base_res)
        if max_p_bal_err_kw is None or bm["power_balance_error_kw"] > max_p_bal_err_kw:
            max_p_bal_err_kw = bm["power_balance_error_kw"]

        b_slack_p.append(bm["slack_p_kw"])
        b_load_p.append(bm["total_load_p_kw"])
        b_loss_p.append(bm["total_loss_p_kw"])
        b_max_vuf.append(bm["max_vuf_pct"])
        b_max_in.append(bm["max_neutral_current_a"])
        b_min_v.append(bm["min_voltage_pu"])
        b_max_v.append(bm["max_voltage_pu"])
        b_compliant.append(bm["en_50160_compliant"])
        if len(bm["vuf_violation_bus_ids"]) > 0:
            b_vuf_viol_steps += 1
        if len(bm["voltage_violation_bus_ids"]) > 0:
            b_v_viol_steps += 1
        if len(bm["neutral_overload_branch_ids"]) > 0:
            b_n_over_steps += 1
        if len(bm["phase_overload_branch_ids"]) > 0:
            b_p_over_steps += 1
        if bm["en_50160_compliant"]:
            b_ok_steps += 1

        if has_inverters:
            p_targets_t = [inv_p_net_profiles[m][t] for m in range(len(inv_specs))]
            soc_before_t = list(soc_cur)
            step_dt_per_inv = [dt_hours] * len(inv_specs)
            bal_res, disp_p, disp_q, p_net_used, _ = _optimize_dispatch_core(
                compiled,
                step_p,
                step_q,
                inv_specs,
                soc_before_t,
                p_targets_t,
                step_dt_per_inv,
                base_res,
                max_opt_iterations=max_opt_iters,
                opt_tolerance_kva=opt_tol,
                base_const_p_inj_kw=step_pv,
            )
            if not bal_res.converged:
                all_converged = False
                o_slack_p.append(None)
                o_load_p.append(None)
                o_loss_p.append(None)
                o_max_vuf.append(None)
                o_max_in.append(None)
                o_min_v.append(None)
                o_max_v.append(None)
                o_compliant.append(False)
                o_base_load_p_eff.append(None)
                for m in range(len(inv_specs)):
                    soc_val = soc_cur[m]
                    if soc_val is not None:
                        soc_series[m].append(soc_val)
                if include_step_details:
                    step_details.append(
                        {
                            "step": t,
                            "baseline": _format_pf_result(compiled, base_res),
                            "balanced": _format_pf_result(compiled, bal_res),
                            "dispatches": _format_dispatches(
                                inv_specs,
                                [(0.0, 0.0, 0.0)] * len(inv_specs),
                                [(0.0, 0.0, 0.0)] * len(inv_specs),
                                soc_before_t,
                                soc_before_t,
                                [0.0] * len(inv_specs),
                            ),
                        }
                    )
                continue

            o_converged_steps += 1
            if max_kcl_err_a is None or bal_res.max_kcl_err_a > max_kcl_err_a:
                max_kcl_err_a = bal_res.max_kcl_err_a
            if max_kvl_err_pu is None or bal_res.max_kvl_err_pu > max_kvl_err_pu:
                max_kvl_err_pu = bal_res.max_kvl_err_pu

            om = _compute_pf_metrics_compact(compiled, bal_res)
            if (
                max_p_bal_err_kw is None
                or om["power_balance_error_kw"] > max_p_bal_err_kw
            ):
                max_p_bal_err_kw = om["power_balance_error_kw"]

            o_slack_p.append(om["slack_p_kw"])
            o_load_p.append(om["total_load_p_kw"])
            o_loss_p.append(om["total_loss_p_kw"])
            o_max_vuf.append(om["max_vuf_pct"])
            o_max_in.append(om["max_neutral_current_a"])
            o_min_v.append(om["min_voltage_pu"])
            o_max_v.append(om["max_voltage_pu"])
            o_compliant.append(om["en_50160_compliant"])
            if len(om["vuf_violation_bus_ids"]) > 0:
                o_vuf_viol_steps += 1
            if len(om["voltage_violation_bus_ids"]) > 0:
                o_v_viol_steps += 1
            if len(om["neutral_overload_branch_ids"]) > 0:
                o_n_over_steps += 1
            if len(om["phase_overload_branch_ids"]) > 0:
                o_p_over_steps += 1
            if om["en_50160_compliant"]:
                o_ok_steps += 1

            # Update BESS SoC and record energy flows
            soc_after_t: list[float | None] = []
            loss_t: list[float] = []
            step_inv_net_p = math.fsum(p_net_used)
            o_base_load_p_eff.append(math.fsum((om["total_load_p_kw"], step_inv_net_p)))

            for m, inv in enumerate(inv_specs):
                p_net_m = p_net_used[m]
                if p_net_m >= 0.0:
                    bess_dis_ac_terms[m].append(p_net_m * dt_hours)
                    bess_chg_ac_terms[m].append(0.0)
                else:
                    bess_chg_ac_terms[m].append(-p_net_m * dt_hours)
                    bess_dis_ac_terms[m].append(0.0)
                s_after, b_loss = _update_bess_soc(inv, p_net_m, soc_cur[m], dt_hours)
                soc_cur[m] = s_after
                soc_after_t.append(s_after)
                loss_t.append(b_loss)
                bess_loss_terms[m].append(b_loss)
                if s_after is not None:
                    soc_series[m].append(s_after)

            if include_step_details:
                step_details.append(
                    {
                        "step": t,
                        "baseline": _format_pf_result(compiled, base_res),
                        "balanced": _format_pf_result(compiled, bal_res),
                        "dispatches": _format_dispatches(
                            inv_specs, disp_p, disp_q, soc_before_t, soc_after_t, loss_t
                        ),
                    }
                )
        elif include_step_details:
            step_details.append(
                {
                    "step": t,
                    "baseline": _format_pf_result(compiled, base_res),
                }
            )

    # Aggregate baseline energies strictly over converged/finite steps
    b_slack_sum = _finite_sum(b_slack_p)
    b_load_sum = _finite_sum(b_load_p)
    b_loss_sum = _finite_sum(b_loss_p)
    b_slack_kwh: float | None = (
        b_slack_sum * dt_hours if b_slack_sum is not None else None
    )
    b_load_kwh: float | None = b_load_sum * dt_hours if b_load_sum is not None else None
    b_loss_kwh: float | None = b_loss_sum * dt_hours if b_loss_sum is not None else None
    b_energy_err_kwh: float | None = (
        abs(math.fsum((b_slack_kwh, -b_load_kwh, -b_loss_kwh)))
        if b_slack_kwh is not None and b_load_kwh is not None and b_loss_kwh is not None
        else None
    )
    b_peak_vuf = _finite_max(b_max_vuf)
    b_peak_in = _finite_max(b_max_in)
    b_min_v_val = _finite_min(b_min_v)
    b_max_v_val = _finite_max(b_max_v)

    baseline_summary: dict[str, Any] = {
        "converged_steps": b_converged_steps,
        "total_slack_energy_kwh": b_slack_kwh,
        "total_load_energy_kwh": b_load_kwh,
        "total_loss_energy_kwh": b_loss_kwh,
        "energy_balance_error_kwh": b_energy_err_kwh,
        "peak_vuf_pct": b_peak_vuf,
        "vuf_violation_steps": b_vuf_viol_steps,
        "voltage_violation_steps": b_v_viol_steps,
        "neutral_overload_steps": b_n_over_steps,
        "phase_overload_steps": b_p_over_steps,
        "en_50160_compliant_steps": b_ok_steps,
        "en_50160_compliance_pct": (b_ok_steps / n_steps) * 100.0,
        "peak_neutral_current_a": b_peak_in,
        "min_voltage_pu": b_min_v_val,
        "max_voltage_pu": b_max_v_val,
    }

    result: dict[str, Any] = {
        "mode": "timeseries",
        "n_steps": n_steps,
        "converged_steps": o_converged_steps if has_inverters else b_converged_steps,
        "dt_hours": dt_hours,
        "all_converged": all_converged,
        "max_kcl_err_a": max_kcl_err_a,
        "max_kvl_err_pu": max_kvl_err_pu,
        "max_power_balance_error_kw": max_p_bal_err_kw,
        "baseline_summary": baseline_summary,
        "baseline_series": {
            "slack_p_kw": b_slack_p,
            "total_load_p_kw": b_load_p,
            "total_loss_p_kw": b_loss_p,
            "max_vuf_pct": b_max_vuf,
            "max_neutral_current_a": b_max_in,
            "min_voltage_pu": b_min_v,
            "max_voltage_pu": b_max_v,
            "en_50160_compliant": b_compliant,
        },
    }

    if has_inverters:
        o_slack_sum = _finite_sum(o_slack_p)
        o_load_sum = _finite_sum(o_load_p)
        o_loss_sum = _finite_sum(o_loss_p)
        o_slack_kwh: float | None = (
            o_slack_sum * dt_hours if o_slack_sum is not None else None
        )
        o_net_load_kwh: float | None = (
            o_load_sum * dt_hours if o_load_sum is not None else None
        )
        o_loss_kwh: float | None = (
            o_loss_sum * dt_hours if o_loss_sum is not None else None
        )
        o_energy_err_kwh: float | None = (
            abs(math.fsum((o_slack_kwh, -o_net_load_kwh, -o_loss_kwh)))
            if o_slack_kwh is not None
            and o_net_load_kwh is not None
            and o_loss_kwh is not None
            else None
        )

        bess_summaries: list[dict[str, Any]] = []
        total_bess_net_inj_terms: list[float] = []
        for m, inv in enumerate(inv_specs):
            e_chg = math.fsum(bess_chg_ac_terms[m])
            e_dis = math.fsum(bess_dis_ac_terms[m])
            e_net_inj = math.fsum((e_dis, -e_chg))
            e_loss_b = math.fsum(bess_loss_terms[m])
            total_bess_net_inj_terms.append(e_net_inj)

            soc_init_m = inv.soc_init_kwh
            soc_final_m = soc_cur[m]
            if soc_init_m is not None and soc_final_m is not None:
                soc_delta = math.fsum((soc_final_m, -soc_init_m))
                expected_delta = math.fsum((e_chg, -e_dis, -e_loss_b))
                soc_err = abs(math.fsum((soc_delta, -expected_delta)))
                soc_min_obs: float | None = (
                    min(soc_series[m]) if soc_series[m] else soc_init_m
                )
                soc_max_obs: float | None = (
                    max(soc_series[m]) if soc_series[m] else soc_init_m
                )
            else:
                soc_err = 0.0
                soc_min_obs = None
                soc_max_obs = None

            bess_summaries.append(
                {
                    "inverter_id": inv.inverter_id,
                    "bus_id": inv.bus_id,
                    "mode": inv.mode,
                    "energy_capacity_kwh": inv.energy_capacity_kwh,
                    "soc_initial_kwh": soc_init_m,
                    "soc_final_kwh": soc_final_m,
                    "soc_min_observed_kwh": soc_min_obs,
                    "soc_max_observed_kwh": soc_max_obs,
                    "total_charged_ac_kwh": e_chg,
                    "total_discharged_ac_kwh": e_dis,
                    "total_net_injected_ac_kwh": e_net_inj,
                    "total_bess_loss_kwh": e_loss_b,
                    "soc_energy_balance_error_kwh": soc_err,
                    "soc_kwh_series": soc_series[m],
                }
            )

        total_bess_net_inj_kwh = math.fsum(total_bess_net_inj_terms)
        o_gross_sum = _finite_sum(o_base_load_p_eff)
        o_gross_load_kwh: float | None = (
            o_gross_sum * dt_hours if o_gross_sum is not None else None
        )
        o_peak_vuf = _finite_max(o_max_vuf)
        o_peak_in = _finite_max(o_max_in)
        o_min_v_val = _finite_min(o_min_v)
        o_max_v_val = _finite_max(o_max_v)

        balanced_summary: dict[str, Any] = {
            "converged_steps": o_converged_steps,
            "total_slack_energy_kwh": o_slack_kwh,
            "total_load_energy_kwh": o_net_load_kwh,
            "total_gross_load_energy_kwh": o_gross_load_kwh,
            "total_bess_net_injected_kwh": total_bess_net_inj_kwh,
            "total_loss_energy_kwh": o_loss_kwh,
            "energy_balance_error_kwh": o_energy_err_kwh,
            "peak_vuf_pct": o_peak_vuf,
            "vuf_violation_steps": o_vuf_viol_steps,
            "voltage_violation_steps": o_v_viol_steps,
            "neutral_overload_steps": o_n_over_steps,
            "phase_overload_steps": o_p_over_steps,
            "en_50160_compliant_steps": o_ok_steps,
            "en_50160_compliance_pct": (o_ok_steps / n_steps) * 100.0,
            "peak_neutral_current_a": o_peak_in,
            "min_voltage_pu": o_min_v_val,
            "max_voltage_pu": o_max_v_val,
        }

        loss_red_kwh: float | None
        loss_rel_pct: float | None
        if b_loss_kwh is not None and o_loss_kwh is not None:
            loss_red_kwh = math.fsum((b_loss_kwh, -o_loss_kwh))
            loss_rel_pct = (
                (loss_red_kwh / b_loss_kwh) * 100.0 if b_loss_kwh > 1e-12 else 0.0
            )
        else:
            loss_red_kwh = None
            loss_rel_pct = None

        peak_vuf_red: float | None = (
            b_peak_vuf - o_peak_vuf
            if b_peak_vuf is not None and o_peak_vuf is not None
            else None
        )
        peak_in_red: float | None = (
            b_peak_in - o_peak_in
            if b_peak_in is not None and o_peak_in is not None
            else None
        )

        result["balanced_summary"] = balanced_summary
        result["balanced_series"] = {
            "slack_p_kw": o_slack_p,
            "total_load_p_kw": o_load_p,
            "total_loss_p_kw": o_loss_p,
            "max_vuf_pct": o_max_vuf,
            "max_neutral_current_a": o_max_in,
            "min_voltage_pu": o_min_v,
            "max_voltage_pu": o_max_v,
            "en_50160_compliant": o_compliant,
        }
        result["comparison"] = {
            "energy_loss_reduction_kwh": loss_red_kwh,
            "energy_loss_relative_reduction_pct": loss_rel_pct,
            "peak_vuf_reduction_pct": peak_vuf_red,
            "peak_neutral_current_reduction_a": peak_in_red,
            "vuf_violation_steps_eliminated": b_vuf_viol_steps - o_vuf_viol_steps,
            "voltage_violation_steps_eliminated": b_v_viol_steps - o_v_viol_steps,
            "en_50160_compliant_steps_gained": o_ok_steps - b_ok_steps,
        }
        result["bess_summary"] = bess_summaries

    if include_step_details:
        result["step_details"] = step_details

    return result
