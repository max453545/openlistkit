package crypto

import (
	"encoding/hex"
	"strings"
	"testing"
)

const (
	testHexKey     = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
	testWorkspace  = "550e8400-e29b-41d4-a716-446655440000"
	otherWorkspace = "550e8400-e29b-41d4-a716-446655440001"
	// Generated directly via Python cryptography.hazmat.primitives.ciphers.aead.AESGCM
	pythonVectorToken = "v1:AAECAwQFBgcICQoL+ibvbmOVTGn3ruspVczHriypZv6+iEtw2Lbi4z68FCNv6fkHBcuY8mkl5IZ/bzKFcCNahwwk0pCbX2xTPUA4sBaxvSU+VOqhrB9DDv0ALCtAYA=="
	pythonVectorPlain = `{"username":"sender@example.com","password":"secret-app-password"}`
)

func TestVaultPythonCrossLanguageVector(t *testing.T) {
	vault, err := NewVaultFromHex(testHexKey)
	if err != nil {
		t.Fatalf("NewVaultFromHex: %v", err)
	}

	got, err := vault.DecryptString(testWorkspace, pythonVectorToken)
	if err != nil {
		t.Fatalf("DecryptString failed: %v", err)
	}
	if got != pythonVectorPlain {
		t.Fatalf("plaintext mismatch: got %q, want %q", got, pythonVectorPlain)
	}

	// Deterministic nonce check: Go must produce the byte-for-byte identical v1:... wire token.
	nonce, _ := hex.DecodeString("000102030405060708090a0b")
	encoded, err := vault.encryptWithNonce(testWorkspace, nonce, []byte(pythonVectorPlain))
	if err != nil {
		t.Fatalf("encryptWithNonce: %v", err)
	}
	if encoded != pythonVectorToken {
		t.Fatalf("wire token mismatch:\n got: %s\nwant: %s", encoded, pythonVectorToken)
	}

	// Uppercase UUID input must canonicalize to lowercase UTF-8 AAD and still succeed.
	gotUpper, err := vault.DecryptString(strings.ToUpper(testWorkspace), pythonVectorToken)
	if err != nil || gotUpper != pythonVectorPlain {
		t.Fatalf("uppercase UUID AAD failed: got %q err %v", gotUpper, err)
	}
}

func TestVaultRejectsWrongWorkspaceAADAndTampering(t *testing.T) {
	vault, err := NewVaultFromHex(testHexKey)
	if err != nil {
		t.Fatalf("NewVaultFromHex: %v", err)
	}

	if _, err := vault.DecryptString(otherWorkspace, pythonVectorToken); err == nil {
		t.Fatal("expected decryption with wrong workspace_id AAD to fail")
	}
	if _, err := vault.DecryptString("", pythonVectorToken); err == nil {
		t.Fatal("expected empty workspace_id to fail")
	}
	if _, err := vault.DecryptString(testWorkspace, "v2:invalid"); err == nil {
		t.Fatal("expected non-v1 prefix to fail")
	}
	if _, err := vault.DecryptString(testWorkspace, "v1:AAAA"); err == nil {
		t.Fatal("expected short payload to fail")
	}
}

func TestVaultRoundTripCredentials(t *testing.T) {
	vault, err := NewVaultFromHex(testHexKey)
	if err != nil {
		t.Fatalf("NewVaultFromHex: %v", err)
	}

	creds := MailboxCredentials{
		Username:          "alex@acme.com",
		Password:          "p@ssw0rd!",
		AccessToken:       "ya29.token",
		RefreshToken:      "1//refresh",
		TokenExpiry:       "2026-12-31T23:59:59Z",
		OAuthClientID:     "client-123",
		OAuthClientSecret: "secret-456",
	}

	tok1, err := vault.EncryptCredentials(testWorkspace, creds)
	if err != nil {
		t.Fatalf("EncryptCredentials: %v", err)
	}
	tok2, err := vault.EncryptCredentials(testWorkspace, creds)
	if err != nil {
		t.Fatalf("EncryptCredentials 2: %v", err)
	}
	if tok1 == tok2 {
		t.Fatal("expected distinct random 12-byte nonces on repeated encryption")
	}
	if !strings.HasPrefix(tok1, "v1:") {
		t.Fatalf("expected v1: prefix, got %q", tok1)
	}

	decoded, err := vault.DecryptCredentials(testWorkspace, tok1)
	if err != nil {
		t.Fatalf("DecryptCredentials: %v", err)
	}
	if decoded != creds {
		t.Fatalf("credentials mismatch: got %+v, want %+v", decoded, creds)
	}
}

func TestNewVaultValidation(t *testing.T) {
	if _, err := NewVaultFromHex("short"); err == nil {
		t.Fatal("expected invalid hex key error")
	}
	if _, err := NewVaultFromHex(strings.Repeat("z", 64)); err == nil {
		t.Fatal("expected non-hex key error")
	}
	if _, err := NewVaultFromBytes(make([]byte, 16)); err == nil {
		t.Fatal("expected invalid key length error")
	}
}
