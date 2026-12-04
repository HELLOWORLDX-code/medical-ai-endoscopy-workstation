import type { ClinicalFact } from "./local-api";

export type AnatomyZoneId = "esophagus" | "junction" | "stomach" | "duodenum" | "colorectum";

export type AnatomyZone = {
  id: AnatomyZoneId;
  label: string;
  aliases: RegExp;
};

export type AnatomicLocationHint = {
  zoneId: AnatomyZoneId;
  location: string;
  entity: string;
  polarity: ClinicalFact["polarity"];
  evidence?: string;
};

export const anatomicZones: AnatomyZone[] = [
  { id: "esophagus", label: "食管", aliases: /食管|齿状线/i },
  { id: "junction", label: "食管胃交界", aliases: /胃食管交界|贲门口|贲门/i },
  { id: "stomach", label: "胃", aliases: /胃底|胃体|胃角|胃窦|幽门|胃部|胃壁/i },
  { id: "duodenum", label: "十二指肠", aliases: /十二指肠|球部|降部/i },
  { id: "colorectum", label: "结直肠", aliases: /盲肠|升结肠|横结肠|降结肠|乙状结肠|直肠|结肠/i },
];

/**
 * Keeps report-derived hints traceable and deliberately refuses to turn a
 * negated or unknown location into a visual lesion marker.
 */
export function buildAnatomicLocationHints(facts: ClinicalFact[]): AnatomicLocationHint[] {
  const seen = new Set<string>();
  return facts.flatMap((fact) => {
    const location = fact.location?.trim();
    if (!location || fact.polarity === "negative") return [];
    const zone = anatomicZones.find((candidate) => candidate.aliases.test(location));
    if (!zone) return [];
    const key = `${zone.id}:${location}:${fact.entity}:${fact.polarity}`;
    if (seen.has(key)) return [];
    seen.add(key);
    return [{
      zoneId: zone.id,
      location,
      entity: fact.entity,
      polarity: fact.polarity,
      evidence: fact.evidence?.text,
    }];
  });
}
