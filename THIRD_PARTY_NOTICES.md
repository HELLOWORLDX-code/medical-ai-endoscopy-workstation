# 第三方组件与素材

项目原创源码采用仓库根目录的 GNU AGPL-3.0。该许可不覆盖他人的商标、原始内镜素材或另有许可的组件。保留的上游许可证副本在 `third_party/licenses/`；已安装 Python 依赖版本及其元数据见 `third_party/python-dependencies.json`。

| 组件 | 上游与许可证 |
| --- | --- |
| Ultralytics YOLO | https://github.com/ultralytics/ultralytics ，AGPL-3.0 |
| PaddleOCR / PaddleX / PaddlePaddle | https://github.com/PaddlePaddle/PaddleOCR ，Apache-2.0；具体参数以原发布条款为准 |
| PyMuPDF | https://github.com/pymupdf/PyMuPDF ，AGPL-3.0 或原提供者的商业许可 |
| PyQt5（旧入口） | https://www.riverbankcomputing.com/software/pyqt/ ，GPL 或原提供者的商业许可 |
| PyTorch / torchvision | https://github.com/pytorch/pytorch ，上游 BSD 类许可证及第三方通知 |
| OpenCV | https://github.com/opencv/opencv ，对应版本 Apache-2.0 及第三方组件通知 |
| React | https://github.com/facebook/react ，MIT |
| Tauri | https://github.com/tauri-apps/tauri ，MIT / Apache-2.0 |
| Three.js | https://github.com/mrdoob/three.js ，MIT |
| Lucide | https://github.com/lucide-icons/lucide ，ISC |

## 公开内镜示意素材

历史版本曾包含第三方内镜图像、专家掩膜和视频代表帧。隐私与许可修订的公开版本暂不二次分发这些原始影像；`workstation-desktop/public/image-3d-demo/` 仅保留说明。代码中的数据集标识、原文件 UUID 和场景参数用于追溯，不是本机新患者的重建结果。

- HyperKvasir：Borgli 等，*HyperKvasir, a comprehensive multi-class image and video dataset for gastrointestinal endoscopy*，Scientific Data，2020。来源：https://github.com/simula/hyper-kvasir ，原许可：https://github.com/simula/hyper-kvasir/blob/master/LICENSE.md （CC BY 4.0）。
- Kvasir-SEG：Jha 等，*Kvasir-SEG: A Segmented Polyp Dataset*，MMM，2020。来源：https://github.com/DebeshJha/Kvasir-SEG 。其官方 README 另外列出了研究/教育使用条款及商业使用须取得许可的说明。

HyperKvasir 官方 README 另对竞赛和商业用途提出事先书面许可要求；不要只根据 LICENSE 文件中的 CC 文本忽略这些额外声明。历史记录将部分素材同时标记为 HyperKvasir / Kvasir-SEG，本项目未附额外书面授权，因此不把这些素材作为无条件可用资源发布。详见 `docs/DATA_AND_LICENSES.md`。素材不按本仓库 AGPL 重新授权。

## 未包含的内容

用户病例、医生私人报告、身份信息、API 凭据、操作系统凭据、原始训练图片/视频全集和开发机取证日志不在发布范围。2026 年 10 月清理掉的文件不因本次发布而被重新下载或恢复。
