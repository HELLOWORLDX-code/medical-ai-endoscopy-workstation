# Endo3R 相对空间候选接入说明

## 当前定位

Endo3R 可作为连续内镜视频研究候选：官方示例会保存逐帧点图、深度、置信度、相机位姿和估计内参。当前项目将这些结果先按**模型相对单位**导入，不把它们改写为毫米，也不产生患者网格、病灶体积或导航结论。

这是与现有安全边界一致的第一步：候选模型可以证明“连续帧输出是否与原始视频逐帧一致”，不能证明“当前病例的肠道几何真实”。

## 预安装审查

在独立研究磁盘与隔离环境中完成下列检查后，才允许下载或运行候选：

1. 从官方仓库和官方权重链接取得代码、权重与许可证；记录提交版本、URL、SHA-256 和下载日期。
2. 固定 Python、PyTorch、CUDA/CPU 运行环境；不得影响工作站现有后端环境。
3. 仅输入同一次检查的连续视频窗口。必须先由本地视频服务对已授权视频签发帧证据，提取 24 至 72 帧并保存原始 RGB 像素哈希、索引、时间戳、视频哈希和去畸变状态。候选包不能自带或签发这份清单。
4. 使用 C3VDv2 或其他独立真值数据跑完深度、轨迹、表面距离、覆盖率、失败率和耗时基准。
5. 通过模型、临床和设备三方审查之前，模型清单只能登记为 `local_evidence_candidate`，`mesh_enabled` 必须保持 `false`。

## 相对研究包格式

外部候选运行器需要导出一个 UTF-8 JSON 以及每帧一个安全 NPZ。NPZ 禁止 pickle，必须包含：

```text
color_rgb        uint8 [H, W, 3]，与原始帧字节完全相同
depth_relative   float [H, W]，仅模型相对单位
confidence       float [H, W]，范围 0 至 1
pose_c2w         float [4, 4]，模型相对坐标系的相机到世界位姿
```

JSON 必须声明：

```json
{
  "trusted_model_evidence_id": "relative_model_...",
  "source_video_sha256": "...",
  "trusted_evidence_id": "relative_evidence_...",
  "depth_unit": "model_relative",
  "pose_convention": "c2w_model_relative",
  "frames": [
    {"prediction_npz": "frame-0.npz", "source_frame_index": 0, "source_timestamp_ms": 0}
  ]
}
```

导入命令：

```powershell
python scripts/import_relative_depth_pose_candidate.py <bundle.json> --evidence-root <本地帧证据目录> --model-evidence-root <本机模型登记目录>
```

候选模型需在导入前由受控的本机模型管理流程登记：

```powershell
python scripts/register_relative_model_candidate.py --manifest <已审查模型清单> --model-evidence-root <本机模型登记目录>
```

通过后仅返回 `relative_depth_pose_declared_relative_and_frames_consistent`。本地工作站通过 `/api/v1/reconstruction/relative-frame-evidence` 对已授权视频会话签发 HMAC 保护的帧证据，模型管理流程通过独立 HMAC 证据登记模型清单；若两类证据签名、视频来源、RGB、帧顺序、位姿、置信度或模型相对尺度连续性不符合要求，会被拒绝。这里的“相对”仍只是模型声明，未获得独立物理尺度验证。

## 明确禁止

- 不读取不可信的 `.npy` pickle 输出；运行器必须导出无 pickle 的 NPZ。
- 不把 `depth_relative` 重命名为 `depth_mm`。
- 不把任何单图、OCR、YOLO 框或研究包导入结果显示为患者网格。
- 不把相对点图用于息肉大小、距离、体积、手术定位或诊断。
