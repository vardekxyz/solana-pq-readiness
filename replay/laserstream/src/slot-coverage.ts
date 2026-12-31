export interface SlotRun {
  firstSlot: number;
  lastSlot: number;
  blocks: number;
}

export interface SlotCoverage {
  firstSlot: number;
  lastSlot: number;
  sampled: number;
  returned: number;
  returnedNotSampled: number;
  sampledNotReturned: number;
  notReturned: number;
  longestRun?: SlotRun;
}

function validSlot(slot: number, firstSlot: number, lastSlot: number) {
  return (
    Number.isSafeInteger(slot) &&
    slot >= firstSlot &&
    slot <= lastSlot
  );
}

function checkedSlots(
  slots: readonly number[],
  firstSlot: number,
  lastSlot: number,
  label: string,
) {
  let previous = firstSlot - 1;
  for (const slot of slots) {
    if (!validSlot(slot, firstSlot, lastSlot) || slot <= previous)
      throw Error(label + " slots must be strictly increasing and in range");
    previous = slot;
  }
}

/**
 * Compare a stream journal with the slots an RPC returned for one fixed range.
 * An RPC omission is deliberately reported as `notReturned`; it is not labelled
 * as a skipped or missing physical block.
 */
export function compareSlotCoverage(
  sampled: readonly number[],
  returned: readonly number[],
  firstSlot: number,
  lastSlot: number,
): SlotCoverage {
  if (
    !Number.isSafeInteger(firstSlot) ||
    !Number.isSafeInteger(lastSlot) ||
    firstSlot <= 0 ||
    lastSlot < firstSlot ||
    lastSlot - firstSlot + 1 > 500_000
  )
    throw Error("Expected a positive slot range of at most 500,000 slots");
  checkedSlots(sampled, firstSlot, lastSlot, "Sampled");
  checkedSlots(returned, firstSlot, lastSlot, "Returned");

  const sampledSet = new Set(sampled);
  let returnedNotSampled = 0;
  let longestRun: SlotRun | undefined;
  let run: SlotRun | undefined;
  for (const slot of returned) {
    if (!sampledSet.has(slot)) {
      returnedNotSampled++;
      run = undefined;
      continue;
    }
    // `getBlocks` can omit slot numbers. Consecutive here means consecutive
    // entries in its response, not an assertion about physical slot continuity.
    if (run) {
      run.lastSlot = slot;
      run.blocks++;
    } else {
      run = { firstSlot: slot, lastSlot: slot, blocks: 1 };
    }
    if (!longestRun || run.blocks > longestRun.blocks) longestRun = { ...run };
  }
  const returnedSet = new Set(returned);
  const sampledNotReturned = sampled.filter((slot) => !returnedSet.has(slot)).length;
  return {
    firstSlot,
    lastSlot,
    sampled: sampled.length,
    returned: returned.length,
    returnedNotSampled,
    sampledNotReturned,
    notReturned: lastSlot - firstSlot + 1 - returned.length,
    ...(sampledNotReturned === 0 && longestRun ? { longestRun } : {}),
  };
}
