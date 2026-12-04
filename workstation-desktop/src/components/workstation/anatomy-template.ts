export type AnatomyTemplateId =
  | "cecum"
  | "pylorus"
  | "retroflex_stomach"
  | "z_line"
  | "polyp_single"
  | "polyp_double"
  | "polyp_four"
  | "colon"
  | "rectum"
  | "stomach"
  | "esophagus"
  | "generic";

export type AnatomyTemplateMatch = {
  id: AnatomyTemplateId;
  label: string;
  matchedKeyword: string | null;
  explanation: string;
  verifiedDemo: boolean;
  officialFinding: string | null;
  lesionCount: number;
};

export const anatomyTemplateOptions: Array<{ id: AnatomyTemplateId; label: string }> = [
  { id: "cecum", label: "盲肠与回盲部" },
  { id: "pylorus", label: "胃窦与幽门" },
  { id: "retroflex_stomach", label: "胃内倒镜视角" },
  { id: "z_line", label: "食管胃结合部 Z 线" },
  { id: "polyp_single", label: "结肠单发息肉示意" },
  { id: "polyp_double", label: "结肠双息肉示意" },
  { id: "polyp_four", label: "结肠四息肉示意" },
  { id: "colon", label: "结肠内腔" },
  { id: "rectum", label: "直肠内腔" },
  { id: "stomach", label: "胃腔" },
  { id: "esophagus", label: "食管内腔" },
  { id: "generic", label: "通用消化道内腔" },
];

const rules: Array<{ id: AnatomyTemplateId; keywords: string[] }> = [
  { id: "rectum", keywords: ["直肠", "乙状", "rectum", "sigmoid"] },
  { id: "esophagus", keywords: ["食管", "食道", "esophagus", "barrett"] },
  { id: "stomach", keywords: ["胃镜", "胃窦", "胃体", "胃底", "stomach", "gastric", "gastroscopy"] },
  { id: "colon", keywords: ["结肠", "肠镜", "回盲", "盲肠", "colon", "colonoscopy"] },
];

const verifiedDemoRules: Array<{
  uuid: string;
  id: AnatomyTemplateId;
  officialFinding: string;
  lesionCount: number;
}> = [
  { uuid: "44c8c58b-e226-4f10-adf4-b8f91b71c476", id: "cecum", officialFinding: "盲肠解剖标志", lesionCount: 0 },
  { uuid: "b3ae21d4-fcf2-4006-9506-b3d56205947a", id: "pylorus", officialFinding: "幽门解剖标志", lesionCount: 0 },
  { uuid: "16963978-a8e4-4769-a5de-b7585c7323a5", id: "retroflex_stomach", officialFinding: "胃内倒镜", lesionCount: 0 },
  { uuid: "7940116d-cb1c-4f77-8ebc-248f5995d236", id: "z_line", officialFinding: "食管胃结合部 Z 线", lesionCount: 0 },
  { uuid: "d6d48664-0d4f-48a1-a88f-c58e167f5212", id: "polyp_single", officialFinding: "单发绒毛状息肉", lesionCount: 1 },
  { uuid: "d711a386-407f-4200-a355-f14fd3f0af83", id: "polyp_double", officialFinding: "2 个息肉", lesionCount: 2 },
  { uuid: "ced5f4a7-a68a-4133-be88-2f1f6dd1ea1b", id: "polyp_four", officialFinding: "4 个息肉", lesionCount: 4 },
];

export function anatomyTemplateLabel(id: AnatomyTemplateId): string {
  return anatomyTemplateOptions.find((option) => option.id === id)?.label || "通用消化道内腔";
}

export function anatomyTemplateLesionCount(id: AnatomyTemplateId): number {
  if (id === "polyp_single") return 1;
  if (id === "polyp_double") return 2;
  if (id === "polyp_four") return 4;
  return 0;
}

export function resolveAnatomyTemplate(fileName: string): AnatomyTemplateMatch {
  const normalized = fileName.trim().toLocaleLowerCase();
  const verifiedDemo = verifiedDemoRules.find((rule) => normalized.includes(rule.uuid));
  if (verifiedDemo) {
    const label = anatomyTemplateLabel(verifiedDemo.id);
    return {
      id: verifiedDemo.id,
      label,
      matchedKeyword: verifiedDemo.uuid,
      explanation: `已按 HyperKvasir 官方视频 UUID 精确匹配${label}。`,
      verifiedDemo: true,
      officialFinding: verifiedDemo.officialFinding,
      lesionCount: verifiedDemo.lesionCount,
    };
  }
  for (const rule of rules) {
    const matchedKeyword = rule.keywords.find((keyword) => normalized.includes(keyword.toLocaleLowerCase()));
    if (matchedKeyword) {
      const label = anatomyTemplateLabel(rule.id);
      return {
        id: rule.id,
        label,
        matchedKeyword,
        explanation: `文件名包含“${matchedKeyword}”，已自动匹配${label}示意模板。`,
        verifiedDemo: false,
        officialFinding: null,
        lesionCount: anatomyTemplateLesionCount(rule.id),
      };
    }
  }
  return {
    id: "generic",
    label: anatomyTemplateLabel("generic"),
    matchedKeyword: null,
    explanation: "文件名未包含明确解剖关键词，当前使用通用消化道内腔示意模板。",
    verifiedDemo: false,
    officialFinding: null,
    lesionCount: 0,
  };
}
