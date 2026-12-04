import pytest

from src.model_readiness import REQUIRED_LABEL_IDS
from tools.train_multiclass_model import validate_exact_label_set


def test_train_multiclass_accepts_exact_formal_labels():
    labels = sorted(REQUIRED_LABEL_IDS)

    assert validate_exact_label_set(labels, REQUIRED_LABEL_IDS, split_name="train") == labels


def test_train_multiclass_rejects_extra_label():
    labels = sorted([*REQUIRED_LABEL_IDS, "experimental_extra"])

    with pytest.raises(SystemExit) as exc:
        validate_exact_label_set(labels, REQUIRED_LABEL_IDS, split_name="train")

    assert "额外" in str(exc.value)
    assert "experimental_extra" in str(exc.value)


def test_train_multiclass_rejects_missing_label():
    labels = [label for label in REQUIRED_LABEL_IDS if label != "bleeding"]

    with pytest.raises(SystemExit) as exc:
        validate_exact_label_set(labels, REQUIRED_LABEL_IDS, split_name="val")

    assert "缺失" in str(exc.value)
    assert "bleeding" in str(exc.value)
