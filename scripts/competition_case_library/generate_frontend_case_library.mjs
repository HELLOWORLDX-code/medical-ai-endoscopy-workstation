import { createHash } from "node:crypto";
import { mkdir, readFile, readdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, "..", "..");
const inputPath = path.join(
  root,
  "competition_demo_assets",
  "预生成报告",
  "competition-case-reports.json",
);
const outputPath = path.join(
  root,
  "workstation-desktop",
  "src",
  "data",
  "competition-case-library.json",
);
const imageDir = path.join(root, "competition_demo_assets", "单图3D演示案例", "图片");
const maskDir = path.join(root, "competition_demo_assets", "单图3D演示案例", "专家掩膜");
const videoDir = path.join(root, "competition_demo_assets", "videos_webview");
const reportImageDir = path.join(root, "competition_demo_assets", "预生成报告", "报告图片");
const reportPdfDir = path.join(root, "competition_demo_assets", "预生成报告", "报告PDF");

const disclaimer = "AI结果仅供医生复核参考，不作为独立诊断结论。";
const spatialNotice =
  "三维内容为依据公开标注或视频类别生成的相对空间示意，不具有真实毫米尺度、病灶深度、完整腔道几何或手术定位能力。";

const toPosix = (value) => value.split(path.sep).join("/");
const relativeToRoot = (value) => toPosix(path.relative(root, value));

async function sha256(filePath) {
  const content = await readFile(filePath);
  return createHash("sha256").update(content).digest("hex").toUpperCase();
}

async function indexFiles(directory) {
  const names = await readdir(directory);
  return names.map((name) => ({ name, fullPath: path.join(directory, name) }));
}

function findByToken(files, token, preferredName) {
  return (
    files.find((item) => item.name === preferredName) ??
    files.find((item) => item.name.includes(token))
  );
}

function unknownFields(sourceCase) {
  const base = [
    ["patient_name", "患者姓名", "公开演示素材不包含真实患者身份"],
    ["patient_sex", "性别", "公开演示素材未提供"],
    ["patient_age", "年龄", "公开演示素材未提供"],
    ["clinical_indication", "检查指征", "公开演示素材未提供"],
    ["pathology", "病理结果", "当前素材没有可追溯病理对应"],
    ["medication_dose", "药物与剂量", "不能仅依据图像或视频生成处方"],
  ];
  const gaps = sourceCase.information_gaps.map((reason, index) => ({
    field: `source_gap_${String(index + 1).padStart(2, "0")}`,
    label: "来源信息缺口",
    value: "未提供",
    reason,
  }));
  return [
    ...base.map(([field, label, reason]) => ({
      field,
      label,
      value: "未提供",
      reason,
    })),
    ...gaps,
  ];
}

function structuredLesions(sourceCase) {
  if (!Number.isInteger(sourceCase.lesion_count) || sourceCase.lesion_count <= 0) {
    return [];
  }
  return Array.from({ length: sourceCase.lesion_count }, (_, index) => ({
    lesion_id: `L-${String(index + 1).padStart(2, "0")}`,
    site: sourceCase.lesion_location || "未提供",
    count: 1,
    size_mm: "未提供",
    size_statement: sourceCase.lesion_size || "未提供",
    morphology: sourceCase.lesion_morphology || "未提供",
    surface_pattern: "未提供",
    pathology: "未提供",
    status: "待医生确认",
  }));
}

async function main() {
  const sourceCases = JSON.parse(await readFile(inputPath, "utf8"));
  const [images, masks, videos, reportImages, reportPdfs] = await Promise.all([
    indexFiles(imageDir),
    indexFiles(maskDir),
    indexFiles(videoDir),
    indexFiles(reportImageDir),
    indexFiles(reportPdfDir),
  ]);

  const cases = [];
  for (const sourceCase of sourceCases) {
    const isImage = sourceCase.media_kind === "image";
    const mediaFile = findByToken(
      isImage ? images : videos,
      sourceCase.match_token,
      sourceCase.source_file,
    );
    const reportImage = findByToken(
      reportImages,
      sourceCase.match_token,
      sourceCase.report_image,
    );
    const reportPdf = findByToken(
      reportPdfs,
      sourceCase.match_token,
      sourceCase.report_pdf,
    );
    if (!mediaFile || !reportImage || !reportPdf) {
      throw new Error(`病例 ${sourceCase.case_id} 的媒体或报告资产不完整`);
    }
    const maskFile = isImage ? findByToken(masks, sourceCase.match_token) : null;
    if (isImage && !maskFile) {
      throw new Error(`图片病例 ${sourceCase.case_id} 缺少专家掩膜`);
    }

    const sourceFacts = sourceCase.evidence.map((statement, index) => ({
      fact_id: `F-${String(index + 1).padStart(3, "0")}`,
      statement,
      source: sourceCase.source_dataset,
      scope: "仅支持原句所述事实，不外推毫米尺寸、病理或确诊",
    }));
    const lesions = structuredLesions(sourceCase);
    cases.push({
      case_id: sourceCase.case_id,
      match_token: sourceCase.match_token,
      display_name: sourceCase.title,
      media: {
        kind: sourceCase.media_kind,
        file_name: mediaFile.name,
        relative_path: relativeToRoot(mediaFile.fullPath),
        sha256: await sha256(mediaFile.fullPath),
        source_dataset: sourceCase.source_dataset,
        source_license: "CC BY 4.0",
        source_media_id: sourceCase.match_token,
        expert_mask: maskFile
          ? {
              file_name: maskFile.name,
              relative_path: relativeToRoot(maskFile.fullPath),
              sha256: await sha256(maskFile.fullPath),
            }
          : null,
      },
      evidence: {
        source_facts: sourceFacts,
        unknown_fields: unknownFields(sourceCase),
        forbidden_inferences: [
          "不得由像素比例推算毫米尺寸",
          "不得伪造病理结果或药物剂量",
          "不得把公开类别、专家掩膜或演示预填内容写成患者确诊",
          "不得把相对三维示意宣称为真实患者几何或手术定位",
        ],
      },
      tabs: {
        ai_findings: {
          status: "演示预填基线，待本地模型运行",
          summary: sourceCase.finding,
          candidate_assessment: sourceCase.diagnosis,
          evidence: sourceFacts,
          review_priority: sourceCase.review_priority,
          model_execution: {
            status: "not_run",
            confidence: "未提供",
            model_version: "未提供",
          },
          limitations: sourceCase.information_gaps,
        },
        doctor_review: {
          status: "待医生复核",
          judgment: "待确认",
          reviewer: "未提供",
          conclusion_draft: sourceCase.diagnosis,
          structured_lesions: lesions,
          review_focus: sourceCase.recommendations,
          doctor_editable: true,
          ai_result_immutable: true,
        },
        case_information: {
          patient_display: sourceCase.patient_display,
          patient_identity: "公开演示素材，非真实患者",
          exam_id: sourceCase.exam_id,
          exam_type: sourceCase.exam_type,
          exam_date: sourceCase.exam_date,
          source_dataset: sourceCase.source_dataset,
          source_file: mediaFile.name,
          data_status: "公开去标识化比赛演示数据",
        },
        report_draft: {
          status: "待医生复核",
          findings: sourceCase.finding,
          impression: sourceCase.diagnosis,
          recommendations: sourceCase.recommendations,
          information_gaps: sourceCase.information_gaps,
          report_image: {
            file_name: reportImage.name,
            relative_path: relativeToRoot(reportImage.fullPath),
            sha256: await sha256(reportImage.fullPath),
          },
          report_pdf: {
            file_name: reportPdf.name,
            relative_path: relativeToRoot(reportPdf.fullPath),
            sha256: await sha256(reportPdf.fullPath),
          },
          doctor_confirmation_required: true,
        },
      },
      spatial_preview: {
        mapping_id: `SPATIAL-${sourceCase.case_id}`,
        mapping_ref: sourceCase.three_d_case_id,
        mapping_type: isImage
          ? "expert_mask_relative_surface"
          : "official_category_relative_scene",
        mode_label: sourceCase.three_d_mode,
        geometry_truth: false,
        metric_scale: false,
        status: "演示映射已配置",
        notice: spatialNotice,
      },
      disclaimer,
    });
  }

  const library = {
    schema_version: "1.0.0",
    library_id: "competition-case-library-v1",
    title: "医学AI肠道工作站统一比赛演示病例库",
    generated_from: relativeToRoot(inputPath),
    counts: {
      total: cases.length,
      images: cases.filter((item) => item.media.kind === "image").length,
      videos: cases.filter((item) => item.media.kind === "video").length,
    },
    medical_boundary: {
      disclaimer,
      spatial_notice: spatialNotice,
      unknown_value: "未提供",
      review_value: "待确认",
    },
    cases,
  };

  await mkdir(path.dirname(outputPath), { recursive: true });
  await writeFile(outputPath, `${JSON.stringify(library, null, 2)}\n`, "utf8");
  console.log(`Generated ${cases.length} cases -> ${outputPath}`);
}

await main();
