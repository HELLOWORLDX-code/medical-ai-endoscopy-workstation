"""Esophagus 3D reconstruction utilities.

This module builds a controllable anatomical-style esophagus mesh from structured
clinical features and can be extended to CT/MRI/endoscopy/manometry-derived reconstruction algorithms.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from typing import Dict, Tuple
import numpy as np
import pandas as pd
import plotly.graph_objects as go


@dataclass(frozen=True)
class MeshConfig:
    length_cm: float = 25.0
    n_z: int = 110
    n_theta: int = 64
    base_radius_cm: float = 0.95


def _stable_case_profile(patient: Dict[str, object]) -> dict[str, float]:
    """Build a deterministic morphology profile so each case keeps its own 3D shape."""
    identity = str(patient.get("patient_id") or patient.get("case_sheet_no") or "")
    feature_bits = "|".join(
        f"{key}:{patient.get(key, '')}"
        for key in (
            "age",
            "bmi",
            "les_pressure",
            "hiatal_hernia_cm",
            "motility_index",
            "acid_exposure_time",
            "esophagitis_grade",
            "mucosal_impedance",
            "mucosal_break_area",
            "reflux_episodes",
            "proximal_reflux_ratio",
            "sleep_reflux_index",
        )
    )
    digest = hashlib.sha256(f"{identity}|{feature_bits}".encode("utf-8")).digest()
    seed = int.from_bytes(digest[:8], "little", signed=False)
    rng = np.random.default_rng(seed)
    return {
        "length_jitter": float(rng.uniform(-0.035, 0.045)),
        "radius_jitter": float(rng.uniform(-0.08, 0.08)),
        "bend_phase_x": float(rng.uniform(0, 2 * np.pi)),
        "bend_phase_y": float(rng.uniform(0, 2 * np.pi)),
        "les_angle": float(rng.uniform(0, 2 * np.pi)),
        "lesion_angle": float(rng.uniform(0, 2 * np.pi)),
        "texture_phase": float(rng.uniform(0, 2 * np.pi)),
        "wave_phase": float(rng.uniform(0, 2 * np.pi)),
        "stricture_center_ratio": float(rng.uniform(0.70, 0.86)),
        "distal_center_ratio": float(rng.uniform(0.78, 0.91)),
        "asymmetry_bias": float(rng.uniform(-0.22, 0.22)),
    }


def generate_esophagus_mesh(patient: Dict[str, float], config: MeshConfig | None = None) -> Tuple[np.ndarray, np.ndarray, np.ndarray, pd.DataFrame]:
    """Generate a synthetic 3D tubular mesh influenced by patient features."""
    cfg = config or MeshConfig()
    profile = _stable_case_profile(patient)
    bmi = float(patient.get("bmi", 24))
    length_scale = 1 + np.clip((bmi - 24) / 80, -0.05, 0.08) + profile["length_jitter"]
    length_cm = cfg.length_cm * length_scale
    z = np.linspace(0, length_cm, cfg.n_z)
    theta = np.linspace(0, 2 * np.pi, cfg.n_theta)
    Z, TH = np.meshgrid(z, theta, indexing="ij")

    les_pressure = float(patient.get("les_pressure", 18))
    hernia = float(patient.get("hiatal_hernia_cm", 0))
    motility = float(patient.get("motility_index", 0.75))
    acid = float(patient.get("acid_exposure_time", 3))
    esophagitis = float(patient.get("esophagitis_grade", 0))
    impedance = float(patient.get("mucosal_impedance", 2500))
    break_area = float(patient.get("mucosal_break_area", 0))
    reflux_episodes = float(patient.get("reflux_episodes", 25))
    proximal_reflux = float(patient.get("proximal_reflux_ratio", 0.15))
    sleep_reflux = float(patient.get("sleep_reflux_index", 0.1))

    hernia_n = float(np.clip(hernia / 5.0, 0, 1.3))
    low_les_n = float(np.clip((18.0 - les_pressure) / 18.0, 0, 1.2))
    motility_loss = float(np.clip(1.0 - motility, 0, 1))
    acid_n = float(np.clip((acid - 4.0) / 18.0, 0, 1.2))
    episode_n = float(np.clip(reflux_episodes / 140.0, 0, 1.2))
    impedance_n = float(np.clip((2200.0 - impedance) / 1700.0, 0, 1.2))
    break_n = float(np.clip(break_area / 70.0, 0, 1.2))
    esophagitis_n = float(np.clip(esophagitis / 4.0, 0, 1.2))
    proximal_n = float(np.clip(proximal_reflux, 0, 1))
    sleep_n = float(np.clip(sleep_reflux, 0, 1))

    distal_center = length_cm * profile["distal_center_ratio"]
    stricture_center = length_cm * profile["stricture_center_ratio"]
    distal = np.exp(-((z - distal_center) ** 2) / (2 * (length_cm * 0.12) ** 2))
    cardia = np.exp(-((z - length_cm * 0.94) ** 2) / (2 * (length_cm * 0.055) ** 2))
    mid = np.exp(-((z - length_cm * 0.58) ** 2) / (2 * (length_cm * 0.13) ** 2))
    proximal = np.exp(-((z - length_cm * 0.25) ** 2) / (2 * (length_cm * 0.17) ** 2))
    lesion_signal = acid_n + 0.65 * esophagitis_n + 0.70 * impedance_n + 0.45 * break_n + 0.25 * episode_n
    lesion_signal = float(np.clip(lesion_signal, 0, 2.2))
    stricture_n = float(np.clip(0.35 * esophagitis_n + 0.40 * break_n + 0.25 * impedance_n - 0.18 * hernia_n, 0, 1))
    open_les_n = float(np.clip(0.45 * hernia_n + 0.55 * low_les_n, 0, 1.3))
    reflux_reach = np.clip(0.35 * distal + 0.25 * mid * proximal_n + 0.20 * proximal * sleep_n, 0, 1)

    base_radius = cfg.base_radius_cm * (1 + profile["radius_jitter"])
    radius_z = base_radius * (
        1
        + 0.70 * cardia * open_les_n
        + 0.34 * distal * hernia_n
        + 0.20 * reflux_reach * lesion_signal
        + 0.18 * motility_loss * np.sin(2 * np.pi * z / 6.0 + profile["wave_phase"]) ** 2
        - 0.40 * distal * stricture_n * np.exp(-((z - stricture_center) ** 2) / (2 * (length_cm * 0.050) ** 2))
        - 0.10 * distal * np.clip(les_pressure / 35, 0, 1)
        + 0.05 * proximal * proximal_n
    )
    radius_z = np.clip(radius_z, 0.35, 2.75)

    angular_les = np.cos(TH - profile["les_angle"])
    angular_lesion = np.cos(TH - profile["lesion_angle"])
    patch = np.clip((angular_lesion + 1) / 2, 0, 1) ** 4
    ovality = (0.06 + 0.18 * hernia_n + 0.14 * stricture_n) * distal[:, None] * np.cos(TH * 2.0 + profile["asymmetry_bias"])
    directional_bulge = 0.12 * open_les_n * cardia[:, None] * angular_les
    mucosal_roughness = (0.02 + 0.08 * lesion_signal) * reflux_reach[:, None] * np.sin(TH * 5 + Z / 2.2 + profile["texture_phase"])
    lesion_patch = 0.16 * lesion_signal * reflux_reach[:, None] * patch
    ring_contraction = 0.06 * motility_loss * np.sin(2 * np.pi * Z / 3.4 + TH + profile["wave_phase"]) * (0.35 + distal[:, None])
    asym = 1 + ovality + directional_bulge + mucosal_roughness + lesion_patch + ring_contraction
    R = radius_z[:, None] * asym

    curve_x = 0.24 * np.sin(z / 4.8 + profile["bend_phase_x"]) + 0.38 * hernia_n * distal * np.sin(z / 2.0 + profile["les_angle"]) + 0.18 * low_les_n * cardia
    curve_y = 0.16 * np.cos(z / 5.3 + profile["bend_phase_y"]) + 0.30 * motility_loss * np.sin(z / 2.2 + profile["wave_phase"]) + 0.15 * stricture_n * mid
    X = curve_x[:, None] + R * np.cos(TH)
    Y = curve_y[:, None] + R * np.sin(TH)

    clinical_map = pd.DataFrame(
        {
            "z_cm": z,
            "radius_cm": radius_z,
            "inflammation_signal": np.clip(lesion_signal * reflux_reach, 0, 1),
            "motility_wave": np.clip(motility + 0.18 * np.sin(z / 2.0), 0, 1),
            "distal_reflux_zone": distal,
            "hernia_bulge": np.clip(open_les_n * cardia + hernia_n * distal, 0, 1),
            "stricture_signal": np.clip(stricture_n * distal, 0, 1),
            "centerline_x": curve_x,
            "centerline_y": curve_y,
            "lesion_angle_rad": profile["lesion_angle"],
            "texture_phase_rad": profile["texture_phase"],
            "stricture_center_cm": stricture_center,
            "distal_center_cm": distal_center,
        }
    )
    return X, Y, Z, clinical_map


def make_3d_figure(patient: Dict[str, float], show_markers: bool = True) -> go.Figure:
    X, Y, Z, clinical_map = generate_esophagus_mesh(patient)
    signal = clinical_map["inflammation_signal"].values
    theta = np.linspace(0, 2 * np.pi, X.shape[1])
    lesion_angle = float(clinical_map["lesion_angle_rad"].iloc[0])
    texture_phase = float(clinical_map["texture_phase_rad"].iloc[0])
    angular_patch = np.clip((np.cos(theta - lesion_angle) + 1) / 2, 0, 1) ** 4
    mucosal_band = 0.12 * np.sin(theta[None, :] * 6 + clinical_map["z_cm"].values[:, None] / 1.8 + texture_phase)
    surface_color = np.clip(signal[:, None] * (0.82 + 0.42 * angular_patch[None, :]) + signal[:, None] * mucosal_band, 0, 1)

    fig = go.Figure(
        data=[
            go.Surface(
                x=X,
                y=Y,
                z=Z,
                surfacecolor=surface_color,
                colorbar=dict(title="远端信号"),
                colorscale=[[0, "#0f766e"], [0.45, "#21d4c2"], [0.75, "#ffc857"], [1, "#ff6b6b"]],
                opacity=0.94,
                showscale=True,
            )
        ]
    )
    if show_markers:
        distal_idx = int(np.argmax(clinical_map["distal_reflux_zone"].values))
        fig.add_trace(
            go.Scatter3d(
                x=[float(np.mean(X[distal_idx]))],
                y=[float(np.mean(Y[distal_idx]))],
                z=[float(np.mean(Z[distal_idx]))],
                mode="markers+text",
                marker=dict(size=7),
                text=["LES / 胃食管交界区"],
                textposition="top center",
                name="LES",
            )
        )
        hernia_idx = int(np.argmax(clinical_map["hernia_bulge"].values))
        if float(clinical_map["hernia_bulge"].max()) >= 0.35:
            fig.add_trace(
                go.Scatter3d(
                    x=[float(clinical_map["centerline_x"].iloc[hernia_idx])],
                    y=[float(clinical_map["centerline_y"].iloc[hernia_idx])],
                    z=[float(clinical_map["z_cm"].iloc[hernia_idx])],
                    mode="markers+text",
                    marker=dict(size=6, color="#ffc857"),
                    text=["裂孔疝/LES张开区"],
                    textposition="bottom center",
                    name="裂孔疝信号",
                )
            )
        stricture_idx = int(np.argmax(clinical_map["stricture_signal"].values))
        if float(clinical_map["stricture_signal"].max()) >= 0.22:
            fig.add_trace(
                go.Scatter3d(
                    x=[float(clinical_map["centerline_x"].iloc[stricture_idx])],
                    y=[float(clinical_map["centerline_y"].iloc[stricture_idx])],
                    z=[float(clinical_map["z_cm"].iloc[stricture_idx])],
                    mode="markers+text",
                    marker=dict(size=6, color="#ff6b6b"),
                    text=["炎症/狭窄高关注区"],
                    textposition="top center",
                    name="狭窄/炎症信号",
                )
            )
    fig.update_layout(
        title="食管三维重建视图（病例参数驱动）",
        scene=dict(
            xaxis_title="X cm",
            yaxis_title="Y cm",
            zaxis_title="食管纵轴 cm",
            aspectmode="data",
        ),
        margin=dict(l=0, r=0, t=45, b=0),
        height=660,
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
    )
    return fig


def reconstruction_summary(patient: Dict[str, float]) -> dict:
    _, _, _, clinical_map = generate_esophagus_mesh(patient)
    distal = clinical_map[clinical_map["z_cm"] > 18]
    return {
        "mean_radius_cm": round(float(clinical_map["radius_cm"].mean()), 2),
        "max_distal_radius_cm": round(float(distal["radius_cm"].max()), 2),
        "mean_inflammation_signal": round(float(clinical_map["inflammation_signal"].mean()), 3),
        "distal_inflammation_peak": round(float(distal["inflammation_signal"].max()), 3),
        "motility_mean": round(float(clinical_map["motility_wave"].mean()), 3),
    }
