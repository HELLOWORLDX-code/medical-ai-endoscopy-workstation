import demoCases from "../data/image-3d-demo-cases.json";

export type Image3dScene = {
  centerX: number;
  centerY: number;
  areaRatio: number;
  aspectRatio: number;
  circularity: number;
  solidity: number;
  lesionDepth: number;
  wallCurvature: number;
  bendX: number;
  bendY: number;
  warmth: number;
  brightness: number;
};

export type Image3dDemoCase = {
  id: string;
  title: string;
  matchToken: string;
  imageFile: string;
  imageUrl: string;
  maskUrl: string;
  sourceDataset: string;
  sourceLicense: string;
  sourceFile: string;
  scene: Image3dScene;
};

const cases = demoCases as Image3dDemoCase[];

export function resolveImage3dDemoCase(...values: Array<string | undefined>): Image3dDemoCase | null {
  const normalized = values.filter(Boolean).join(" ").toLocaleLowerCase();
  return cases.find((item) => normalized.includes(item.matchToken)) || null;
}

export const image3dDemoCaseCount = cases.length;
