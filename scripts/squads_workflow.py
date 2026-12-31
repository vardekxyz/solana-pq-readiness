"""Offline byte ledger for one TransferChecked. See docs/squads-workflow.md."""

import json
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "public/squads-workflow.json"
# TransferChecked: discriminator, one token at six decimals, decimals.
TRANSFER = bytes([12]) + (1_000_000).to_bytes(8, "little") + bytes([6])
TOKEN = ["source", "mint", "destination"]
INNER = ["vault", "source", "destination", "mint", "token"]
# Vault message: counters, keys, one instruction, no lookups. SmallVec length
# fields in the create instruction become Borsh u32 lengths in account storage.
BODY = 3 + 32 * len(INNER) + 1 + 4 + len(TRANSFER)
COMPACT = BODY + 4 * 1 + 2
STORED = BODY + 5 * 4


def workflow(threshold, route, payer):
    members = list("ABC"[:threshold])
    steps = []

    def step(label, voters, *instructions):
        fee_payer = voters[0] if payer == "member" else "sponsor"
        signers = list(dict.fromkeys([fee_payer, *voters]))
        keys = set(signers)
        message = 42  # SIMD-0385 framing, no config requests
        for program, accounts, size in instructions:
            keys.add(program)
            keys.update(accounts)
            message += 4 + len(accounts) + size
        message += len(keys) * 32
        signatures = 3734 * len(voters) + {"member": 0, "ed25519": 65, "ml-dsa": 3734}[payer]
        steps.append(dict(label=label, signers=signers, keys=len(keys),
                          message=message, bytes=message + signatures))

    if route == "direct":
        step("TransferChecked", members,
             ("token", TOKEN + ["tokenMultisig", *members], len(TRANSFER)))
    else:
        # A pays rent even when a sponsor pays fees. Both account indexes remain.
        create = ("squads", ["ms", "tx", "A", "A", "system"], 8 + 2 + 4 + COMPACT + 1)
        propose = ("squads", ["ms", "proposal", "A", "A", "system"], 8 + 8 + 1)
        execute = ("squads", ["ms", "proposal", "tx", members[-1], *INNER], 8)

        def vote(m):
            return ("squads", ["ms", m, "proposal"], 8 + 1)

        if route == "split":
            step("Create vault transaction", ["A"], create)
            step("Create proposal", ["A"], propose)
            for i, member in enumerate(members, 1):
                step(f"Approve proposal {i}", [member], vote(member))
            step("Execute vault transaction", [members[-1]], execute)
        elif route == "pair" and threshold == 2:
            step("Create, propose, approve together and execute", members,
                 create, propose, vote("A"), vote("B"), execute)
        else:
            step("Create vault transaction + proposal + first approval",
                 ["A"], create, propose, vote("A"))
            if route == "pair":
                step("B and C approve together and C executes", ["B", "C"],
                     vote("B"), vote("C"), execute)
            else:
                if threshold == 3:
                    step("Approve proposal 2", ["B"], vote("B"))
                step("Final approval + execute vault transaction", [members[-1]],
                     vote(members[-1]), execute)
    sizes = [s["bytes"] for s in steps]
    return dict(threshold=threshold, route=route, payer=payer, steps=steps,
                peak=max(sizes), total=sum(sizes), fees=5000 * sum(len(s["signers"]) for s in steps))


def study():
    return dict(action=TRANSFER.hex(), vaultTransactionBytes=87 + STORED,
                proposalBytes=58 + 3 * (4 + 3 * 32),
                rows=[workflow(t, route, payer) for t in (2, 3)
                      for payer in ("member", "ed25519", "ml-dsa")
                      for route in ("direct", "packed", "pair", "split")])


if __name__ == "__main__":
    OUT.write_text(json.dumps(study(), indent=2) + "\n")
