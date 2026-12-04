import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

const root = path.resolve(import.meta.dirname, "..");
const libraryPath = path.join(root, "src", "data", "competition-case-library.json");
const sourceRoot = process.argv[2] ? path.resolve(process.argv[2]) : null;

if (!sourceRoot || !fs.statSync(sourceRoot, { throwIfNoEntry: false })?.isDirectory()) {
  console.error("Usage: node scripts/sync_competition_report_hash_aliases.mjs <病例资料库目录>");
  process.exit(2);
}

const sha256 = (filePath) => crypto.createHash("sha256").update(fs.readFileSync(filePath)).digest("hex").toUpperCase();
const jsonFiles = [];
const walk = (directory) => {
  for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
    const fullPath = path.join(directory, entry.name);
    if (entry.isDirectory()) walk(fullPath);
    else if (entry.name === "完整病例包.json") jsonFiles.push(fullPath);
  }
};
walk(sourceRoot);

const sourceCases = new Map();
for (const jsonPath of jsonFiles) {
  const sourceCase = JSON.parse(fs.readFileSync(jsonPath, "utf8"));
  if (!sourceCase.case_id || sourceCases.has(sourceCase.case_id)) {
    throw new Error(`Duplicate or missing case_id in ${jsonPath}`);
  }
  const reportDirectory = path.resolve(path.dirname(jsonPath), "..", "02_高清报告");
  const reportImagePath = path.join(reportDirectory, sourceCase.tabs.report_draft.report_image.file_name);
  const reportPdfPath = path.join(reportDirectory, sourceCase.tabs.report_draft.report_pdf.file_name);
  for (const reportPath of [reportImagePath, reportPdfPath]) {
    if (!fs.statSync(reportPath, { throwIfNoEntry: false })?.isFile()) {
      throw new Error(`Report file is missing: ${reportPath}`);
    }
  }
  sourceCases.set(sourceCase.case_id, {
    image: sha256(reportImagePath),
    pdf: sha256(reportPdfPath),
  });
}

const library = JSON.parse(fs.readFileSync(libraryPath, "utf8"));
if (library.cases.length !== sourceCases.size) {
  throw new Error(`Case count mismatch: library=${library.cases.length}, package=${sourceCases.size}`);
}

const normalizeAliases = (current, imported) => (
  [...new Set([current, imported].map((value) => value.trim().toUpperCase()))]
);

for (const item of library.cases) {
  const imported = sourceCases.get(item.case_id);
  if (!imported) throw new Error(`Package does not contain ${item.case_id}`);
  item.tabs.report_draft.report_image.accepted_sha256 = normalizeAliases(
    item.tabs.report_draft.report_image.sha256,
    imported.image,
  );
  item.tabs.report_draft.report_pdf.accepted_sha256 = normalizeAliases(
    item.tabs.report_draft.report_pdf.sha256,
    imported.pdf,
  );
}

fs.writeFileSync(libraryPath, `${JSON.stringify(library, null, 2)}\n`, "utf8");
console.log(`Updated audited report hash aliases for ${library.cases.length} cases.`);
