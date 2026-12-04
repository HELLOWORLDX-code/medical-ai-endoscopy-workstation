from src.data import SyntheticConfig, make_synthetic_patients, validate_patient_table
from src.model import predict_patient, train_model
from src.reconstruction import generate_esophagus_mesh, reconstruction_summary


def test_end_to_end_pipeline():
    df = make_synthetic_patients(SyntheticConfig(n_patients=120, random_state=7))
    ok, missing = validate_patient_table(df, require_target=True)
    assert ok, missing
    bundle = train_model(df, random_state=7)
    patient = {c: float(df.iloc[0][c]) for c in bundle.pipeline.feature_names_in_} if hasattr(bundle.pipeline, "feature_names_in_") else None
    if patient is None:
        from src.data import FEATURE_COLUMNS
        patient = {c: float(df.iloc[0][c]) for c in FEATURE_COLUMNS}
    pred = predict_patient(bundle, patient)
    assert 0 <= pred["probability"] <= 1
    X, Y, Z, summary = generate_esophagus_mesh(patient)
    assert X.shape == Y.shape == Z.shape
    assert not summary.empty


def test_3d_reconstruction_changes_shape_between_cases():
    mild = {
        "bmi": 22,
        "les_pressure": 26,
        "hiatal_hernia_cm": 0.0,
        "motility_index": 0.9,
        "acid_exposure_time": 2.0,
        "esophagitis_grade": 0,
        "mucosal_impedance": 3100,
        "mucosal_break_area": 0,
        "reflux_episodes": 8,
        "proximal_reflux_ratio": 0.05,
        "sleep_reflux_index": 0.02,
    }
    severe = {
        "bmi": 31,
        "les_pressure": 6,
        "hiatal_hernia_cm": 4.5,
        "motility_index": 0.28,
        "acid_exposure_time": 18.0,
        "esophagitis_grade": 4,
        "mucosal_impedance": 850,
        "mucosal_break_area": 65,
        "reflux_episodes": 150,
        "proximal_reflux_ratio": 0.75,
        "sleep_reflux_index": 0.7,
    }

    mild_x, mild_y, _, mild_map = generate_esophagus_mesh(mild)
    severe_x, severe_y, _, severe_map = generate_esophagus_mesh(severe)
    mild_summary = reconstruction_summary(mild)
    severe_summary = reconstruction_summary(severe)

    shape_delta = float(abs(severe_x - mild_x).mean() + abs(severe_y - mild_y).mean())

    assert shape_delta > 0.25
    assert severe_summary["max_distal_radius_cm"] > mild_summary["max_distal_radius_cm"] + 0.25
    assert severe_summary["distal_inflammation_peak"] > mild_summary["distal_inflammation_peak"] + 0.4
    assert severe_map["hernia_bulge"].max() > mild_map["hernia_bulge"].max()
    assert severe_map["stricture_signal"].max() > mild_map["stricture_signal"].max()


def test_3d_reconstruction_uses_case_identity_for_visible_variation():
    base_case = {
        "age": 54,
        "bmi": 25.8,
        "les_pressure": 13,
        "hiatal_hernia_cm": 1.6,
        "motility_index": 0.62,
        "acid_exposure_time": 7.2,
        "esophagitis_grade": 2,
        "mucosal_impedance": 1650,
        "mucosal_break_area": 18,
        "reflux_episodes": 72,
        "proximal_reflux_ratio": 0.26,
        "sleep_reflux_index": 0.22,
    }
    case_a = {**base_case, "patient_id": "XJ-CASE-0007", "case_sheet_no": "BLD-00007"}
    case_b = {**base_case, "patient_id": "XJ-CASE-0014", "case_sheet_no": "BLD-00014"}

    a_x, a_y, _, a_map = generate_esophagus_mesh(case_a)
    a2_x, a2_y, _, _ = generate_esophagus_mesh(case_a)
    b_x, b_y, _, b_map = generate_esophagus_mesh(case_b)

    same_case_delta = float(abs(a_x - a2_x).mean() + abs(a_y - a2_y).mean())
    different_case_delta = float(abs(a_x - b_x).mean() + abs(a_y - b_y).mean())

    assert same_case_delta == 0
    assert different_case_delta > 0.08
    assert a_map["distal_center_cm"].iloc[0] != b_map["distal_center_cm"].iloc[0]
    assert a_map["lesion_angle_rad"].iloc[0] != b_map["lesion_angle_rad"].iloc[0]
