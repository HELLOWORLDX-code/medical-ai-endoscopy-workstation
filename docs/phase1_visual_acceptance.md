# 第一阶段视觉原型验收

## 启动前提

在清洁 Windows 10/11 环境中安装 Node.js、Rust 和 Tauri Windows 构建依赖。当前阶段无需安装 PaddleOCR、PyTorch 或加载任一 `.pt` 模型。

```powershell
cd workstation-desktop
npm install
npx playwright install chromium
npm run tauri -- dev
```

另开一个终端执行：

```powershell
cd workstation-desktop
npm run ui:audit -- http://127.0.0.1:1420
```

截图写入 `workstation-desktop/artifacts/ui-audit/`。它必须包含 `1366x768.png`、`1920x1080.png`、`2560x1440.png`，并为每个分辨率额外输出 `@1.25x`、`@1.5x`、`@2x` 的 DPI 预筛截图。浏览器 DPI 模拟不能替代实际 Windows 缩放验收。

## 人工验收

1. 中央影像必须是最大视觉区域；左右宽度和影像缩放均可操作。
2. 病例切换、状态筛选、右侧 Tabs、医生判断、播放、关键帧、全屏和折叠面板都必须产生可见反馈。
3. 画布、右侧 AI 结果和医生复核必须明显分层；AI 结果不能写成医生结论。
4. 所有“模拟”“原型”“未接入”说明必须可见；不得将示例框或示例风险误认为真实推理。
5. 1366x768、1920x1080、2560x1440 以及 Windows 100%、125%、150%、200% 缩放下无重叠、裁切、水平滚动、字体模糊。
6. 图片保持比例；`O` 切换标注、空格播放、左右方向键切帧、`F` 全屏有效。
7. 不出现渐变、玻璃拟态、大圆角、重阴影、emoji、无意义仪表盘或假图表。
8. 任何真实医学输出接入后都必须显示：`AI结果仅供医生复核参考，不作为独立诊断结论。`

## 通过条件

静态构建、审计脚本、三张截图和人工检查全部通过后，第一阶段才可标记完成；之后才能接入本地 FastAPI 与旧 Python 功能。
