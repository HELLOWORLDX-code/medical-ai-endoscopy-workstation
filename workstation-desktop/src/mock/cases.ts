export type CaseStatus = "待分析" | "待复核" | "复核草稿" | "已完成";
export type DemoRisk = "低优先" | "中优先" | "高优先";

export type DemoFinding = {
  id: string;
  title: string;
  confidence: number;
  risk: DemoRisk;
  box: { left: string; top: string; width: string; height: string };
};

export type CaseRecord = {
  id: string;
  patient: string;
  age: number;
  exam: string;
  date: string;
  status: CaseStatus;
  priority: "高" | "中" | "低";
  demoImage: string;
  demoImageLabel: string;
  demoFindings: DemoFinding[];
};

export const cases: CaseRecord[] = [
  {
    id: "XJ-20260715-018", patient: "患者 018", age: 56, exam: "内镜检查", date: "2026-07-15", status: "待复核", priority: "中", demoImage: "/mock-01.jpg", demoImageLabel: "预置资料影像 01", demoFindings: [
      { id: "demo-018-a", title: "模拟关注区域 A", confidence: 78, risk: "中优先", box: { left: "42%", top: "37%", width: "20%", height: "24%" } },
      { id: "demo-018-b", title: "模拟关注区域 B", confidence: 46, risk: "低优先", box: { left: "25%", top: "62%", width: "15%", height: "12%" } }
    ]
  },
  {
    id: "XJ-20260715-016", patient: "患者 016", age: 48, exam: "内镜检查", date: "2026-07-15", status: "待分析", priority: "低", demoImage: "/mock-02.jpg", demoImageLabel: "预置资料影像 02", demoFindings: [
      { id: "demo-016-a", title: "模拟关注区域 A", confidence: 61, risk: "中优先", box: { left: "47%", top: "43%", width: "18%", height: "17%" } }
    ]
  },
  {
    id: "XJ-20260714-109", patient: "患者 109", age: 67, exam: "内镜检查", date: "2026-07-14", status: "待复核", priority: "高", demoImage: "/mock-03.jpg", demoImageLabel: "预置资料影像 03", demoFindings: [
      { id: "demo-109-a", title: "模拟关注区域 A", confidence: 86, risk: "高优先", box: { left: "39%", top: "31%", width: "24%", height: "22%" } },
      { id: "demo-109-b", title: "模拟关注区域 B", confidence: 52, risk: "低优先", box: { left: "63%", top: "58%", width: "12%", height: "14%" } }
    ]
  },
  {
    id: "XJ-20260714-104", patient: "患者 104", age: 42, exam: "内镜检查", date: "2026-07-14", status: "已完成", priority: "低", demoImage: "/mock-04.jpg", demoImageLabel: "预置资料影像 04", demoFindings: []
  },
  {
    id: "XJ-20260713-087", patient: "患者 087", age: 59, exam: "内镜检查", date: "2026-07-13", status: "已完成", priority: "中", demoImage: "/mock-05.jpg", demoImageLabel: "预置资料影像 05", demoFindings: [
      { id: "demo-087-a", title: "模拟关注区域 A", confidence: 69, risk: "中优先", box: { left: "33%", top: "49%", width: "18%", height: "16%" } }
    ]
  }
];
