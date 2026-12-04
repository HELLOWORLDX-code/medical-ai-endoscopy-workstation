"""Train the optional image quality/material classifier.

This model is intentionally separate from YOLO. It answers a simpler question
before clinical analysis starts: is the upload a clear endoscopy image, a report
sheet, a low-quality image, or non-endoscopy material?

Example:
    python tools/train_quality_model.py --data datasets/endoscopy_quality --epochs 8
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
from time import time
from typing import Any
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.classification_metrics import compute_multiclass_metrics
from src.model_readiness import QUALITY_REJECT_LABEL_IDS
from src.quality_detector import DEFAULT_ARCHITECTURE, IMAGE_SIZE, QUALITY_CLASSES


ARCHITECTURES = ("mobilenet_v3_small", "efficientnet_b0", "convnext_tiny")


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


def _extra_quality_metrics(labels: list[str], metrics: dict[str, Any]) -> dict[str, float | None]:
    per_class = metrics.get("per_class", {})
    reject_recalls = [
        float(per_class[label]["recall"])
        for label in labels
        if label in QUALITY_REJECT_LABEL_IDS and label in per_class
    ]
    clear_precision = None
    if "clear_endoscopy" in per_class:
        clear_precision = float(per_class["clear_endoscopy"]["precision"])
    return {
        "rejection_recall_min": round(min(reject_recalls), 4) if reject_recalls else None,
        "rejection_recall_mean": round(sum(reject_recalls) / len(reject_recalls), 4) if reject_recalls else None,
        "clear_endoscopy_precision": round(clear_precision, 4) if clear_precision is not None else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Train endoscopy image quality/material classifier.")
    parser.add_argument("--data", default="datasets/endoscopy_quality", help="Dataset root with train/ and val/ folders.")
    parser.add_argument("--output", default="models/endoscopy_quality.pt", help="Output checkpoint path.")
    parser.add_argument("--architecture", default=DEFAULT_ARCHITECTURE, choices=ARCHITECTURES)
    parser.add_argument("--epochs", type=int, default=8)
    parser.add_argument("--batch-size", type=int, default=24)
    parser.add_argument("--lr", type=float, default=3e-4)
    parser.add_argument("--num-workers", type=int, default=0)
    parser.add_argument("--no-pretrained", action="store_true", help="Do not load ImageNet pretrained weights.")
    parser.add_argument(
        "--scope-note",
        default="pilot_quality_dataset_not_doctor_confirmed",
        help="Saved in checkpoint and readiness audit. Use a doctor-confirmed local validation note for formal gates.",
    )
    args = parser.parse_args()
    quality_model_id = f"quality-{uuid.uuid4().hex}"

    import torch
    from torch.utils.data import DataLoader
    from torchvision import datasets, transforms

    data_root = Path(args.data)
    train_dir = data_root / "train"
    val_dir = data_root / "val"
    if not train_dir.exists() or not val_dir.exists():
        raise SystemExit("Dataset must contain train/ and val/ folders.")

    recommended_labels = [item["id"] for item in QUALITY_CLASSES]
    transform_train = transforms.Compose(
        [
            transforms.Resize((IMAGE_SIZE, IMAGE_SIZE)),
            transforms.RandomHorizontalFlip(),
            transforms.RandomRotation(degrees=4),
            transforms.ColorJitter(brightness=0.18, contrast=0.18, saturation=0.12),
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
    if train_ds.classes != val_ds.classes:
        raise SystemExit("train/ and val/ must contain the same class folders.")
    if sorted(train_ds.classes) != sorted(recommended_labels):
        print("Warning: dataset folders differ from recommended quality labels.")
        print("Recommended labels:", recommended_labels)
        print("Dataset labels:", train_ds.classes)

    labels = train_ds.classes
    train_loader = DataLoader(train_ds, batch_size=args.batch_size, shuffle=True, num_workers=args.num_workers)
    val_loader = DataLoader(val_ds, batch_size=args.batch_size, shuffle=False, num_workers=args.num_workers)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = _build_model(args.architecture, len(labels), pretrained=not args.no_pretrained).to(device)
    criterion = torch.nn.CrossEntropyLoss()
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)

    best_acc = -1.0
    best_state = None
    history: list[dict[str, float | int]] = []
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
        history.append({"epoch": epoch, "train_loss": round(avg_loss, 6), "val_accuracy": round(val_acc, 6)})
        print(f"epoch={epoch} train_loss={avg_loss:.4f} val_acc={val_acc:.4f}")
        if val_acc >= best_acc:
            best_acc = val_acc
            best_state = {key: value.detach().cpu() for key, value in model.state_dict().items()}
            best_targets = epoch_targets
            best_predictions = epoch_predictions

    metrics = compute_multiclass_metrics(labels, best_targets, best_predictions, low_quality_label="low_quality")
    quality_metrics = _extra_quality_metrics(labels, metrics)
    full_metrics = {
        "quality_model_id": quality_model_id,
        "best_val_accuracy": round(best_acc, 4),
        "epochs": args.epochs,
        "seconds": round(time() - start, 1),
        **metrics,
        **quality_metrics,
    }

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    torch.save(
        {
            "architecture": args.architecture,
            "labels": labels,
            "state_dict": best_state or model.state_dict(),
            "metrics": full_metrics,
            "quality_model_id": quality_model_id,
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
                "quality_model_id": quality_model_id,
                "checkpoint_sha256": checkpoint_sha256,
                "labels": labels,
                "best_val_accuracy": round(best_acc, 4),
                "accuracy": metrics["accuracy"],
                "balanced_accuracy": metrics["balanced_accuracy"],
                "rejection_recall_min": quality_metrics["rejection_recall_min"],
                "rejection_recall_mean": quality_metrics["rejection_recall_mean"],
                "clear_endoscopy_precision": quality_metrics["clear_endoscopy_precision"],
                "history": history,
                "per_class": metrics["per_class"],
                "confusion_matrix": metrics["confusion_matrix"],
                "scope_note": args.scope_note,
                "pretrained": not args.no_pretrained,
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
