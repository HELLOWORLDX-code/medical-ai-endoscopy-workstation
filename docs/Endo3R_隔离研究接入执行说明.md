# Endo3R 隔离研究接入执行说明

## 目的

Endo3R 只作为连续内镜视频三维研究候选。它不替代当前已接入的息肉检测模型，不读取病例库，不进入正式 Windows 用户包，也不会自动启用患者网格或毫米测量。

当前电脑已检测到 NVIDIA RTX 5060 Laptop GPU（8 GB）。这满足研究推理的基础算力条件，但不等于模型已经通过几何或临床验证。

## 本机就绪状态（2026-07-22）

- 已检测到：NVIDIA RTX 5060 Laptop GPU，8 GB 显存。
- 当前工作站运行时：嵌入式 Python 3.10.10、PyTorch 2.8.0 CPU，`cuda=False`。
- 尚未检测到：独立 Python 3.11、CUDA 版 PyTorch、官方 Endo3R 源码、Endo3R 权重、DUSt3R 权重、项目受信任发布记录。
- 结论：当前机器可以作为后续隔离研究环境的硬件基础，但现在不能运行 Endo3R，更不能生成患者三维网格。

## 隔离目录

官方资源恢复可访问后，按下面结构放在项目根目录：

```text
research_candidates/Endo3R_research/
  source/       # 仅官方 https://github.com/wrld/Endo3R 的固定提交
  checkpoints/
    endo3r.pth
    DUSt3R_ViTLarge_BaseDecoder_512_dpt.pth
```

不要把源码、环境、权重或生成结果复制到 `models/` 正式模型目录。

## 第一步：预检，不执行模型

在项目内嵌 Python 环境或独立 Python 中运行：

```powershell
python tools/check_endo3r_candidate.py --package-root research_candidates/Endo3R_research
```

返回 `research_preflight_ready` 只代表候选目录严格位于项目指定隔离位置，且它与项目内受信任发布记录中的官方仓库、固定提交、许可证 SHA-256、两个权重 SHA-256、Python 3.11 环境信息逐项一致。没有项目受信任发布记录时，预检一律拒绝通过；返回成功仍不能展示患者三维网格。

## 第二步：隔离推理与真值评测

1. 在独立的 Python 3.11 + PyTorch CUDA 环境运行官方推理，不安装到软件用户环境。
2. 将输出转换为逐帧 `NPZ`：`depth_mm`、`pose_c2w`、`confidence`、`valid_mask`。
3. 在 C3VDv2 注册真值视频上运行：

```powershell
python tools/run_c3vdv2_candidate_benchmark.py --input candidate_manifest.json --output c3vdv2_benchmark.json
```

必须包含深度误差、轨迹漂移、点到表面距离和有效重建率，且连续帧覆盖符合预登记阈值。

## 第三步：候选登记仍仅限研究

通过 C3VDv2 后，使用 `tools/register_research_depth_candidate.py` 登记本地证据候选。该状态仍是 `research_candidate_local_evidence`，界面仍然禁止患者网格、病灶体积、毫米测量和手术定位。

患者级三维只有在设备标定、连续视频、独立几何真值、本地脱敏病例验证和明确授权全部完成后才可能另行开放。

## 当前网络状态

2026-07-22 本机尝试访问官方 GitHub 源码时被网络策略阻断（443 连接失败）。该阻断不会以第三方镜像、未知压缩包或绕过网络策略的方式处理。网络恢复后，仍必须先记录官方固定提交、许可证和两个权重的 SHA-256 到项目受信任发布记录，再运行预检。
