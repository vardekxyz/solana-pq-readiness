import { emptyCounts } from "./slot.ts";
import type { StudyBlock } from "./week-model.ts";
export const slotHeader =
  "slot,unix_time,non_votes,unencodable,measured,over8192,over12288,execution_cu";
export function slotCsv(row: StudyBlock) {
  if (row.missingCu) throw Error("Incomplete compute data");
  const c = row.groups.all ?? emptyCounts();
  return [
    row.slot,
    row.time,
    row.nonVotes,
    row.unencodable,
    c.measured,
    c.over8192,
    c.over12288,
    row.cu,
  ].join(",");
}
