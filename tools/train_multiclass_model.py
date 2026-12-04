"""Train the endoscopy multi-class image classifier.

Example:
    python tools/train_multiclass_model.py --data datasets/endoscopy_multiclass --epochs 8
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
from time import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.classification_metrics import compute_multiclass_metrics
from src.model_readiness import HIGH_RISK_LABEL_IDS, REQUIRED_LABEL_IDS
from src.multiclass_detector import CLASS_SCENES, DEFAULT_ARCHITECTURE, IMAGE_SIZE


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _build_model(architecture: str, num_classes: int, pretrained: bool = True):
    import torch
    from torchvision import models

    if architecture == "convnext_tiny":
        weights = models.ConvNeXt_Tiny_Weights.DEFAULT if pretrained else None
        model = models.convnext_tiny(weights=weights)
        in_features = model.classifier[2].in_features
        model.classifier[2] = torch.nn.Linear(in_features, num_classes)
    elif architecture == "efficientnet_b0":
        weights = models.EfficientNet_B0_Weights.DEFAULT if pretrained else None
        model = models.efficientnet_b0(weights=weights)
        in_features = model.classifier[1].in_features
        model.classifier[1] = torch.nn.Linear(in_features, num_classes)
    elif architecture == "mobilenet_v3_small":
        weights = models.MobileNet_V3_Small_Weights.DEFAULT if pretrained else None
        model = models.mobilenet_v3_small(weights=weights)
        in_features = model.classifier[3].in_features
        model.classifier[3] = torch.nn.Linear(in_features, num_classes)
    else:
        raise ValueError(f"Unsupported architecture: {architecture}")
    return model


def validate_exact_label_set(actual_labels: list[str], expected_labels: list[str], *, split_name: str) -> list[str]:
    """Reject datasets that drift from the formal disease-label contract."""

    actual = [str(label) for label in actual_labels]
    expected = [str(label) for label in expected_labels]
    expected_set = set(expected)
    actual_set = set(actual)
    missing = [label for label in expected if label not in actual_set]
    extra = [label for label in actual if label not in expected_set]
    if missing or extra:
        raise SystemExit(
            f"{split_name} 标签必须严格等于正式10类。缺失: {missing or '无'}；额外: {extra or '无'}。"
        )
    return actual


def main() -> int:
    parser = argparse.ArgumentParser(description="Train endoscopy multi-class classifier.")
    parser.add_argument("--data", default="datasets/endoscopy_multiclass", help="Dataset root with train/val folders.")
    parser.add_argument("--output", default="models/endoscopy_multiclass.pt", help="Output checkpoint path.")
    parser.add_argument("--architecture", default=DEFAULT_ARCHITECTURE, choices=["convnext_tiny", "efficientnet_b0", "mobilenet_v3_small"])
    parser.add_argument("--epochs", type=int, default=8)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--lr", type=float, default=3e-4)
    parser.add_argument("--num-workers", type=int, default=0)
    parser.add_argument("--no-pretrained", action="store_true", help="Do not load ImageNet pretrained weights.")
    parser.add_argument("--scope-note", default="pilot_public_dataset_not_doctor_confirmed", help="Model scope note saved in checkpoint.")
    args = parser.parse_args()
    multiclass_model_id = f"multiclass-{uuid.uuid4().hex}"

    import torch
    from torch.utils.data import DataLoader
    from torchvision import datasets, transforms

    data_root = Path(args.data)
    train_dir = data_root / "train"
    val_dir = data_root / "val"
    if not train_dir.exists() or not val_dir.exists():
        raise SystemExit("Dataset must contain train/ and val/ folders.")

    label_ids = list(REQUIRED_LABEL_IDS)
    scene_label_ids = [item["id"] for item in CLASS_SCENES]
    if scene_label_ids != label_ids:
        raise SystemExit("CLASS_SCENES 与 REQUIRED_LABEL_IDS 不一致，请先统一正式10类标签定义。")
    transform_train = transforms.Compose(
        [
            transforms.Resize((IMAGE_SIZE, IMAGE_SIZE)),
            transforms.RandomHorizontalFlip(),
            transforms.ColorJitter(brightness=0.15, contrast=0.15, saturation=0.12),
            transforms.ToTensor(),
            transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
        ]
    )
    transform_val = transforms.Compose(
        [
            transforms.Resize((IMAGE_SIZE, IMAGE_SIZE)),
            transforms.ToTensor(),
            transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
        ]
    )
    train_ds = datasets.ImageFolder(train_dir, transform=transform_train)
    val_ds = datasets.ImageFolder(val_dir, transform=transform_val)
    labels = validate_exact_label_set(train_ds.classes, label_ids, split_name="train")
    val_labels = validate_exact_label_set(val_ds.classes, label_ids, split_name="val")
    if val_labels != labels:
        raise SystemExit("train 与 val 的标签顺序不一致，请检查数据集文件夹命名。")

    train_loader = DataLoader(train_ds, batch_size=args.batch_size, shuffle=True, num_workers=args.num_workers)
    val_loader = DataLoader(val_ds, batch_size=args.batch_size, shuffle=False, num_workers=args.num_workers)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = _build_model(args.architecture, len(labels), pretrained=not args.no_pretrained).to(device)
    criterion = torch.nn.CrossEntropyLoss()
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)

    best_acc = 0.0
    best_state = None
    history = []
    best_targets: list[int] = []
    best_predictions: list[int] = []
    start = time()
    for epoch in range(1, args.epochs + 1):
        model.train()
        train_loss = 0.0
        for images, targets in train_loader:
            images = images.to(device)
            targets = targets.to(device)
            optimizer.zero_grad()
            loss = criterion(model(images), targets)
            loss.backward()
            optimizer.step()
            train_loss += float(loss.item()) * images.size(0)

        model.eval()
        correct = 0
        total = 0
        epoch_targets: list[int] = []
        epoch_predictions: list[int] = []
        with torch.no_grad():
            for images, targets in val_loader:
                images = images.to(device)
                targets = targets.to(device)
                pred = model(images).argmax(dim=1)
                correct += int((pred == targets).sum().item())
                total += int(targets.numel())
                epoch_targets.extend(int(v) for v in targets.detach().cpu().tolist())
                epoch_predictions.extend(int(v) for v in pred.detach().cpu().tolist())
        val_acc = correct / total if total else 0.0
        avg_loss = train_loss / max(len(train_ds), 1)
        history.append({"epoch": epoch, "train_loss": avg_loss, "val_accuracy": val_acc})
        print(f"epoch={epoch} train_loss={avg_loss:.4f} val_acc={val_acc:.4f}")
        if val_acc >= best_acc:
            best_acc = val_acc
            best_state = {key: value.detach().cpu() for key, value in model.state_dict().items()}
            best_targets = epoch_targets
            best_predictions = epoch_predictions

    extended_metrics = compute_multiclass_metrics(
        labels,
        best_targets,
        best_predictions,
        high_risk_labels=HIGH_RISK_LABEL_IDS,
    )
    full_metrics = {
        "multiclass_model_id": multiclass_model_id,
        "labels": labels,
        "best_val_accuracy": round(best_acc, 4),
        "accuracy": extended_metrics["accuracy"],
        "balanced_accuracy": extended_metrics["balanced_accuracy"],
        "high_risk_recall_min": extended_metrics["high_risk_recall_min"],
        "high_risk_recall_mean": extended_metrics["high_risk_recall_mean"],
        "low_quality_recall": extended_metrics["low_quality_recall"],
        "epochs": args.epochs,
        "seconds": round(time() - start, 1),
        "history": history,
        "per_class": extended_metrics["per_class"],
        "confusion_matrix": extended_metrics["confusion_matrix"],
        "scope_note": args.scope_note,
        "pretrained": not args.no_pretrained,
    }
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    torch.save(
        {
            "architecture": args.architecture,
            "labels": labels,
            "state_dict": best_state or model.state_dict(),
            "metrics": full_metrics,
            "multiclass_model_id": multiclass_model_id,
            "scope_note": args.scope_note,
            "pretrained": not args.no_pretrained,
            "history": history,
        },
        out,
    )
    checkpoint_sha256 = file_sha256(out)
    metrics_path = out.with_suffix(".metrics.json")
    metrics_path.write_text(
        json.dumps(
            {
                **full_metrics,
                "checkpoint_sha256": checkpoint_sha256,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"saved={out}")
    print(f"metrics={metrics_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
