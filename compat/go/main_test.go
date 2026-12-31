package main

import (
	"encoding/json"
	"errors"
	"os"
	"testing"

	solana "github.com/solana-foundation/solana-go/v2"
)

// The stable reader cannot decode V2 yet. Exercise the next stages independently.
type decodedV2 struct {
	steps                  string
	sanitizeErr, verifyErr error
}

func (tx *decodedV2) Sanitize() error {
	tx.steps += "check"
	return tx.sanitizeErr
}

func (tx *decodedV2) VerifySignatures() error {
	tx.steps += " verify"
	return tx.verifyErr
}

func (tx *decodedV2) MarshalBinary() ([]byte, error) {
	tx.steps += " write"
	return []byte{0x82}, nil
}

func TestV2Refusal(t *testing.T) {
	for _, tc := range []struct {
		name          string
		check, verify error
		stage, steps  string
	}{
		{"wrong public key", nil, errors.New("wrong key"), "verify", "check verify"},
		{"too large", errors.New("too large"), nil, "check", "check"},
		{"valid", nil, nil, "nothing", "check verify write"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			tx := &decodedV2{sanitizeErr: tc.check, verifyErr: tc.verify}
			stage, _ := checkTransaction(tx, []byte{0x82}, true)
			if stage != tc.stage || tx.steps != tc.steps {
				t.Fatalf("stage %q, steps %q", stage, tx.steps)
			}
		})
	}
}

// Use a real signed V1 control to test the pinned SDK's verifier while its
// decoder still rejects V2. This exercises the check order, not V2 support.
func TestPinnedVerifier(t *testing.T) {
	raw, err := os.ReadFile("../invalid.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases struct {
		Vectors []struct {
			Name, Format string
			Wire         []byte
		}
	}
	if err := json.Unmarshal(raw, &cases); err != nil {
		t.Fatal(err)
	}
	for _, v := range cases.Vectors {
		if v.Format != "v1" || v.Name != "One signer, one instruction" {
			continue
		}
		tx, err := solana.TransactionFromBytes(v.Wire)
		if err != nil {
			t.Fatal(err)
		}
		if stage, msg := checkTransaction(tx, v.Wire, true); stage != "nothing" {
			t.Fatalf("valid control: %s %s", stage, msg)
		}
		tx.Message.AccountKeys[0][0] ^= 1
		if stage, msg := checkTransaction(tx, v.Wire, true); stage != "verify" {
			t.Fatalf("wrong key: %s %s", stage, msg)
		}
		return
	}
	t.Fatal("missing signed control")
}
