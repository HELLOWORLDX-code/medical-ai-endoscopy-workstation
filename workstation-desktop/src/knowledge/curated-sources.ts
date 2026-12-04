export type CuratedSource = {
  id: string;
  title: string;
  authority: string;
  published: string;
  scope: "质量控制" | "人工智能应用" | "数据安全" | "电子病历";
  url: string;
  localSummary: string;
  clinicalDecisionSource: false;
};

export const curatedSources: CuratedSource[] = [
  { id: "nhc-ai-health-opinion-2025", title: "关于促进和规范“人工智能+医疗卫生”应用发展的实施意见", authority: "国家卫生健康委等五部门", published: "2025-11-04", scope: "人工智能应用", url: "https://www.nhc.gov.cn/guihuaxxs/c100133/202511/d1a42ae835c743b9b3e83ac0253c3e9f.shtml", localSummary: "用于产品的分级分类管理、应用评测、隐私保护和临床医生复核边界设计。", clinicalDecisionSource: false },
  { id: "nhc-endoscopy-quality-2022", title: "消化内镜诊疗技术医疗质量控制指标（2022年版）", authority: "国家卫生健康委员会", published: "2022-05-27", scope: "质量控制", url: "https://www.nhc.gov.cn/yzygj/c100068/202205/164e6556f6d34c33a3344fec9a2c5074.shtml", localSummary: "用于设计内镜工作流、质量记录和复核指标，不用于自动生成个体诊疗结论。", clinicalDecisionSource: false },
  { id: "nhc-ai-health-scenarios-2024", title: "卫生健康行业人工智能应用场景参考指引", authority: "国家卫生健康委员会", published: "2024-11", scope: "人工智能应用", url: "https://www.nhc.gov.cn/guihuaxxs/c100133/202411/3dee425b8dc34f739d63483c4e5c334c.shtml", localSummary: "用于界定 AI 辅助、医生复核、隐私保护和可追溯流程。", clinicalDecisionSource: false },
  { id: "nhc-medical-cybersecurity-2022", title: "医疗卫生机构网络安全管理办法", authority: "国家卫生健康委员会等三部门", published: "2022-08-31", scope: "数据安全", url: "https://app.www.gov.cn/govdata/gov/202208/31/488953/article.html", localSummary: "用于本地优先、数据分类分级、脱敏、审计和第三方服务边界设计。", clinicalDecisionSource: false },
  { id: "nhc-emr-use-2025", title: "关于进一步加强医疗机构电子病历信息使用管理的通知", authority: "国家卫生健康委员会", published: "2025-06-30", scope: "电子病历", url: "https://www.nhc.gov.cn/yzygj/c100068/202506/c68abee7c54b4651a774cd533761780b.shtml", localSummary: "用于操作身份、病历信息使用记录、来源完整性和数据流向追溯设计。", clinicalDecisionSource: false },
  { id: "nhc-emr-management-2017", title: "电子病历应用管理规范（试行）", authority: "国家卫生健康主管部门、国家中医药管理局", published: "2017-02-15", scope: "电子病历", url: "https://www.nhc.gov.cn/wjw/c100175/201702/90f3de8ae03d488cbddf509dc958f75b.shtml", localSummary: "用于版本留痕、人员身份、归档后不可随意覆盖和可追溯性设计。", clinicalDecisionSource: false },
  { id: "nhc-ai-clinical-governance-2025", title: "关于完善医学人工智能监管与临床使用的答复", authority: "国家卫生健康委员会", published: "2025-08-26", scope: "人工智能应用", url: "https://www.nhc.gov.cn/wjw/jiany/202508/36938a733d7344fea7316ca9ab6f2f3c.shtml", localSummary: "用于设计人工智能医疗器械使用培训、科技伦理和临床质量安全边界。", clinicalDecisionSource: false },
  { id: "nhc-biomedical-boundary-2026", title: "生物医学新技术与药品、医疗器械界定指导原则（暂行）", authority: "国家卫生健康委员会", published: "2026-04-30", scope: "人工智能应用", url: "https://www.nhc.gov.cn/qjjys/c100016/202604/48372238fd674a2da5b0c3516a4943d8.shtml", localSummary: "用于产品研究、临床转化与医疗器械管理边界评估，不直接生成个体诊疗意见。", clinicalDecisionSource: false },
];
