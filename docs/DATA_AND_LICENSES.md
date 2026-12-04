# 数据与许可

当前公开的是软件和保留的模型参数，不是完整原始训练集。198 个历史归档文件中包含 3 个全零隔离占位，实际参数/估计器为 195 个；它们不代表提供了样本、完整标注、所有训练版本、随机种子及临床验证数据。

原始训练图片、视频及部分旧资料在此前清理中删除。两份逐样本学习缓存、患者资料和私人报告不作为公开数据集。

## 第三方影像

历史案例使用过 HyperKvasir 分割图像、Kvasir-SEG 相关素材和公开视频代表帧。公开版本保留来源标识和场景映射，暂不二次分发原始影像、掩膜及代表帧。

- HyperKvasir 的 [LICENSE](https://github.com/simula/hyper-kvasir/blob/master/LICENSE.md) 列出 CC BY 4.0；其 [Terms of Use](https://github.com/simula/hyper-kvasir#terms-of-use) 又对竞赛、商业用途提出事先书面许可要求。
- Kvasir-SEG 的 [Terms of Use](https://github.com/DebeshJha/Kvasir-SEG#terms-of-use) 限于研究、教育，商业用途需书面许可。
- 项目未附带额外竞赛、商业或不限范围再分发授权，不能凭一个 `sourceLicense` 字段推定获得这些权利。

需要素材时应向原提供者获取并核对条款、引用和用途许可。互联网“可以下载”不等于可以任意再发布或商用。

## 软件、参数及依赖

原创源码采用根目录 GNU AGPL-3.0。上游程序、预训练参数、OCR 和素材保留各自条款，不因进入同一项目自动改为 AGPL。

历史参数的训练数据授权及来源证据不完整，本项目不提供无限制商业权利或临床使用保证。来源及依赖版本见 `MODEL_CARD.md`、`THIRD_PARTY_NOTICES.md`、`third_party/`。

模型文件也有供应链风险。下载工具只校验字节、不执行 pickle；确认来源可信并审核运行环境后再加载。

现存文件可用于阅读、研究、恢复运行权重及工程测试，不能完整重现已删除的历史训练或证明临床精度。预置报告和三维场景不是新增 AI 分析证据。
